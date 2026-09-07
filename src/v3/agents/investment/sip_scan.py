"""src/v3/agents/investment/sip_scan.py

After-close stocks-in-play (SIP) universe scan. Part of the Swing Platform
V2 pre-registered protocol (spec freeze commits 5333a9194 + 1c669a058).
Composes the existing market-wide discovery feed + PriceService daily bars
with the frozen screen math in `sip_universe.py`, then appends one
idempotent ledger row per trading day. Observation-only: nothing here feeds
a gate, score, selector, or execution; failures never raise past this
module's boundary — the scheduler job wraps it again for the same reason.

Pure composition module: no new screen math lives here (see sip_universe.py).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from v3.agents.investment import sip_universe as sip

log = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_LEDGER_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_universe_ledger.jsonl"
DEFAULT_ARTIFACT_PATH = _REPO_ROOT / "runtime" / "pool_intelligence" / "sip_universe_latest.json"
DEFAULT_FORWARD_TRACKING_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_forward_tracking.jsonl"
_POOL_CACHE_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "pool_daily_closes_cache.json"

_DAILY_LOOKBACK_DAYS = 60  # calendar days; comfortably covers 21+ trading days

# H1 v2 covariate-capture spec freeze (docs/superpowers/specs/2026-07-13-h1-eval-protocol-v2-design.md).
_COVARIATE_SPEC_FREEZE_SHA = "434c6e873"


def _fetch_ticker_meta(ticker: str) -> dict:
    """sector + market_cap via yfinance .info. Tolerant: any failure -> {}."""
    try:
        import yfinance as yf  # type: ignore[import-untyped]

        info = yf.Ticker(ticker).info or {}
        return {"sector": info.get("sector"), "market_cap": info.get("marketCap")}
    except Exception:
        return {}


def _default_earnings_fetcher() -> Callable[[str], dict]:
    """{"last": iso|None, "next": iso|None} via the existing EarningsService
    (catalyst Stage 0, f1a4b268a). RAISES on lookup failure so the scan can
    record window=None (unknown) — a successful lookup with no earnings is
    {None, None}, which is honestly window=False. Detection: the service's
    success paths carry a `days_since_last_earnings` key; its exception path
    does not.
    """
    from v3.agents.investment.earnings import EarningsService

    service = EarningsService()

    def fetch(ticker: str) -> dict:
        result = service.get_earnings_date(ticker) or {}
        if result.get("skip_earnings"):
            return {"last": None, "next": None}
        if "days_since_last_earnings" not in result:
            raise RuntimeError(str(result.get("warning") or "earnings lookup failed"))
        days_since = result.get("days_since_last_earnings")
        last = (
            (datetime.now(timezone.utc).date() - timedelta(days=int(days_since))).isoformat()
            if days_since is not None
            else None
        )
        return {"last": last, "next": result.get("next_earnings")}

    return fetch


def _fetch_ticker_news(ticker: str) -> list[dict]:
    """Up to 5 {title, publisher, published_at} from the read-only yfinance
    news feed — PIT preservation of "why is it in play" (headlines, unlike
    earnings dates, are not reconstructable later). Raises on failure; the
    scan stores [] and moves on. Handles both yfinance news shapes.
    """
    import yfinance as yf  # type: ignore[import-untyped]

    headlines: list[dict] = []
    for item in yf.Ticker(ticker).news or []:
        content = item.get("content") if isinstance(item.get("content"), dict) else {}
        title = item.get("title") or content.get("title")
        if not title:
            continue
        provider = content.get("provider") or {}
        published = item.get("providerPublishTime") or content.get("pubDate")
        headlines.append(
            {
                "title": str(title),
                "publisher": item.get("publisher") or provider.get("displayName"),
                "published_at": str(published) if published is not None else None,
            }
        )
        if len(headlines) == 5:
            break
    return headlines


def _fetch_intraday_bars(ticker: str) -> list[dict]:
    """30m bars for the last 2 days. Tolerant: network/parse failure -> []."""
    try:
        import yfinance as yf  # type: ignore[import-untyped]

        hist = yf.Ticker(ticker).history(interval="30m", period="2d", auto_adjust=True)
        if hist is None or hist.empty:
            return []
        bars = []
        for idx, row in hist.iterrows():
            bars.append(
                {
                    "date": idx.date().isoformat(),
                    "high": float(row["High"]),
                    "low": float(row["Low"]),
                    "close": float(row["Close"]),
                    "volume": float(row["Volume"]),
                }
            )
        return bars
    except Exception:
        return []


def _read_prior_ledger_row(ledger_path: Path) -> dict | None:
    """Most recent syntactically-valid ledger row. Corrupt-line tolerant."""
    path = Path(ledger_path)
    if not path.exists():
        return None
    last: dict | None = None
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            last = json.loads(line)
        except json.JSONDecodeError:
            continue  # corrupt/truncated line must not block finding an older valid row
    return last


def _track_prior_session_forward(
    ledger_path: Path,
    forward_tracking_path: Path,
    price_service: Any,
    intraday_fetcher: Callable[[str], list[dict]],
    now: datetime,
) -> None:
    """H1 v2 Class A.3 capture hook: forward-track the prior session's
    finalists' T+1 executable-window data. Swallow-and-log: must never abort
    the scan that calls it (see docstring on run_sip_scan).
    """
    try:
        from v3.agents.investment.sip_forward_tracking import record_forward_rows

        prior_row = _read_prior_ledger_row(ledger_path)
        if not prior_row or not prior_row.get("date"):
            return
        if prior_row["date"] >= now.date().isoformat():
            return  # guard: only a PRIOR session, never today's own row
        record_forward_rows(
            forward_tracking_path,
            prior_row,
            price_service=price_service,
            intraday_fetcher=intraday_fetcher,
        )
    except Exception as exc:
        log.warning("SIP forward-tracking hook failed: %s", exc, exc_info=True)


def _pool_cache_tickers() -> list[str]:
    try:
        cached = json.loads(_POOL_CACHE_PATH.read_text())
        return list((cached or {}).get("closes", {}).keys())
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError):
        return []


def _default_candidates() -> tuple[list[str], dict[str, int], dict[str, list[str]]]:
    """Union of the live discovery screener and the pool cache universe."""
    try:
        from v3.agents.investment.discovery import MarketDiscoveryService

        screener_tickers = MarketDiscoveryService()._fetch_yfinance_screener()
    except Exception:
        screener_tickers = []
    pool_tickers = _pool_cache_tickers()
    candidates = list(dict.fromkeys([*screener_tickers, *pool_tickers]))
    source_counts = {"screener": len(screener_tickers), "pool": len(pool_tickers)}
    source_lists = {"screener": screener_tickers, "pool": pool_tickers}
    return candidates, source_counts, source_lists


def run_sip_scan(
    *,
    ledger_path: Path,
    artifact_path: Path,
    candidate_tickers: list[str] | None = None,
    price_service: Any = None,
    intraday_fetcher: Callable[[str], list[dict]] | None = None,
    meta_fetcher: Callable[[str], dict] | None = None,
    earnings_fetcher: Callable[[str], dict] | None = None,
    news_fetcher: Callable[[str], list[dict]] | None = None,
    forward_tracking_path: Path | None = None,
    now: datetime | None = None,
    bootstrap: bool = False,
    replace_feed: bool = False,
    row_finalizer: Callable[[dict], dict] | None = None,
) -> dict:
    """Screen candidates after close and append one idempotent ledger row.

    Candidate feed = union(discovery screeners (network, tolerant -> []),
    pool cache keys, optional `candidate_tickers` watchlist). Tests pass
    `replace_feed=True` so the watchlist IS the whole feed (hermetic, no
    network); production never sets it.

    H1 v2 capture (spec freeze 434c6e873): each finalist also gets per-ticker
    covariates (gap/return/trailing/sector/market_cap/qqq_day_return) and the
    row gets a `provenance` block (raw candidates, per-source lists, a
    screen_results entry for every fetched candidate, and the frozen scan
    params). Capture only: no verdict, no gate, no selector input.

    Class A.3: before its own screen, this also forward-tracks the PRIOR
    session's finalists' T+1 executable-window data into a separate ledger
    (see `sip_forward_tracking.py`) — swallow-and-log, never aborts this scan.
    """
    if price_service is None:
        from v3.agents.investment.prices import PriceService

        price_service = PriceService()
    fetch_intraday = intraday_fetcher or _fetch_intraday_bars
    fetch_meta = meta_fetcher or _fetch_ticker_meta
    fetch_earnings = earnings_fetcher or _default_earnings_fetcher()
    fetch_news = news_fetcher or _fetch_ticker_news
    now = now or datetime.now(timezone.utc)

    _track_prior_session_forward(
        Path(ledger_path),
        Path(forward_tracking_path) if forward_tracking_path else DEFAULT_FORWARD_TRACKING_PATH,
        price_service,
        fetch_intraday,
        now,
    )

    watchlist = list(candidate_tickers or [])
    if replace_feed:
        candidates = list(dict.fromkeys(watchlist))
        source_counts = {"watchlist": len(watchlist)}
        source_lists = {"watchlist": watchlist}
    else:
        candidates, source_counts, source_lists = _default_candidates()
        if watchlist:
            candidates = list(dict.fromkeys([*candidates, *watchlist]))
            source_counts["watchlist"] = len(watchlist)
            source_lists["watchlist"] = watchlist

    end_date = now.date().isoformat()
    start_date = (now.date() - timedelta(days=_DAILY_LOOKBACK_DAYS)).isoformat()

    # Pass 1: fetch daily bars for every candidate. The scan date is the
    # CONSENSUS (max) last-bar date across successful fetches — latching to
    # the first fetch would let one halted/stale ticker poison the row date
    # (the H1 forward-return axis key) and every finalist's vwap session filter.
    fetched: list[tuple[str, list[dict]]] = []
    fetch_failed_tickers: list[str] = []
    for ticker in candidates:
        try:
            bars = price_service.get_price_range(ticker, start_date, end_date)
        except Exception:
            bars = []  # observation-only scan: one bad ticker must not thin the rest
        if bars:
            fetched.append((ticker, bars))
        else:
            fetch_failed_tickers.append(ticker)

    if not fetched:
        return {"skipped": "no_daily_bars"}
    scan_date = max(bars[-1]["date"] for _, bars in fetched)

    # Pass 2: screen only tickers whose last bar IS the consensus session;
    # stale tickers are excluded even if their metrics would pass. Every
    # fetched candidate (screened in or out, plus fetch failures) gets a
    # screen_results entry so provenance covers the full candidate list.
    stale_excluded = 0
    screened_rows: list[dict] = []
    screen_results: list[dict] = [
        {"ticker": t, "passed": False, "fail_reason": "fetch_fail"} for t in fetch_failed_tickers
    ]
    for ticker, bars in fetched:
        if bars[-1]["date"] != scan_date:
            stale_excluded += 1
            screen_results.append({"ticker": ticker, "passed": False, "fail_reason": "stale"})
            continue
        volumes = [bar["volume"] for bar in bars]
        metrics = {
            "rvol": sip.rvol(volumes),
            "close": bars[-1]["close"],
            "dollar_vol": sip.avg_dollar_vol(bars),
            "atrp": sip.atr_pct(bars),
        }
        fail_reason = sip.screen_fail_reason(metrics)
        screen_results.append({"ticker": ticker, "passed": fail_reason == "none", "fail_reason": fail_reason})
        if fail_reason == "none":
            screened_rows.append({**metrics, "ticker": ticker, "daily_bar": bars[-1], "bars": bars})

    finalists = sip.rank_and_cap(screened_rows)
    scan_counts = {
        "fetched": len(fetched),
        "fetch_failed": len(fetch_failed_tickers),
        "stale_excluded": stale_excluded,
        "screened_out": len(fetched) - stale_excluded - len(screened_rows),
        "finalists": len(finalists),
    }

    # One extra daily fetch for the qqq_day_return covariate; tolerant -> None.
    try:
        qqq_bars = price_service.get_price_range("QQQ", start_date, end_date)
    except Exception:
        qqq_bars = []
    qqq_day_return = sip.day_return(qqq_bars) if qqq_bars else None

    covariate_fetch_failed = 0
    tickers: list[dict] = []
    for finalist in finalists:
        daily_bar = finalist["daily_bar"]
        bars = finalist["bars"]
        try:
            intraday_bars = fetch_intraday(finalist["ticker"])
        except Exception:
            intraday_bars = []
        session_bars = [bar for bar in intraday_bars if bar.get("date") == scan_date]
        try:
            meta = fetch_meta(finalist["ticker"]) or {}
        except Exception:
            meta = {}
        sector, market_cap = meta.get("sector"), meta.get("market_cap")
        if sector is None or market_cap is None:
            covariate_fetch_failed += 1
        # Catalyst capture Stage 0 (f1a4b268a) — OBSERVATIONAL ONLY, feeds no
        # gate/score/selector/lane. Fetch failure => window None (unknown),
        # never False (which would assert "no earnings").
        gap = sip.gap_pct(bars)
        try:
            earnings = fetch_earnings(finalist["ticker"]) or {}
            earnings_window: bool | None = sip.earnings_in_window(
                row_date=scan_date,
                prior_session=bars[-2]["date"] if len(bars) >= 2 else None,
                earnings_last=earnings.get("last"),
                earnings_next=earnings.get("next"),
            )
        except Exception:
            earnings, earnings_window = {}, None
        try:
            headlines = list(fetch_news(finalist["ticker"]) or [])[:5]
        except Exception:
            headlines = []
        tickers.append(
            {
                "ticker": finalist["ticker"],
                "rvol": finalist["rvol"],
                "atrp": finalist["atrp"],
                "dollar_vol": finalist["dollar_vol"],
                "open": daily_bar["open"],
                "high": daily_bar["high"],
                "low": daily_bar["low"],
                "close": daily_bar["close"],
                "vwap": sip.session_vwap(session_bars),
                "prior_close": bars[-2]["close"] if len(bars) >= 2 else None,
                "gap_pct": gap,
                "day_return": sip.day_return(bars),
                "trailing_ret_5d": sip.trailing_ret(bars, 5),
                "trailing_ret_20d": sip.trailing_ret(bars, 20),
                "dist_from_20d_high_pct": sip.dist_from_high_pct(bars, 20),
                "qqq_day_return": qqq_day_return,
                "sector": sector,
                "market_cap": market_cap,
                "market_cap_bucket": sip.market_cap_bucket(market_cap),
                "earnings_tag": ["earnings"] if earnings_window else [],
                "earnings_window": earnings_window,
                "earnings_last": earnings.get("last"),
                "earnings_next": earnings.get("next"),
                "catalyst_family": sip.catalyst_family(gap_pct=gap, earnings_window=earnings_window),
                "headlines": headlines,
            }
        )

    # Amendment f763faaf8: a vwap-less finalist is excluded from BOTH H1
    # cohorts symmetrically; this count makes a degraded intraday feed visible
    # from the ledger alone instead of silently thinning the cohorts.
    scan_counts["vwap_missing"] = sum(1 for t in tickers if t.get("vwap") is None)

    row = sip.build_sip_ledger_row(
        date=scan_date,
        tickers=tickers,
        source_counts=source_counts,
        scan_time=now.isoformat(),
        bootstrap=bootstrap,
    )
    row["scan_counts"] = scan_counts  # quiet day vs degraded feed, visible from the ledger alone
    row["provenance"] = {
        "raw_candidates": candidates,
        "source_lists": source_lists,
        "screen_results": screen_results,
        "scan_params": {
            "rvol_min": sip.RVOL_MIN,
            "price_min": sip.PRICE_MIN,
            "dollar_vol_min": sip.DOLLAR_VOL_MIN,
            "atrp_min": sip.ATRP_MIN,
            "universe_cap": sip.UNIVERSE_CAP,
            "daily_lookback_days": _DAILY_LOOKBACK_DAYS,
            "spec_freeze_sha": _COVARIATE_SPEC_FREEZE_SHA,
        },
        "covariate_fetch_failed": covariate_fetch_failed,
    }
    if row_finalizer is not None:
        # Lane-specific annotations (e.g. the full-market lane's coverage
        # block) merged before the single write — the row on disk, the
        # artifact, and the return value stay one object.
        row.update(row_finalizer(row) or {})
    if not sip.record_sip_row(Path(ledger_path), row):
        return {"skipped": "duplicate_date"}

    artifact_path = Path(artifact_path)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(json.dumps(row, indent=2))
    return row
