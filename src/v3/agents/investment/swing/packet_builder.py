"""Deterministic CandidatePacket construction from AV selector events + cache.

Every number the committee reads is computed here, from the same cached AV
daily payloads the selector itself read. Missing inputs become None, never a
fabricated value — the packet's own blockers() then decides whether the gap is
fatal (no ATR) or merely stated (no sector RS).

SPY / QQQ / sector regimes are classified here from the same cached series.
VIX and breadth stay UNKNOWN because nothing in this chain measures them —
UNKNOWN is the absence of a measurement, and the committee is told to read it
that way rather than as NEUTRAL.
"""

from __future__ import annotations

from datetime import date as _date_cls, timedelta
from statistics import fmean
from typing import Any

from v3.agents.investment.swing.packet import (
    SWING_POLICY,
    CandidatePacket,
    EventEvidence,
    MarketContext,
    OptionsContext,
    PriceStructure,
)
from v3.agents.investment.v3_tradingagents.av_event_features import (
    daily_closes_and_volumes,
    dollar_volume_z,
    event_age_trading_days,
)


def _date(iso: str) -> _date_cls:
    return _date_cls.fromisoformat(iso[:10])


_SETUP_BY_FAMILY = {
    "earnings_event": "earnings_gap_continuation_long_v1",
    "revision_shock": "av_revision_shock",
    "news_shock": "av_news_shock",
}


# Below this many same-sector names the "sector" is a handful of idiosyncratic
# tickers; same floor the long lane's percentile helpers use (MIN_PEER_COHORT).
_MIN_SECTOR_COHORT = 5


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _bars(daily_payload: dict[str, Any]) -> dict[str, dict[str, float]]:
    series_key = next((k for k in daily_payload if "Time Series" in k), None)
    rows = daily_payload.get(series_key) or {}
    out: dict[str, dict[str, float]] = {}
    for date, bar in rows.items():
        parsed = {
            "open": _num(bar.get("1. open")),
            "high": _num(bar.get("2. high")),
            "low": _num(bar.get("3. low")),
            "close": _num(bar.get("4. close")),
            "adj": _num(bar.get("5. adjusted close")),
            "volume": _num(bar.get("6. volume")),
        }
        if None not in (parsed["open"], parsed["high"], parsed["low"], parsed["close"],
                        parsed["volume"]):
            out[date] = parsed
    return out


def _atr_14(bars: dict[str, dict[str, float]], dates: list[str], upto: str) -> float | None:
    """Mean true range over the 14 completed bars ending at `upto`."""
    window = [d for d in dates if d <= upto][-15:]
    if len(window) < 15:
        return None
    trs = []
    for prev, cur in zip(window, window[1:], strict=False):
        h, low, pc = bars[cur]["high"], bars[cur]["low"], bars[prev]["close"]
        trs.append(max(h - low, abs(h - pc), abs(low - pc)))
    return fmean(trs)


def _ema(values: list[float], span: int) -> float | None:
    if len(values) < span:
        return None
    k = 2.0 / (span + 1.0)
    ema = fmean(values[:span])
    for v in values[span:]:
        ema = v * k + ema * (1.0 - k)
    return ema


#: House regime line, matching `risk_off_ma_days` / the `qqq_200dma` signal in
#: shadow_live.risk_off_signal. Two lines, not one, so NEUTRAL is a measurement:
#: above the slow line but under the fast one is a real state and must not
#: collapse into either extreme — nor into UNKNOWN, which means nobody looked.
_REGIME_SLOW, _REGIME_FAST = 200, 50


def _regime(payload: dict[str, Any] | None, upto: str) -> str:
    """RISK_ON / NEUTRAL / RISK_OFF for an index series as of `upto`.

    Computed from the AV daily cache the packet already reads rather than
    `risk_off_signal.compute_risk_off_state`, which downloads from yfinance:
    that would put a live vendor call inside packet construction, once per
    candidate, on the premarket path.
    """
    if not payload:
        return "UNKNOWN"
    bars = _bars(payload)
    closes = [bars[d]["close"] for d in sorted(bars) if d <= upto]
    if len(closes) < _REGIME_SLOW:
        return "UNKNOWN"
    last = closes[-1]
    if last < fmean(closes[-_REGIME_SLOW:]):
        return "RISK_OFF"
    return "RISK_ON" if last > fmean(closes[-_REGIME_FAST:]) else "NEUTRAL"


#: Desk-standard VIX level lines. Calibration knobs, not constants.
_VIX_LOW, _VIX_ELEVATED, _VIX_STRESS = 15.0, 20.0, 30.0


