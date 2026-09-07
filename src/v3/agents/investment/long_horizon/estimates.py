"""L2 estimate persistence and L4 valuation regime.

Both read Alpha Vantage's EARNINGS_ESTIMATES payload, which already carries its
own trailing lookbacks (`..._30_days_ago`, `revision_up_trailing_30_days`), so
revision breadth needs no snapshot accumulation to compute *today*.

The catch, and it is load-bearing: those lookbacks are relative to the day the
payload was fetched. There is no way to ask what the 90-day breadth looked like
on an arbitrary past date. Dated snapshots (`estimates_<date>_<TICKER>.json`)
are the only true point-in-time source, and collection started 2026-07-21 — so
historical backtests of L2 are impossible and forward evaluation is the only
honest route. `pit` on the returned bundle says which kind of read happened.

L4 needs a share count and net debt, which come from EDGAR rather than here, so
the valuation entry point takes them as arguments instead of guessing.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path
from typing import Any

from .features import Feature

CACHE = Path(__file__).resolve().parents[5] / "runtime" / "pit_data" / "av_cache"

FY = "fiscal year"


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None  # reject NaN


def load_estimates(ticker: str, as_of: str) -> tuple[list[dict[str, Any]], str | None]:
    """(rows, snapshot_date). The newest dated snapshot at or before `as_of`.

    There used to be a fallback to an undated `estimates_<ticker>.json` carrying
    a `pit=False` flag "so a caller can refuse to trust it". No caller ever
    refused it — `missing_reason` is set at thirty sites and read at none — and
    the file has never existed (11,169 dated, 0 undated), so the fallback opened
    a file that was not there and returned nothing with a flag nobody checked.
    Absent is now returned as absent, which is what already happened, minus the
    reassurance that something was watching (BUG-014).
    """
    dated = sorted(glob.glob(str(CACHE / f"estimates_*_{ticker}.json")))
    best: tuple[str, str] | None = None
    for path in dated:
        stamp = Path(path).stem.split("_")[1]
        if stamp <= as_of and (best is None or stamp > best[0]):
            best = (stamp, path)
    if best is None:
        return [], None
    stamp, path = best
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return [], stamp
    rows = payload.get("estimates") or []
    return [r for r in rows if isinstance(r, dict)], stamp


def next_report_dates(as_of: str) -> dict[str, str]:
    """ticker -> next scheduled earnings date, from the newest EARNINGS_CALENDAR
    archive at or before `as_of`.

    A long-horizon opening has to name when the next real information arrives,
    and the runner satisfied that by passing the literal "2026-08-20" for every
    company in the universe — INTU's date, applied to 2,344 names. The archives
    have carried the real per-company date all along; nothing read them.

    AV's horizon is three months, so a company whose next report falls outside
    it is simply absent. Absent is returned as absent: the caller passes None
    and `validate` refuses to open a position on a date nobody knows, which is
    the intended behaviour rather than a gap to paper over.

    Only dates strictly after `as_of` are returned. An archive lists reports
    from its own day onward, and this lane reads the newest archive at or
    before `as_of` — which is routinely yesterday's, because the 19:00 run
    starts before the 18:30 AV refresh has finished writing (2026-07-30: the
    archive landed at 19:38, the lane began at 19:00). Without this filter the
    first day of that archive is already past, and 19 INITIATE decisions went
    out naming a next-information date of 2026-07-29 on a 2026-07-30 run.
    """
    import csv
    import io

    archives = sorted(glob.glob(str(CACHE / "earnings_calendar_*.json")))
    best: str | None = None
    for path in archives:
        stamp = Path(path).stem[len("earnings_calendar_"):]
        if stamp <= as_of and (best is None or stamp > Path(best).stem[len("earnings_calendar_"):]):
            best = path
    if best is None:
        return {}
    try:
        payload = json.loads(Path(best).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    out: dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(str(payload.get("csv") or ""))):
        ticker = str(row.get("symbol") or "").upper().strip()
        report = str(row.get("reportDate") or "").strip()
        if not ticker or report <= as_of:
            continue
        # earliest wins: a name can be listed twice when a fiscal year rolls
        if ticker not in out or report < out[ticker]:
            out[ticker] = report
    return out


def estimated_next_report_dates(as_of: str, tickers: list[str]) -> dict[str, str]:
    """ticker -> next report date estimated from the company's own cadence.

    The calendar above has a structural blind spot: eligibility in this lane is
    driven by a fresh filing, and a company that just reported next reports in
    ~3 months — exactly where AV's 3-month calendar horizon ends. On 2026-08-04
    that blackout covered 63 of 137 eligible names (46%), concentrated in the
    freshest ones. An estimate from the company's own reportedDate history is
    honest about being an estimate (callers record the provenance) and far
    better than "nobody knows, so never open".

    Cadence = median gap of the last reported dates in earnings_<T>.json;
    needs at least 4 gaps and a median inside [60, 120] days (quarterly
    reporters only — anything else is a data problem, not a cadence).
    """
    from datetime import date, timedelta
    from statistics import median

    out: dict[str, str] = {}
    for ticker in tickers:
        payload = None
        try:
            payload = json.loads(
                (CACHE / f"earnings_{ticker}.json").read_text(encoding="utf-8")
            )
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            continue
        reported = []
        for row in payload.get("quarterlyEarnings") or []:
            try:
                reported.append(date.fromisoformat(str(row.get("reportedDate"))[:10]))
            except (TypeError, ValueError):
                continue
        reported = sorted(set(reported))
        gaps = [(b - a).days for a, b in zip(reported, reported[1:], strict=False)]
        if len(gaps) < 4:
            continue
        cadence = median(gaps[-8:])
        if not 60 <= cadence <= 120:
            continue
        nxt = reported[-1]
        anchor = date.fromisoformat(as_of)
        while nxt <= anchor:
            nxt += timedelta(days=int(cadence))
        out[ticker] = nxt.isoformat()
    return out


def latest_reported_date(ticker: str, as_of: str) -> str | None:
    """The most recent scheduled report date at or before `as_of`, or None.

    Companion to `estimated_next_report_dates`, off the same cache: that one
    answers "when is the next one", this one answers "has one already
    happened". The lane needed the second question and never asked it.

    A result is announced in a press release; the 10-Q that `features.py` reads
    is filed days later. In that gap the lane's fundamentals are superseded and
    do not know it — on 2026-08-05 Zillow reported Q2 after the close (revenue
    beat, GAAP loss on ~$36M of restructuring, executive changes) while every
    L1/L3 feature behind the standing ADD was 2026Q1, filed 2026-05-06. The
    order would have filled the next morning, into the repricing, on the
    quarter before the one the market had just read.

    `reportedEPS` is not required: the date is the fact that matters, and it is
    populated before the figures are.
    """
    from datetime import date

    try:
        payload = json.loads(
            (CACHE / f"earnings_{ticker}.json").read_text(encoding="utf-8")
        )
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    seen: list[str] = []
    for row in payload.get("quarterlyEarnings") or []:
        reported = str(row.get("reportedDate") or "")[:10]
        try:
            date.fromisoformat(reported)
        except ValueError:
            continue
        if reported <= as_of:
            seen.append(reported)
    return max(seen) if seen else None


def _fiscal_years(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    years = [r for r in rows if str(r.get("horizon") or "").lower() == FY and r.get("date")]
    return sorted(years, key=lambda r: str(r["date"]))


def l2_estimate_persistence(ticker: str, as_of: str) -> dict[str, Feature]:
    """Is the consensus moving, in one direction, across many analysts.

    A single dramatic revision is the event selector's business. What matters
    over two quarters is whether the move persisted and widened.
    """
    rows, stamp = load_estimates(ticker, as_of)
    out: dict[str, Feature] = {}
    years = _fiscal_years(rows)
    if not years:
        reason = "no fiscal-year estimates"
        return {
            name: Feature.missing(reason)
            for name in (
                "eps_revision_30d", "eps_revision_90d", "revision_breadth_30d",
                "fy1_revision_pct", "fy2_revision_pct", "revision_dispersion",
                "revision_reversal_30d", "analyst_count", "estimates_are_pit",
            )
        }

    fy1 = years[0]
    fy2 = years[1] if len(years) > 1 else None

    def _feat(value: float | None, reason: str) -> Feature:
        if value is None:
            return Feature.missing(reason)
        return Feature(
            value=value,
            source_date=str(fy1.get("date")),
            available_at=stamp,
            fiscal_period=FY,
        )

    now = _num(fy1.get("eps_estimate_average"))
    for window, field in (("30d", "eps_estimate_average_30_days_ago"),
                          ("90d", "eps_estimate_average_90_days_ago")):
        prior = _num(fy1.get(field))
        # scale by |prior|: an estimate crossing zero makes a percentage
        # meaningless, and near-zero denominators explode it
        value = (now - prior) / abs(prior) if now is not None and prior else None
        out[f"eps_revision_{window}"] = _feat(value, f"no {window} lookback")

    up = _num(fy1.get("eps_estimate_revision_up_trailing_30_days"))
    down = _num(fy1.get("eps_estimate_revision_down_trailing_30_days"))
    count = _num(fy1.get("eps_estimate_analyst_count"))
    out["revision_breadth_30d"] = _feat(
        (up - down) / count if None not in (up, down) and count else None,
        "no revision counts or analyst count",
    )
    out["analyst_count"] = _feat(count, "no analyst count")

    def _pct(row: dict[str, Any] | None) -> float | None:
        if not row:
            return None
        n, p = _num(row.get("eps_estimate_average")), _num(
            row.get("eps_estimate_average_30_days_ago")
        )
        return (n - p) / abs(p) if n is not None and p else None

    out["fy1_revision_pct"] = _feat(_pct(fy1), "no FY1 lookback")
    out["fy2_revision_pct"] = _feat(_pct(fy2), "no FY2 estimate")

    high, low = _num(fy1.get("eps_estimate_high")), _num(fy1.get("eps_estimate_low"))
    out["revision_dispersion"] = _feat(
        (high - low) / abs(now) if None not in (high, low) and now else None,
        "no high/low estimate",
    )

    # 7-day and 30-day moves pointing opposite ways is a consensus that turned
    # back on itself — the opposite of persistence
    week = _num(fy1.get("eps_estimate_average_7_days_ago"))
    month = _num(fy1.get("eps_estimate_average_30_days_ago"))
    reversal = None
    if now is not None and week and month:
        recent, older = now - week, week - month
        reversal = 1.0 if recent * older < 0 else 0.0
    out["revision_reversal_30d"] = _feat(reversal, "no 7d/30d lookback")

    # Constant by construction now: the loader returns dated snapshots or
    # nothing, so anything that reaches here is point-in-time. Kept because it
    # is what tells the committee reading this bundle that the estimates behind
    # it were the ones on file at the time, not today's restated view.
    out["estimates_are_pit"] = Feature(value=1.0, available_at=stamp)
    return out


def l4_valuation_regime(
    ticker: str,
    as_of: str,
    *,
    price: float | None,
    shares_diluted: float | None,
    net_debt: float | None,
    ttm_ebitda: float | None,
) -> dict[str, Feature]:
    """Cheap or dear relative to what the estimates already imply.

    A company can be improving and still be a poor six-month holding if the
    price has already moved further than the improvement.
    """
    rows, stamp = load_estimates(ticker, as_of)
    years = _fiscal_years(rows)
    out: dict[str, Feature] = {}

    def _feat(value: float | None, reason: str) -> Feature:
        if value is None:
            return Feature.missing(reason)
        return Feature(
            value=value,
            source_date=str(years[0].get("date")) if years else None,
            available_at=stamp,
            fiscal_period=FY,
        )

    fy1 = years[0] if years else None
    fy2 = years[1] if len(years) > 1 else None
    eps1 = _num(fy1.get("eps_estimate_average")) if fy1 else None
    eps2 = _num(fy2.get("eps_estimate_average")) if fy2 else None
    revenue1 = _num(fy1.get("revenue_estimate_average")) if fy1 else None

    forward_pe = price / eps1 if price and eps1 and eps1 > 0 else None
    out["forward_pe"] = _feat(forward_pe, "need price and positive FY1 EPS")
    out["earnings_yield"] = _feat(
        1 / forward_pe if forward_pe else None, "need a positive forward P/E"
    )

    market_cap = price * shares_diluted if price and shares_diluted else None
    ev = market_cap + net_debt if market_cap is not None and net_debt is not None else None
    out["ev_sales"] = _feat(
        ev / revenue1 if ev is not None and revenue1 else None,
        "need enterprise value and FY1 revenue",
    )
    out["ev_ebitda"] = _feat(
        ev / ttm_ebitda if ev is not None and ttm_ebitda else None,
        "need enterprise value and TTM EBITDA",
    )

    # growth-adjusted: a high multiple is only expensive relative to what is
    # being bought. Guard the sign — negative growth makes PEG nonsense.
    growth = (eps2 - eps1) / abs(eps1) if eps1 and eps2 else None
    out["forward_eps_growth"] = _feat(growth, "need FY1 and FY2 EPS estimates")
    out["peg"] = _feat(
        forward_pe / (growth * 100) if forward_pe and growth and growth > 0 else None,
        "need positive forward growth",
    )

    # A z-score against the company's own multiple history needs historical
    # forward estimates. AV only returns the current snapshot's lookbacks, and
    # dated collection began 2026-07-21, so this cannot be computed yet.
    out["valuation_zscore_vs_own_history"] = Feature.missing(
        "needs historical forward estimates; snapshot panel starts 2026-07-21"
    )
    return out


def peer_valuation_percentile(
    value: float | None, peers: list[float]
) -> Feature:
    """Where a multiple sits among peers measured the same day.

    Cross-sectional, so it needs no history — which is why it is the only
    valuation-relative measure available before the snapshot panel matures.
    """
    if value is None or len(peers) < 5:
        return Feature.missing("need a multiple and at least 5 peers")
    below = sum(1 for p in peers if p < value)
    return Feature(value=below / len(peers))


def l5_thesis_fragility(
    l3: dict[str, Feature], concentration: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Fragility from L3 plus, since 2026-08-04, the 10-K customer parse.

    Product and geographic concentration still live in segment tables no
    parser reads; those gaps stay named rather than implied away. The
    customer leg arrives via `concentration` (tenk.customer_concentration):
    a >=20% single-customer share is a fragility reason with the same weight
    as leverage or dilution.
    """
    reasons: list[str] = []
    gaps = ["product_concentration", "geographic_concentration"]
    # The customer leg now has a source: the 10-K parse (tenk.py), passed in by
    # the runner from its point-in-time cache. None still means "no filing said
    # anything recognisable" and stays an honestly named gap.
    if concentration is None or not concentration.get("parsed"):
        gaps.insert(0, "customer_concentration")
    else:
        max_pct = concentration.get("max_customer_pct")
        if max_pct is not None and max_pct >= 0.20:
            reasons.append(
                f"customer_concentration={max_pct:.0%}"
                f" ({concentration.get('customers_over_10pct')} over 10%)"
            )

    def _v(name: str) -> float | None:
        feature = l3.get(name)
        return feature.value if feature else None

    leverage = _v("net_debt_to_ebitda")
    if leverage is not None and leverage > 3.0:
        reasons.append(f"net_debt_to_ebitda={leverage:.1f}")
    dilution = _v("share_count_growth_yoy")
    if dilution is not None and dilution > 0.08:
        reasons.append(f"share_count_growth={dilution:.1%}")
    fcf = _v("ttm_fcf_positive")
    if fcf == 0.0:
        reasons.append("negative TTM free cash flow")
    accruals = _v("accrual_ratio")
    if accruals is not None and accruals > 0.10:
        reasons.append(f"accrual_ratio={accruals:.2f}")

    level = "HIGH" if len(reasons) >= 2 else "MEDIUM" if reasons else "LOW"
    return {
        "level": level,
        "reasons": reasons,
        "unavailable_inputs": gaps,
        "complete": not gaps,
        "customer_concentration_source": (
            f"10-K {concentration.get('accession')} ({concentration.get('filing_date')})"
            if concentration and concentration.get("parsed") else None
        ),
    }