def _vix_regime(payload: dict[str, Any] | None, upto: str) -> str:
    """LOW / NORMAL / ELEVATED / STRESS from the latest VIX close as of `upto`."""
    if not payload:
        return "UNKNOWN"
    bars = _bars(payload)
    closes = [bars[d]["close"] for d in sorted(bars) if d <= upto]
    if not closes:
        return "UNKNOWN"
    level = closes[-1]
    if level < _VIX_LOW:
        return "LOW"
    if level < _VIX_ELEVATED:
        return "NORMAL"
    return "ELEVATED" if level < _VIX_STRESS else "STRESS"


# ponytail: breadth proxied by RSP-vs-SPY 20d relative return (equal-weight
# participation), ±0.5% neutral band. True breadth (% of the full universe
# above its MAs) is the frozen fullmarket infra; swap the source here when it
# unfreezes.
_BREADTH_WINDOW, _BREADTH_BAND = 20, 0.005


def _breadth_state(
    rsp_payload: dict[str, Any] | None, spy_payload: dict[str, Any] | None, upto: str
) -> str:
    """EXPANDING / NEUTRAL / CONTRACTING from equal-weight vs cap-weight tape."""
    rel: list[float] = []
    for payload in (rsp_payload, spy_payload):
        if not payload:
            return "UNKNOWN"
        bars = _bars(payload)
        closes = [bars[d]["close"] for d in sorted(bars) if d <= upto]
        if len(closes) < _BREADTH_WINDOW + 1:
            return "UNKNOWN"
        rel.append(closes[-1] / closes[-(_BREADTH_WINDOW + 1)] - 1.0)
    spread = rel[0] - rel[1]
    if spread > _BREADTH_BAND:
        return "EXPANDING"
    return "CONTRACTING" if spread < -_BREADTH_BAND else "NEUTRAL"


# Mega-caps whose reports move the whole tape: a swing entry made two sessions
# before one carries beta-event risk no candidate-level field can show.
_MEGACAP_EARNINGS_WATCH = frozenset(
    {"NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "AVGO", "TSLA"}
)
# ponytail: 7 calendar days ~ 5 sessions; swap for a trading calendar if one lands
_UPCOMING_EARNINGS_WINDOW_DAYS = 7


def _upcoming_megacap_earnings(
    rows: list[dict[str, Any]] | None, as_of_date: str
) -> list[str] | None:
    """Watched mega-cap reports from `as_of_date` (INCLUSIVE — a post-market
    print on the decision day is still ahead of an 08:00 ET decision) through
    the window. None without a calendar — UNKNOWN, not "nothing scheduled".
    Rows are the parsed AV EARNINGS_CALENDAR archive (symbol/reportDate
    columns), stripped like estimates.py reads them — the archives have
    carried padded fields before.
    """
    if rows is None:
        return None
    horizon = (_date(as_of_date) + timedelta(days=_UPCOMING_EARNINGS_WINDOW_DAYS)).isoformat()
    # earliest wins: a name can be listed twice when a fiscal year rolls
    best: dict[str, str] = {}
    for row in rows:
        symbol = str(row.get("symbol") or "").upper().strip()
        report_date = str(row.get("reportDate") or "").strip()
        if not symbol or not report_date:
            continue
        if symbol in _MEGACAP_EARNINGS_WATCH and as_of_date <= report_date <= horizon:
            best[symbol] = min(report_date, best.get(symbol, "9999-99-99"))
    return [f"{s} {d}" for d, s in sorted((d, s) for s, d in best.items())]


def _trailing_return(
    bars: dict[str, dict[str, float]], dates: list[str], upto: str, n: int
) -> float | None:
    window = [d for d in dates if d <= upto][-(n + 1):]
    if len(window) < n + 1:
        return None
    start, end = bars[window[0]]["adj"], bars[window[-1]]["adj"]
    if not start or not end or start <= 0:
        return None
    return end / start - 1.0


def build_packet(
    event: dict[str, Any],
    daily_payload: dict[str, Any],
    *,
    as_of_timestamp: str,
    selector_policy: str,
    spy_payload: dict[str, Any] | None = None,
    sector_payloads: dict[str, Any] | None = None,
    event_day_bars: list[dict[str, Any]] | None = None,
    qqq_payload: dict[str, Any] | None = None,
    sector_etf: str | None = None,
    sector_etf_payload: dict[str, Any] | None = None,
    vix_payload: dict[str, Any] | None = None,
    rsp_payload: dict[str, Any] | None = None,
    earnings_calendar_rows: list[dict[str, Any]] | None = None,
    next_report_date: str | None = None,
    slate_peers: list[str] | None = None,
    options_summary: dict[str, Any] | None = None,
) -> CandidatePacket:
    """Raises ValueError when no usable event-day bar exists (caller fails closed)."""
    raw = event.get("raw_features") or {}
    bars = _bars(daily_payload)
    dates = sorted(bars)
    as_of_date = str(as_of_timestamp)[:10]

    day0 = str(raw.get("day0") or event.get("event_occurred_at") or "")[:10]
    usable = [d for d in dates if d <= as_of_date]
    if not usable:
        raise ValueError(f"no completed daily bar at or before {as_of_date}")
    bar_date = day0 if day0 in bars and day0 <= as_of_date else usable[-1]
    # The decision-day tape, distinct from the event bar: for a 3-day-old event
    # the two differ by up to 3 sessions, and plans drawn only on the event bar
    # came out unreachable or already-filled (52-decision review, 2026-08-07).
    current_bar_date = usable[-1]
    # The SPY guard below refuses a stale benchmark; the same failure exists on
    # the ticker's own series (a frozen daily cache silently prices the packet
    # on a bar from weeks ago). Longest legitimate gap between the last
    # completed bar and as_of is a long weekend, so anything wider is a frozen
    # cache, not a calendar. Anchored on the NEWEST bar, not the event bar —
    # measuring from day0 conflated event age (legitimate, capped elsewhere)
    # with cache freshness and let a frozen cache hide behind a young event.
    # ponytail: calendar-day heuristic, swap for a trading calendar if one lands
    gap_days = (_date(as_of_date) - _date(current_bar_date)).days
    if gap_days > 5:
        raise ValueError(
            f"stale daily cache: last usable bar {current_bar_date} is {gap_days} days "
            f"before as_of {as_of_date}"
        )
    prior = [d for d in dates if d < bar_date]
    if not prior:
        raise ValueError(f"no prior bar before {bar_date}")
    bar, prior_bar = bars[bar_date], bars[prior[-1]]

    atr = _atr_14(bars, dates, bar_date)
    closes = [bars[d]["close"] for d in dates if d <= bar_date]
    ema20 = _ema(closes[-60:], 20)
    ema_dist_atr = (bar["close"] - ema20) / atr if (ema20 is not None and atr) else None

    prior20 = prior[-20:]
    prior_20d_high = max(bars[d]["high"] for d in prior20) if len(prior20) == 20 else None
    high_dist = (bar["close"] / prior_20d_high - 1.0) if prior_20d_high else None
    if prior_20d_high is None:
        breakout = "NONE"
    elif bar["close"] > prior_20d_high:
        breakout = "CONFIRMED"
    elif bar["high"] > prior_20d_high:
        breakout = "TESTING"
    else:
        breakout = "NONE"
    # Pullback shares breakout's anchor: depth below the same prior-20d high, in
    # the same ATR units the extension state already uses. The two are therefore
    # complementary rather than two opinions about one tape — depth <= 0 means
    # the close is at or through the high, which is breakout's territory, not a
    # pullback. The trend condition (still at or above EMA20) is what separates
    # "eased off after an advance" from "rolling over", and 2.0 ATR is the same
    # displacement extension_state already calls EXTENDED, reused rather than
    # picked: nothing here is fitted to outcomes (arm B's baseline rule reads it).
    pullback_depth_atr = (
        (prior_20d_high - bar["close"]) / atr if (prior_20d_high and atr) else None
    )
    if pullback_depth_atr is None or ema_dist_atr is None or pullback_depth_atr <= 0:
        pullback = "NONE"
    elif pullback_depth_atr <= 2.0 and ema_dist_atr >= 0:
        pullback = "SHALLOW"
    else:
        pullback = "DEEP"

    if ema_dist_atr is None:
        extension = "NORMAL"
    elif abs(ema_dist_atr) > 3.5:
        extension = "EXTREME"
    elif abs(ema_dist_atr) > 2.0:
        extension = "EXTENDED"
    else:
        extension = "NORMAL"

    _dates2, _rc, _adj, dollar_vol = daily_closes_and_volumes(daily_payload)
    vol_z = dollar_volume_z(dollar_vol, _dates2, bar_date)

    rs: dict[str, float | None] = {"1d": None, "5d": None, "20d": None}
    if spy_payload:
        spy_bars = _bars(spy_payload)
        spy_dates = sorted(spy_bars)
        # A stale benchmark series silently compares different date windows
        # (found live 2026-07-28: SPY frozen at 07-17 vs tickers at 07-28).
        # RS is only computed when SPY has the same event-day bar; otherwise
        # it is honestly missing rather than plausibly wrong.
        if bar_date in spy_bars:
            for label, n in (("1d", 1), ("5d", 5), ("20d", 20)):
                own = _trailing_return(bars, dates, bar_date, n)
                spy = _trailing_return(spy_bars, spy_dates, bar_date, n)
                if own is not None and spy is not None:
                    rs[label] = own - spy

    # Sector RS mirrors the SPY block above: an equal-weight basket of
    # same-sector names, each required to share the event-day bar so every
    # member's window covers the same dates. Below the cohort floor the
    # cross-section is a handful of idiosyncratic names, not a sector — the
    # same floor the long lane's percentile helpers use.
    sector_rs: dict[str, float | None] = {"1d": None, "5d": None, "20d": None}
    if sector_payloads:
        member_series: list[tuple[dict[str, dict[str, float]], list[str]]] = []
        for payload in sector_payloads.values():
            member_bars = _bars(payload or {})
            if bar_date in member_bars:
                member_series.append((member_bars, sorted(member_bars)))
        if len(member_series) >= _MIN_SECTOR_COHORT:
            for label, n in (("1d", 1), ("5d", 5), ("20d", 20)):
                own = _trailing_return(bars, dates, bar_date, n)
                member_returns = [
                    ret
                    for m_bars, m_dates in member_series
                    if (ret := _trailing_return(m_bars, m_dates, bar_date, n)) is not None
                ]
                if own is not None and len(member_returns) >= _MIN_SECTOR_COHORT:
                    sector_rs[label] = own - fmean(member_returns)

    # Event-day VWAP from the cached intraday bars of the bar actually used.
    # Volume-weighted typical price; None stays honest when bars are absent —
    # the committee has been reasoning around "VWAP: n/a" since day one.
    # Only when the packet's price bar IS the event day: a portfolio-review
    # seat carries day0=today, whose session is still printing, and comparing
    # yesterday's completed close against half of today's VWAP is a number
    # with the right name and the wrong meaning (caught live 2026-08-04:
    # PBF's review packet fetched 10:40's partial session).
    day_vwap: float | None = None
    vwap_distance: float | None = None
    if event_day_bars and day0 == bar_date:
        weighted = 0.0
        total_volume = 0.0
        for b in event_day_bars:
            h, low_, c, v = b.get("high"), b.get("low"), b.get("close"), b.get("volume")
            if None in (h, low_, c) or not v or float(v) <= 0:
                continue
            weighted += (float(h) + float(low_) + float(c)) / 3.0 * float(v)
            total_volume += float(v)
        if total_volume > 0:
            day_vwap = weighted / total_volume
            vwap_distance = bar["close"] / day_vwap - 1.0 if day_vwap else None

    hl_range = bar["high"] - bar["low"]
    surprise_pct = _num(raw.get("eps_surprise_pct"))
    age = raw.get("event_age_trading_days")
    if age is None:
        age = event_age_trading_days(day0, as_of_date, dates) if day0 else None

    upcoming_megacaps = _upcoming_megacap_earnings(earnings_calendar_rows, as_of_date)

    return CandidatePacket(
        ticker=str(event.get("ticker") or "").upper(),
        as_of_timestamp=as_of_timestamp,
        policy_version=SWING_POLICY,
        selector_policy=selector_policy,
        setup_family=_SETUP_BY_FAMILY.get(
            str(event.get("primary_family") or ""), str(event.get("primary_family") or "unknown")
        ),
        event_id=str(event.get("event_id") or ""),
        event_type=str(event.get("primary_family") or ""),
        event_timestamp=str(event.get("event_occurred_at") or ""),
        source_publication_timestamps=[
            t for t in [str(event.get("information_available_at") or "")] if t
        ],
        lane_eligible_at=str(event.get("lane_eligible_at") or "") or None,
        event_age_trading_days=int(age) if age is not None else None,
        next_report_date=next_report_date,
        evidence=EventEvidence(
            surprise_pct=surprise_pct / 100.0 if surprise_pct is not None else None,
            analyst_revision_breadth=_num(raw.get("revision_breadth")),
            event_materiality=_num(raw.get("filing_completeness_score")),
            # The selector emits "unique_article_clusters"; "cluster_count" is
            # kept as a fallback for older artifacts but never existed live —
            # this field was None on every packet before 2026-07-31.
            duplicate_cluster_count=(
                int(_num(raw.get("unique_article_clusters")) or _num(raw.get("cluster_count")))
                if _num(raw.get("unique_article_clusters")) is not None
                or _num(raw.get("cluster_count")) is not None
                else None
            ),
            consensus_before_event=_num(raw.get("consensus_eps")),
            actual_value=_num(raw.get("actual_eps")),
            consensus_eps_now=_num(raw.get("eps_now")),
            consensus_eps_baseline=_num(raw.get("eps_baseline")),
            consensus_delta_scaled=_num(raw.get("delta_scaled")),
            revision_velocity=_num(raw.get("revision_velocity")),
            revision_participation=_num(raw.get("revision_participation")),
            revision_up_7d=_num(raw.get("revision_up_7d")),
            revision_down_7d=_num(raw.get("revision_down_7d")),
            analyst_count=_num(raw.get("analyst_count")),
            revision_window_days=_num(raw.get("snapshot_gap_days")),
            revision_pct_meaningful=(
                bool(raw["relative_pct_valid"])
                if raw.get("relative_pct_valid") is not None
                else None
            ),
            sue=_num(raw.get("sue")),
            sue_xs_pct=_num((event.get("cross_section_scores") or {}).get("sue_pct")),
            earnings_report_time=(
                str(raw["report_time"]) if raw.get("report_time") else None
            ),
            news_weighted_article_count=_num(raw.get("weighted_article_count")),
            news_unique_sources=(
                int(_num(raw.get("unique_sources")))
                if _num(raw.get("unique_sources")) is not None
                else None
            ),
            news_weighted_sentiment=_num(raw.get("weighted_sentiment")),
            news_top_source_share=_num(raw.get("top_source_share")),
            news_relevance_mass=_num(raw.get("relevance_mass")),
            news_sentiment_dispersion=_num(raw.get("sentiment_dispersion")),
            news_staleness=_num(raw.get("staleness")),
        ),
        price=PriceStructure(
            current_bar_date=current_bar_date,
            current_close=bars[current_bar_date]["close"],
            prior_close=prior_bar["close"],
            open=bar["open"],
            high=bar["high"],
            low=bar["low"],
            close=bar["close"],
            volume=bar["volume"],
            gap_pct=bar["open"] / prior_bar["close"] - 1.0 if prior_bar["close"] else None,
            atr_14=atr,
            atr_pct=atr / bar["close"] if atr and bar["close"] else None,
            volume_zscore=vol_z,
            dollar_volume=bar["close"] * bar["volume"],
            close_location_value=(bar["close"] - bar["low"]) / hl_range if hl_range > 0 else None,
            distance_from_ema20_atr=ema_dist_atr,
            relative_strength_spy_1d=rs["1d"],
            relative_strength_spy_5d=rs["5d"],
            relative_strength_spy_20d=rs["20d"],
            relative_strength_sector_1d=sector_rs["1d"],
            relative_strength_sector_5d=sector_rs["5d"],
            relative_strength_sector_20d=sector_rs["20d"],
            day_vwap=day_vwap,
            distance_from_vwap=vwap_distance,
            prior_20d_high=prior_20d_high,
            prior_20d_high_distance=high_dist,
            breakout_state=breakout,
            pullback_state=pullback,
            extension_state=extension,
        ),
        # Regimes as of the decision-day tape, not the event bar: the committee
        # is told what the market is doing now, and for a 3-day-old event those
        # differ by three sessions. VIX rides the nightly refresh's cached
        # series (daily_VIX.json, yfinance-sourced offline) and breadth the
        # RSP/SPY proxy; a missing cache degrades to UNKNOWN, never to a guess.
        market=MarketContext(
            spy_regime=_regime(spy_payload, current_bar_date),
            qqq_regime=_regime(qqq_payload, current_bar_date),
            sector_etf=sector_etf,
            sector_regime=_regime(sector_etf_payload, current_bar_date),
            vix_regime=_vix_regime(vix_payload, current_bar_date),
            breadth_state=_breadth_state(rsp_payload, spy_payload, current_bar_date),
            upcoming_megacap_earnings=upcoming_megacaps,
            slate_peers=slate_peers,
        ),
        options=(
            OptionsContext(
                chain_date=str(options_summary.get("chain_date") or "") or None,
                expiry=str(options_summary.get("expiry") or "") or None,
                dte=(
                    int(_num(options_summary.get("dte")))
                    if _num(options_summary.get("dte")) is not None
                    else None
                ),
                atm_strike=_num(options_summary.get("atm_strike")),
                atm_iv=_num(options_summary.get("atm_iv")),
                implied_move_pct=_num(options_summary.get("implied_move_pct")),
                put_call_oi_ratio=_num(options_summary.get("put_call_oi_ratio")),
            )
            if options_summary
            else None
        ),
    )
