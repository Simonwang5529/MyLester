"""AV event selector v1.1 — orchestration and capacity allocation.

Spec: docs/superpowers/specs/2026-07-27-v3-av-event-selector-design.md.
Detection runs in two passes per family (per-ticker features, then
cross-sectional percentiles) so no fixed absolute thresholds leak in where the
spec demands standardization. Everything here is pure over SelectorInputs;
I/O lives in load_selector_inputs and the scripts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from v3.agents.investment.v3_tradingagents.av_event_features import (
    cross_section_percentile,
    daily_closes_and_volumes,
    day0_return,
    dollar_volume_z,
    empirical_percentile,
    event_age_trading_days,
    expected_latest_trading_day,
    filing_completeness_score,
    match_fiscal_row,
    mean_of_available,
    median_dollar_volume,
    pick_fiscal_row,
    revision_features,
    robust_z,
    standardized_unexpected_earnings,
)
from v3.agents.investment.v3_tradingagents.av_event_models import (
    AV_SELECTOR_POLICY,
    DQ_INSUFFICIENT_HISTORY,
    DQ_INVALID_PAYLOAD,
    DQ_NOT_COVERED,
    DQ_STALE_CACHE,
    FAMILY_EARNINGS,
    FAMILY_NEWS,
    FAMILY_REVISION,
    AvEvent,
    AvSelectorConfig,
    Rejection,
    earnings_lane_eligible,
    sha256_short,
)
from v3.agents.investment.v3_tradingagents.av_news_dedup import (
    aggregate_news,
    dedup_articles,
    title_token_similarity,
)


@dataclass
class SelectorInputs:
    selector_date: str
    selector_cutoff_at: str
    calendar: list[str]
    universe: list[dict[str, Any]]
    open_positions: list[str]
    daily: dict[str, dict[str, Any]] = field(default_factory=dict)
    estimates_current: dict[str, dict[str, Any]] = field(default_factory=dict)
    estimates_baseline: dict[str, dict[str, Any]] = field(default_factory=dict)
    estimates_baseline_gap_days: float = 7.0
    revision_history: dict[str, list[float]] = field(default_factory=dict)
    earnings: dict[str, dict[str, Any]] = field(default_factory=dict)
    news_today: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    news_volume_history: dict[str, list[float]] = field(default_factory=dict)
    sentiment_history: dict[str, list[float]] = field(default_factory=dict)
    # trailing 簇代表标题(PIT: selector_date 之前),staleness 的语料;
    # 研究侧已验证的 Tetlock 机制——回锅肉 vs 新信息(2026-08 news-link 研究)
    news_title_history: dict[str, list[str]] = field(default_factory=dict)
    cooldown_state: dict[str, str] = field(default_factory=dict)
    input_snapshot_hashes: dict[str, str] = field(default_factory=dict)
    # The estimates snapshot the revision family was computed from — collected
    # 17:30 ET, so on a morning run it is a previous day's file. That date is
    # when the revision became knowable; the selector's own cutoff is not.
    estimates_snapshot_date: str = ""


def _universe_tickers(inputs: SelectorInputs) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("ticker") or "").upper(): row
        for row in inputs.universe
        if row.get("ticker")
    }


def _market_gate(
    ticker: str, inputs: SelectorInputs, config: AvSelectorConfig
) -> Rejection | None:
    """§8.1 market-data hard gates, fail-closed with typed reasons."""
    payload = inputs.daily.get(ticker)
    if not payload:
        return Rejection(ticker, "market", DQ_NOT_COVERED, "no daily payload")
    dates, raw_close, _adj, dollar_vol = daily_closes_and_volumes(payload)
    if not dates:
        return Rejection(ticker, "market", DQ_INVALID_PAYLOAD, "empty daily series")
    expected = expected_latest_trading_day(inputs.selector_date, inputs.calendar)
    latest = dates[-1]
    if expected is None or latest < expected:
        return Rejection(
            ticker, "market", DQ_STALE_CACHE, f"latest bar {latest} < expected {expected}"
        )
    price = raw_close.get(latest)
    if price is None or price < config.min_price:
        return Rejection(ticker, "market", "price_below_min", f"price={price}")
    mdv = median_dollar_volume(dollar_vol, dates, as_of=inputs.selector_date)
    if mdv is None:
        return Rejection(ticker, "market", DQ_INSUFFICIENT_HISTORY, "20d liquidity window incomplete")
    if mdv < config.min_dollar_volume:
        return Rejection(ticker, "market", "liquidity_below_floor", f"mdv={mdv:.0f}")
    return None


def _latest_price(inputs: SelectorInputs, ticker: str) -> float | None:
    payload = inputs.daily.get(ticker) or {}
    dates, raw_close, _adj, _dv = daily_closes_and_volumes(payload)
    return raw_close.get(dates[-1]) if dates else None


# --- T1 detection ---------------------------------------------------------------


def _detect_revision_candidates(
    inputs: SelectorInputs, config: AvSelectorConfig, gated: set[str]
) -> tuple[list[dict[str, Any]], list[Rejection]]:
    candidates: list[dict[str, Any]] = []
    rejections: list[Rejection] = []
    for ticker in sorted(gated):
        payload = inputs.estimates_current.get(ticker)
        if not payload:
            rejections.append(Rejection(ticker, FAMILY_REVISION, DQ_NOT_COVERED, "no estimates snapshot"))
            continue
        estimates = payload.get("estimates") or []
        row = pick_fiscal_row(estimates, as_of=inputs.selector_date)
        if row is None:
            rejections.append(Rejection(ticker, FAMILY_REVISION, DQ_INVALID_PAYLOAD, "no future fiscal-year row"))
            continue
        try:
            analyst_count = float(row.get("eps_estimate_analyst_count") or 0)
        except (TypeError, ValueError):
            analyst_count = 0.0
        if analyst_count < config.min_analysts:
            rejections.append(
                Rejection(ticker, FAMILY_REVISION, "analyst_count_below_min", f"count={analyst_count:g}")
            )
            continue
        fiscal_date = str(row.get("date") or "")
        baseline_payload = inputs.estimates_baseline.get(ticker)
        baseline_eps = None
        gap_days = inputs.estimates_baseline_gap_days
        if baseline_payload:
            baseline_row = match_fiscal_row(
                baseline_payload.get("estimates") or [], fiscal_date_ending=fiscal_date
            )
            if baseline_row is None:
                # §4.3: horizon rolled over between snapshots — not a revision.
                rejections.append(
                    Rejection(ticker, FAMILY_REVISION, "fiscal_period_rollover", fiscal_date)
                )
                continue
            try:
                baseline_eps = float(baseline_row.get("eps_estimate_average"))
            except (TypeError, ValueError):
                baseline_eps = None
        if baseline_eps is None:
            # Vendor-computed 7d-ago anchor inside the same snapshot (PIT-safe).
            try:
                baseline_eps = float(row.get("eps_estimate_average_7_days_ago"))
                gap_days = 7.0
            except (TypeError, ValueError):
                rejections.append(
                    Rejection(ticker, FAMILY_REVISION, DQ_NOT_COVERED, "no aligned baseline estimate")
                )
                continue
        if gap_days > config.snapshot_gap_max_days:
            rejections.append(
                Rejection(ticker, FAMILY_REVISION, "snapshot_gap_exceeded", f"gap={gap_days}")
            )
            continue
        price = _latest_price(inputs, ticker)
        features = revision_features(
            current_row=row,
            baseline_eps=baseline_eps,
            price=price or 0.0,
            snapshot_gap_days=gap_days,
            scale_floor=config.scale_floor,
            # Mover counts from the nearest quarter row — the FY row's 7d
            # down-count is dead vendor-side (see revision_features).
            mover_row=pick_fiscal_row(
                estimates, as_of=inputs.selector_date, horizon="fiscal quarter"
            ),
        )
        if features is None:
            rejections.append(Rejection(ticker, FAMILY_REVISION, DQ_INVALID_PAYLOAD, "feature computation failed"))
            continue
        features["fiscal_date_ending"] = fiscal_date
        history = inputs.revision_history.get(ticker) or []
        ts_z = robust_z(
            features["delta_scaled"], history, min_history=config.revision_history_min, mad_floor=1e-4
        )
        ts_pct = empirical_percentile(
            features["delta_scaled"], history, min_history=config.revision_history_min
        )
        candidates.append(
            {
                "ticker": ticker,
                "features": features,
                "ts_z": ts_z,
                "ts_pct": ts_pct,
                "history_quality": "ok" if ts_z is not None else "insufficient",
            }
        )
    return candidates, rejections


def _revision_events(
    candidates: list[dict[str, Any]], inputs: SelectorInputs, config: AvSelectorConfig
) -> tuple[list[AvEvent], list[Rejection]]:
    events: list[AvEvent] = []
    rejections: list[Rejection] = []
    xs_basis = [
        abs(c["ts_z"]) if c["ts_z"] is not None else abs(c["features"]["delta_scaled"])
        for c in candidates
    ]
    breadths = [
        abs(c["features"]["revision_breadth"])
        for c in candidates
        if c["features"]["revision_breadth"] is not None
    ]
    participations = [c["features"]["revision_participation"] for c in candidates]
    for i, cand in enumerate(candidates):
        features = cand["features"]
        movers = (features["revision_up_7d"] or 0.0) + (features["revision_down_7d"] or 0.0)
        if movers == 0 and abs(features["delta_scaled"]) >= config.revision_artifact_jump_min:
            rejections.append(
                Rejection(
                    cand["ticker"],
                    FAMILY_REVISION,
                    "consensus_jump_without_movers",
                    f"delta_scaled={features['delta_scaled']:.3g} with 0 recorded revisions in 7d",
                )
            )
            continue
        xs_pct = cross_section_percentile(xs_basis[i], xs_basis)
        material = abs(features["delta_price_scaled"]) >= config.revision_materiality
        triggered = material and (
            (cand["ts_z"] is not None and abs(cand["ts_z"]) >= config.revision_z_min)
            or (cand["ts_pct"] is not None and cand["ts_pct"] >= config.revision_pct_min)
            or (xs_pct is not None and xs_pct >= config.revision_pct_min)
        )
        if not triggered:
            rejections.append(
                Rejection(
                    cand["ticker"],
                    FAMILY_REVISION,
                    "below_trigger" if material else "below_materiality",
                    f"xs_pct={xs_pct}",
                )
            )
            continue
        direction = "up" if features["delta_abs"] >= 0 else "down"
        intensity = mean_of_available(
            [
                cand["ts_pct"],
                xs_pct,
                (
                    cross_section_percentile(abs(features["revision_breadth"]), breadths)
                    if features["revision_breadth"] is not None
                    else None
                ),
                cross_section_percentile(features["revision_participation"], participations),
            ]
        )
        events.append(
            AvEvent(
                ticker=cand["ticker"],
                primary_family=FAMILY_REVISION,
                trigger_families=[FAMILY_REVISION],
                event_occurred_at=inputs.selector_date,
                # The snapshot the revision was measured against, not the run's
                # own clock. Date-only: the vendor timestamps no revision, so
                # the proof this predates the decision is the snapshot's date.
                information_available_at=(
                    inputs.estimates_snapshot_date or inputs.selector_cutoff_at
                ),
                lane_eligible_at=inputs.selector_date,
                event_cluster_anchor=f"{features['fiscal_date_ending']}|{direction}",
                raw_features=features,
                time_series_scores={"z": cand["ts_z"], "pct": cand["ts_pct"]},
                cross_section_scores={"pct": xs_pct},
                family_intensity_percentile=intensity or 0.0,
                data_quality={"history_quality": cand["history_quality"]},
            )
        )
    return events, rejections


# --- T2 detection ---------------------------------------------------------------


def suspect_yearago_eps(
    rows: list[dict[str, Any]],
    report: dict[str, Any],
    actual: float | None,
    consensus: float | None,
) -> str | None:
    """A reportedEPS that is really last year's number, or None.

    2026-08-05, CLX: the vendor filled the fresh Q2 row's reportedEPS with the
    year-ago June quarter's 2.87 (the real print was 1.66 vs 1.64), and a
    consumer-staples name showing a +75% surprise sailed through nine committee
    seats unquestioned. Both halves are required — equal to the year-ago
    quarter AND a large surprise — because a genuine quarter can coincidentally
    match last year's EPS, and when it does the surprise is small.
    """
    if actual is None or consensus is None or not consensus:
        return None
    surprise = abs(actual - consensus) / abs(consensus)
    if surprise <= 0.25:
        return None
    fiscal = str(report.get("fiscalDateEnding") or "")
    if len(fiscal) != 10:
        return None
    year_ago_fiscal = f"{int(fiscal[:4]) - 1}{fiscal[4:]}"
    for row in rows:
        if str(row.get("fiscalDateEnding") or "") != year_ago_fiscal:
            continue
        try:
            year_ago = float(row.get("reportedEPS"))
        except (TypeError, ValueError):
            return None
        if abs(actual - year_ago) < 1e-9:
            return (
                f"reportedEPS {actual} equals the year-ago quarter "
                f"({year_ago_fiscal}) with a {surprise:.0%} surprise — "
                "vendor row suspected of carrying last year's number"
            )
        return None
    return None


def _detect_earnings_candidates(
    inputs: SelectorInputs, config: AvSelectorConfig, gated: set[str]
) -> tuple[list[dict[str, Any]], list[Rejection]]:
    candidates: list[dict[str, Any]] = []
    rejections: list[Rejection] = []
    # The bar-derived calendar only holds COMPLETED sessions; the run date is
    # the in-progress session. Without it, yesterday's AMC reporters would be
    # deferred a full extra day (next_trading_day would find nothing).
    session_calendar = sorted({*inputs.calendar, inputs.selector_date})
    for ticker in sorted(gated):
        payload = inputs.earnings.get(ticker)
        if not payload:
            continue  # no earnings coverage is normal for most tickers on most days
        rows = payload.get("quarterlyEarnings") or []
        recent = [
            r
            for r in rows
            if str(r.get("reportedDate") or "") and str(r.get("reportedDate")) <= inputs.selector_date
        ]
        recent.sort(key=lambda r: str(r.get("reportedDate")), reverse=True)
        if not recent:
            continue
        report = recent[0]
        reported_date = str(report.get("reportedDate"))
        day0 = earnings_lane_eligible(
            reported_date=reported_date,
            report_time=str(report.get("reportTime") or ""),
            selector_date=inputs.selector_date,
            calendar=session_calendar,
        )
        if day0 is None or day0 > inputs.selector_date:
            # AMC today / unknown timing: eligible next session, never today (§5.2).
            continue
        age = event_age_trading_days(day0, inputs.selector_date, session_calendar)
        if age is None or age > config.earnings_max_age_td:
            continue
        dates, _raw, adj_close, dollar_vol = daily_closes_and_volumes(inputs.daily.get(ticker) or {})
        price = _latest_price(inputs, ticker)
        try:
            actual = float(report.get("reportedEPS"))
        except (TypeError, ValueError):
            actual = None
        try:
            consensus = float(report.get("estimatedEPS"))
        except (TypeError, ValueError):
            consensus = None
        suspect = suspect_yearago_eps(rows, report, actual, consensus)
        if suspect:
            rejections.append(Rejection(ticker, FAMILY_EARNINGS, "suspect_vendor_eps", suspect))
            continue
        sue = standardized_unexpected_earnings(actual_eps=actual, consensus_eps=consensus, price=price)
        candidates.append(
            {
                "ticker": ticker,
                "features": {
                    "reported_date": reported_date,
                    "report_time": report.get("reportTime"),
                    "day0": day0,
                    "event_age_trading_days": age,
                    "sue": sue,
                    # Raw levels ride along so the packet can show the
                    # committee what consensus was and what landed — surprise
                    # percentages alone hide the sign and scale of the base.
                    "actual_eps": actual,
                    "consensus_eps": consensus,
                    "eps_surprise_pct": _safe_float(report.get("surprisePercentage")),
                    "absolute_eps_surprise": _safe_float(report.get("surprise")),
                    "day0_return": day0_return(adj_close, dates, day0),
                    "day0_dollar_volume_z": dollar_volume_z(dollar_vol, dates, day0),
                    "filing_completeness_score": filing_completeness_score(report),
                    "fiscal_date_ending": report.get("fiscalDateEnding"),
                },
            }
        )
    return candidates, rejections


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _earnings_events(
    candidates: list[dict[str, Any]], inputs: SelectorInputs, config: AvSelectorConfig
) -> tuple[list[AvEvent], list[Rejection]]:
    events: list[AvEvent] = []
    rejections: list[Rejection] = []
    sues = [abs(c["features"]["sue"]) for c in candidates if c["features"]["sue"] is not None]
    rets = [
        abs(c["features"]["day0_return"])
        for c in candidates
        if c["features"]["day0_return"] is not None
    ]
    vzs = [
        c["features"]["day0_dollar_volume_z"]
        for c in candidates
        if c["features"]["day0_dollar_volume_z"] is not None
    ]
    for cand in candidates:
        f = cand["features"]
        sue_pct = (
            cross_section_percentile(abs(f["sue"]), sues) if f["sue"] is not None else None
        )
        ret_pct = (
            cross_section_percentile(abs(f["day0_return"]), rets)
            if f["day0_return"] is not None
            else None
        )
        vz_pct = (
            cross_section_percentile(f["day0_dollar_volume_z"], vzs)
            if f["day0_dollar_volume_z"] is not None
            else None
        )
        completeness = f["filing_completeness_score"]
        triggered = (
            (sue_pct is not None and sue_pct >= config.sue_xs_pct_min)
            or (ret_pct is not None and ret_pct >= config.day0_return_xs_pct_min)
            or (
                f["day0_dollar_volume_z"] is not None
                and f["day0_dollar_volume_z"] >= config.day0_volume_z_min
            )
            or completeness >= 0.99
        )
        if not triggered:
            rejections.append(
                Rejection(cand["ticker"], FAMILY_EARNINGS, "below_trigger", f"sue_pct={sue_pct}")
            )
            continue
        # §5.5: completeness weighted above mechanical surprise (double weight).
        intensity = mean_of_available([sue_pct, ret_pct, vz_pct, completeness, completeness])
        events.append(
            AvEvent(
                ticker=cand["ticker"],
                primary_family=FAMILY_EARNINGS,
                trigger_families=[FAMILY_EARNINGS],
                event_occurred_at=f["reported_date"],
                information_available_at=f["reported_date"],
                lane_eligible_at=f["day0"],
                event_cluster_anchor=f["reported_date"],
                raw_features=f,
                cross_section_scores={"sue_pct": sue_pct, "ret_pct": ret_pct, "vz_pct": vz_pct},
                family_intensity_percentile=intensity or 0.0,
            )
        )
    return events, rejections


# --- T3 detection ---------------------------------------------------------------


def _iso_from_compact(compact: str) -> str:
    """AV's `YYYYMMDDTHHMMSS` (UTC) as an ISO-8601 instant. "" when unparseable."""
    raw = str(compact or "")
    if len(raw) < 15 or raw[8] != "T":
        return ""
    return (
        f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}T"
        f"{raw[9:11]}:{raw[11:13]}:{raw[13:15]}+00:00"
    )


def _et_date(iso_instant: str) -> str:
    """The ET trading date an instant falls on. "" when unparseable.

    AV stamps articles in UTC and this lane counts in exchange days, so an
    article at 01:00Z is the previous evening's news, not the next day's.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    try:
        moment = datetime.fromisoformat(str(iso_instant or "").replace("Z", "+00:00"))
    except ValueError:
        return ""
    return moment.astimezone(ZoneInfo("America/New_York")).date().isoformat()


def _detect_news_candidates(
    inputs: SelectorInputs, config: AvSelectorConfig, gated: set[str]
) -> tuple[list[dict[str, Any]], list[Rejection]]:
    candidates: list[dict[str, Any]] = []
    rejections: list[Rejection] = []
    cutoff_compact = inputs.selector_cutoff_at.replace("-", "").replace(":", "")[:15]
    for ticker in sorted(gated):
        articles = inputs.news_today.get(ticker) or []
        # §2.1: information published after the cutoff never enters today's run.
        articles = [
            a for a in articles if str(a.get("time_published") or "") <= cutoff_compact
        ]
        if not articles:
            continue
        clusters = dedup_articles(articles)
        aggregates = aggregate_news(clusters)
        if aggregates["unique_article_clusters"] < config.news_min_clusters:
            rejections.append(
                Rejection(
                    ticker,
                    FAMILY_NEWS,
                    "insufficient_independent_clusters",
                    f"clusters={aggregates['unique_article_clusters']}",
                )
            )
            continue
        if aggregates["weighted_article_count"] < config.news_weighted_floor:
            rejections.append(
                Rejection(ticker, FAMILY_NEWS, "below_weighted_floor", f"mass={aggregates['weighted_article_count']:.2f}")
            )
            continue
        vol_history = inputs.news_volume_history.get(ticker) or []
        vol_z = robust_z(
            aggregates["weighted_article_count"],
            vol_history,
            min_history=config.news_history_min,
            mad_floor=1.0,
        )
        vol_pct = empirical_percentile(
            aggregates["weighted_article_count"], vol_history, min_history=config.news_history_min
        )
        sent_history = inputs.sentiment_history.get(ticker) or []
        sent_z = None
        if aggregates["weighted_sentiment"] is not None:
            sent_z = robust_z(
                aggregates["weighted_sentiment"],
                sent_history,
                min_history=config.news_history_min,
                mad_floor=0.05,
            )
        # Tetlock staleness:今日簇代表 vs trailing 历史标题的最大 token 相似度。
        # 高=回锅肉(反应易反转),低=新信息。无历史时 None,委员会读 n/a。
        rep_titles = [str(c["representative"].get("title") or "") for c in clusters]
        prior_titles = (inputs.news_title_history.get(ticker) or [])[-10:]
        staleness = (
            max(title_token_similarity(r, p) for r in rep_titles for p in prior_titles)
            if prior_titles and rep_titles
            else None
        )
        candidates.append(
            {
                "ticker": ticker,
                "aggregates": aggregates,
                "vol_z": vol_z,
                "vol_pct": vol_pct,
                "sent_z": sent_z,
                "staleness": staleness,
                "history_quality": "ok" if vol_z is not None else "insufficient",
                # The newest article that survived the cutoff filter above. AV
                # timestamps every article, so this is the one family whose
                # availability is a measured instant rather than a bound — the
                # packet's PIT proof is only as real as what it is given.
                "latest_publication": _iso_from_compact(
                    max(str(a.get("time_published") or "") for a in articles)
                ),
            }
        )
    return candidates, rejections


def _news_events(
    candidates: list[dict[str, Any]], inputs: SelectorInputs, config: AvSelectorConfig
) -> tuple[list[AvEvent], list[Rejection]]:
    events: list[AvEvent] = []
    rejections: list[Rejection] = []
    xs_mass = [c["aggregates"]["weighted_article_count"] for c in candidates]
    xs_sources = [c["aggregates"]["unique_sources"] for c in candidates]
    for cand in candidates:
        agg = cand["aggregates"]
        xs_pct = cross_section_percentile(agg["weighted_article_count"], xs_mass)
        volume_trigger = (
            (cand["vol_z"] is not None and cand["vol_z"] >= config.news_volume_z_min)
            or (cand["vol_pct"] is not None and cand["vol_pct"] >= config.news_pct_min)
            or (cand["vol_z"] is None and xs_pct is not None and xs_pct >= config.news_pct_min)
        )
        sentiment_trigger = (
            cand["sent_z"] is not None
            and abs(cand["sent_z"]) >= config.sentiment_shock_z_min
            and agg["relevance_mass"] >= config.min_relevance_mass
        )
        if not volume_trigger and not sentiment_trigger:
            rejections.append(
                Rejection(cand["ticker"], FAMILY_NEWS, "below_trigger", f"vol_z={cand['vol_z']}")
            )
            continue
        intensity = mean_of_available(
            [
                cand["vol_pct"],
                xs_pct,
                cross_section_percentile(agg["unique_sources"], xs_sources),
            ]
        )
        top_share = agg["top_source_share"] or 0.0
        penalty = max(0.0, top_share - 0.5)  # §6.8 source-concentration penalty
        intensity = (intensity or 0.0) * (1.0 - penalty)
        # Anchored on the news, not on the run. The archives are labelled by
        # refresh evening and the selector reads the newest at or before today,
        # so an 11:06 run sees articles no fresher than the previous evening —
        # and dating those `selector_date` broke three things at once (BUG-012).
        # `event_age_trading_days` counted from the run and was 0 for every news
        # event, so the 3-day staleness gate could never expire one; the cluster
        # anchor minted a fresh id every morning, so `cooldown_state` could never
        # contain it and the news family's cooldown had never once fired (24
        # suppressions on 2026-07-31: 17 earnings, 7 revision, 0 news); and the
        # event claimed a day its own evidence did not reach.
        news_date = _et_date(cand.get("latest_publication") or "") or inputs.selector_date
        events.append(
            AvEvent(
                ticker=cand["ticker"],
                primary_family=FAMILY_NEWS,
                trigger_families=[FAMILY_NEWS],
                event_occurred_at=news_date,
                # The newest article, not the selector's own clock. Writing the
                # cutoff here made every downstream as-of check a comparison of
                # the selector against itself, which no data can fail.
                information_available_at=(
                    cand.get("latest_publication") or inputs.selector_cutoff_at
                ),
                lane_eligible_at=inputs.selector_date,
                event_cluster_anchor=news_date,
                raw_features={**agg, "staleness": cand.get("staleness")},
                time_series_scores={"volume_z": cand["vol_z"], "volume_pct": cand["vol_pct"], "sentiment_z": cand["sent_z"]},
                cross_section_scores={"mass_pct": xs_pct},
                family_intensity_percentile=intensity,
                data_quality={"history_quality": cand["history_quality"]},
            )
        )
    return events, rejections


# --- merge, cooldown, allocation (§7, §9) ----------------------------------------


def _merge_multi_family(events: list[AvEvent]) -> list[AvEvent]:
    by_ticker: dict[str, AvEvent] = {}
    for event in sorted(
        events, key=lambda e: (-e.family_intensity_percentile, e.primary_family, e.ticker)
    ):
        existing = by_ticker.get(event.ticker)
        if existing is None:
            by_ticker[event.ticker] = event
        elif event.primary_family not in existing.trigger_families:
            existing.trigger_families.append(event.primary_family)
            existing.lineage.setdefault("secondary_events", []).append(event.to_dict())
    return list(by_ticker.values())


def _family_percentiles(events: list[AvEvent]) -> None:
    """Convert each family's raw intensity into an in-family percentile (§9.3)."""
    by_family: dict[str, list[AvEvent]] = {}
    for event in events:
        by_family.setdefault(event.primary_family, []).append(event)
    for family_events in by_family.values():
        raw = [e.family_intensity_percentile for e in family_events]
        ranked = sorted(family_events, key=lambda e: -e.family_intensity_percentile)
        for rank, event in enumerate(ranked, start=1):
            event.rank_within_family = rank
            event.family_intensity_percentile = (
                cross_section_percentile(event.family_intensity_percentile, raw) or 0.0
            )


def _cooldown_split(
    events: list[AvEvent], inputs: SelectorInputs, config: AvSelectorConfig
) -> tuple[list[AvEvent], list[AvEvent]]:
    active: list[AvEvent] = []
    suppressed: list[AvEvent] = []
    for event in events:
        last = inputs.cooldown_state.get(event.event_cluster_id)
        # Only STRICTLY EARLIER selections cool down: a same-date entry is this
        # run's own output (rerun idempotence), and a later-date entry belongs
        # to the future relative to a historical replay (PIT).
        if last and last < inputs.selector_date:
            elapsed = event_age_trading_days(last, inputs.selector_date, inputs.calendar)
            if elapsed is not None and elapsed < config.cooldown_trading_days:
                event.selection_reason = f"cooldown_active_since_{last}"
                suppressed.append(event)
                continue
        active.append(event)
    return active, suppressed


def _exploration_pick(
    pool: list[AvEvent], *, selector_date: str, config: AvSelectorConfig
) -> tuple[AvEvent | None, float]:
    lo, hi = config.exploration_stratum
    stratum = sorted(
        (e for e in pool if lo <= e.family_intensity_percentile <= hi),
        key=lambda e: (e.ticker, e.primary_family),
    )
    if not stratum:
        return None, 0.0
    seed = int(hashlib.sha256(f"{AV_SELECTOR_POLICY}|{selector_date}".encode()).hexdigest(), 16)
    pick = stratum[seed % len(stratum)]
    return pick, 1.0 / len(stratum)


def allocate_seats(
    events: list[AvEvent],
    *,
    open_positions: list[str],
    selector_date: str,
    config: AvSelectorConfig,
) -> dict[str, Any]:
    """§9: split portfolio-review vs discovery budgets, family floors, global
    intensity competition, one deterministic exploration seat."""
    holdings = sorted({t.upper() for t in open_positions if str(t).strip()})
    event_tickers = {e.ticker for e in events}
    holding_review = [t for t in holdings if t not in event_tickers]
    holding_overflow = holding_review[config.max_holding_only_slots :]
    holding_review = holding_review[: config.max_holding_only_slots]
    discovery_budget = max(
        config.max_total_evaluations - len(holding_review), config.min_new_event_slots
    )

    selected: list[AvEvent] = []
    chosen: set[str] = set()

    by_family: dict[str, list[AvEvent]] = {}
    for event in events:
        by_family.setdefault(event.primary_family, []).append(event)
    for family in sorted(by_family):
        ranked = sorted(by_family[family], key=lambda e: (-e.family_intensity_percentile, e.ticker))
        for event in ranked[: config.min_family_slots]:
            if event.ticker in chosen or len(selected) >= discovery_budget:
                continue
            event.selected = True
            event.selection_probability = 1.0
            event.selection_reason = "family_floor"
            selected.append(event)
            chosen.add(event.ticker)

    merit_seats = discovery_budget - len(selected) - config.exploration_slots
    remaining = sorted(
        (e for e in events if e.ticker not in chosen),
        key=lambda e: (-e.family_intensity_percentile, e.primary_family, e.ticker),
    )
    for event in remaining:
        if merit_seats <= 0:
            break
        event.selected = True
        event.selection_probability = 1.0
        event.selection_reason = "global_intensity"
        selected.append(event)
        chosen.add(event.ticker)
        merit_seats -= 1

    exploration_pool = [e for e in events if e.ticker not in chosen]
    for _ in range(config.exploration_slots):
        if len(selected) >= discovery_budget:
            break
        pick, probability = _exploration_pick(
            exploration_pool, selector_date=selector_date, config=config
        )
        if pick is None:
            # stratum empty → seat falls back to the next best by intensity
            fallback = next((e for e in exploration_pool), None)
            if fallback is None:
                break
            fallback.selected = True
            fallback.selection_probability = 1.0
            fallback.selection_reason = "exploration_fallback_intensity"
            selected.append(fallback)
            chosen.add(fallback.ticker)
            exploration_pool = [e for e in exploration_pool if e.ticker not in chosen]
            continue
        pick.selected = True
        pick.selection_probability = probability
        pick.selection_reason = "exploration_stratified_sample"
        selected.append(pick)
        chosen.add(pick.ticker)
        exploration_pool = [e for e in exploration_pool if e.ticker not in chosen]

    capacity_rejected = [e for e in events if not e.selected]
    for event in capacity_rejected:
        event.selection_probability = 0.0
        if not event.selection_reason:
            event.selection_reason = "not_selected_due_to_capacity"
    return {
        "portfolio_review": holding_review,
        "portfolio_review_overflow": holding_overflow,
        "selected_events": selected,
        "not_selected_due_to_capacity": capacity_rejected,
        "discovery_budget": discovery_budget,
    }


# --- top-level run ---------------------------------------------------------------


def run_selector(inputs: SelectorInputs, config: AvSelectorConfig | None = None) -> dict[str, Any]:
    from v3.agents.investment.v3_tradingagents.av_selector_artifact import build_artifact

    cfg = config or AvSelectorConfig()
    universe = _universe_tickers(inputs)
    gate_rejections: list[Rejection] = []
    gated: set[str] = set()
    for ticker in universe:
        rejection = _market_gate(ticker, inputs, cfg)
        if rejection is None:
            gated.add(ticker)
        else:
            gate_rejections.append(rejection)

    t1_cands, t1_rej = _detect_revision_candidates(inputs, cfg, gated)
    t1_events, t1_trig_rej = _revision_events(t1_cands, inputs, cfg)
    t2_cands, t2_rej = _detect_earnings_candidates(inputs, cfg, gated)
    t2_events, t2_trig_rej = _earnings_events(t2_cands, inputs, cfg)
    t3_cands, t3_rej = _detect_news_candidates(inputs, cfg, gated)
    t3_events, t3_trig_rej = _news_events(t3_cands, inputs, cfg)

    merged = _merge_multi_family([*t1_events, *t2_events, *t3_events])
    _family_percentiles(merged)
    active, cooldown_suppressed = _cooldown_split(merged, inputs, cfg)
    allocation = allocate_seats(
        active,
        open_positions=inputs.open_positions,
        selector_date=inputs.selector_date,
        config=cfg,
    )
    data_unavailable = [
        r
        for r in [*t1_rej, *t2_rej, *t3_rej]
        if r.reason
        in {DQ_NOT_COVERED, DQ_INVALID_PAYLOAD, DQ_STALE_CACHE, DQ_INSUFFICIENT_HISTORY}
    ]
    hard_rejected = [
        *gate_rejections,
        *[r for r in [*t1_rej, *t2_rej, *t3_rej] if r not in data_unavailable],
        *t1_trig_rej,
        *t2_trig_rej,
        *t3_trig_rej,
    ]
    return build_artifact(
        inputs=inputs,
        config=cfg,
        eligible_events=active,
        cooldown_suppressed=cooldown_suppressed,
        hard_gate_rejected=hard_rejected,
        data_unavailable=data_unavailable,
        allocation=allocation,
    )


def update_cooldown_state(
    cooldown_state: dict[str, str], artifact: dict[str, Any]
) -> dict[str, str]:
    updated = dict(cooldown_state)
    for event in artifact.get("selected_events") or []:
        updated[event["event_cluster_id"]] = artifact["selector_date"]
    return updated


# --- evaluation-queue bridge for the lane orchestrator ---------------------------


def held_review_due(ticker: str, today_et: str, selected_today) -> bool:
    """PEAD 持仓复审节奏 (2026-08-22 spec §5): 周五一次 + 事件触发。

    A held name gets a committee re-review only when today is Friday, or when
    the name itself surfaced a fresh selector event today (in which case it
    arrives through its event seat anyway — this keeps the rule readable in
    one place). Every other day the position runs on its stamped holding
    window, the disaster stop and the kill conditions; a drift hold re-judged
    hourly is the old 2-10d desk wearing a new label.

    An unreadable date fails toward reviewing — the pre-redesign behaviour —
    rather than silently skipping oversight.
    """
    from datetime import date

    if str(ticker).upper() in {str(t).upper() for t in (selected_today or ())}:
        return True
    try:
        return date.fromisoformat(str(today_et)[:10]).weekday() == 4
    except ValueError:
        return True


def evaluation_queue_from_artifact(
    artifact: dict[str, Any], *, open_positions: list[str]
) -> dict[str, Any]:
    """Same output shape as lane.build_evaluation_queue, so the orchestrator can
    swap selectors behind MYPEICE_V3_SELECTOR without reshaping downstream.

    Portfolio-review seats are cadence-gated by `held_review_due` (spec §5):
    the artifact still lists every held name under `portfolio_review` — the
    allocation record stays honest — but only a due name spends a committee
    evaluation. Event-triggered reviews need no special case here: a held name
    with a fresh event is in `selected_events`, not `portfolio_review`.
    """
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    selected_event_tickers = {
        str(e.get("ticker") or "").upper()
        for e in artifact.get("selected_events") or []
    }
    review_day = str(artifact.get("selector_date") or "")
    for ticker in artifact.get("portfolio_review") or []:
        if not held_review_due(ticker, review_day, selected_event_tickers):
            continue
        if ticker not in seen:
            selected.append({"ticker": ticker, "source": "av_portfolio_review"})
            seen.add(ticker)
    for event in artifact.get("selected_events") or []:
        ticker = event["ticker"]
        if ticker not in seen:
            selected.append(
                {
                    "ticker": ticker,
                    "source": f"av_{event['primary_family']}",
                    "event_id": event["event_id"],
                    "event_cluster_id": event["event_cluster_id"],
                    "trigger_families": event["trigger_families"],
                    "family_intensity_percentile": event["family_intensity_percentile"],
                    "selection_reason": event["selection_reason"],
                }
            )
            seen.add(ticker)
    skipped = [
        {"ticker": e["ticker"], "source": f"av_{e['primary_family']}", "reason": e["selection_reason"]}
        for e in artifact.get("not_selected_due_to_capacity") or []
    ]
    counts: dict[str, int] = {}
    for row in selected:
        counts[row["source"]] = counts.get(row["source"], 0) + 1
    return {
        "evaluation_set": [row["ticker"] for row in selected],
        "selected": selected,
        "skipped": skipped,
        "max_evaluations": artifact.get("discovery_budget"),
        "source_counts": counts,
        "selector_policy": AV_SELECTOR_POLICY,
        "selector_run_id": artifact.get("run_id"),
    }


# --- real-cache input loading and selector state (I/O boundary) -------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def _group_hash(paths: list[Path]) -> str:
    rows = []
    for p in sorted(paths):
        try:
            rows.append(f"{p.name}:{p.stat().st_size}")
        except OSError:
            rows.append(f"{p.name}:missing")
    return hashlib.sha256("|".join(rows).encode()).hexdigest()[:16]


def load_history_file(path: Path, *, before: str | None = None) -> dict[str, list[float]]:
    """History files store [[date, value], ...] per ticker (idempotent by date).

    `before` excludes rows on/after that date — PIT discipline AND deterministic
    replay: a rerun after persist_selector_state must see the same pre-run history.
    """
    payload = _read_json(path) or {}
    return {
        ticker: [float(v) for d, v in rows if before is None or d < before]
        for ticker, rows in payload.items()
        if isinstance(rows, list)
    }


def load_title_history(path: Path, *, before: str | None = None) -> dict[str, list[str]]:
    """标题历史({ticker: [[date, [titles]], ...]})→ trailing 平铺标题表。

    PIT 与数值 history 同款:`before` 排除当日及以后;顺序保持时间升序,
    调用方取尾部 N 条即 trailing 窗。"""
    payload = _read_json(path) or {}
    out: dict[str, list[str]] = {}
    for ticker, rows in payload.items():
        if not isinstance(rows, list):
            continue
        titles = [
            str(t)
            for row in rows
            if isinstance(row, list) and len(row) == 2 and (before is None or row[0] < before)
            for t in (row[1] or [])
        ]
        if titles:
            out[ticker] = titles
    return out


def append_history_file(path: Path, date: str, values: dict[str, float], *, keep: int = 250) -> None:
    payload = _read_json(path) or {}
    for ticker, value in values.items():
        rows = [r for r in (payload.get(ticker) or []) if r and r[0] != date]
        rows.append([date, value])
        payload[ticker] = rows[-keep:]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    import os as _os

    _os.replace(tmp, path)


def _latest_dated_file(cache_dir: Path, prefix: str, selector_date: str) -> Path | None:
    candidates = sorted(
        p
        for p in cache_dir.glob(f"{prefix}*.json")
        if p.name[len(prefix) : len(prefix) + 10] <= selector_date
    )
    return candidates[-1] if candidates else None


def _estimate_snapshot_dates(cache_dir: Path, selector_date: str) -> list[str]:
    dates = set()
    for p in cache_dir.glob("estimates_????-??-??_*.json"):
        snap = p.name.split("_")[1]
        if snap <= selector_date:
            dates.add(snap)
    return sorted(dates)


def load_selector_inputs(
    *,
    cache_dir: Path,
    state_dir: Path,
    selector_date: str,
    selector_cutoff_at: str,
    open_positions: list[str],
    baseline_snapshots_back: int = 5,
    baseline_max_gap_days: int = 8,
) -> SelectorInputs:
    """Assemble SelectorInputs from the AV cache layout (spec appendix A).

    Fail-closed: raises FileNotFoundError when the universe artifact is absent;
    every softer gap (missing per-ticker payloads) surfaces later as typed
    data_unavailable rows rather than crashing the run.
    """
    cache_dir = Path(cache_dir)
    state_dir = Path(state_dir)
    universe_path = _latest_dated_file(cache_dir, "universe_", selector_date)
    if universe_path is None:
        raise FileNotFoundError(f"no universe_<date>.json at or before {selector_date} in {cache_dir}")
    universe_payload = _read_json(universe_path) or {}
    universe = universe_payload.get("members") or []
    tickers = [str(r.get("ticker") or "").upper() for r in universe if r.get("ticker")]
    holdings = [str(t).upper() for t in open_positions]
    wanted = sorted({*tickers, *holdings})

    slim_path = _latest_dated_file(cache_dir, "daily_slim_", selector_date)
    daily: dict[str, dict[str, Any]] = {}
    if slim_path is not None:
        daily = _read_json(slim_path) or {}
    else:
        for ticker in wanted:
            payload = _read_json(cache_dir / f"daily_{ticker}.json")
            if payload:
                daily[ticker] = payload

    calendar: set[str] = set()
    for payload in daily.values():
        series_key = next((k for k in payload if "Time Series" in k), None)
        calendar.update((payload.get(series_key) or {}).keys())

    snapshot_dates = _estimate_snapshot_dates(cache_dir, selector_date)
    estimates_current: dict[str, dict[str, Any]] = {}
    estimates_baseline: dict[str, dict[str, Any]] = {}
    baseline_gap = 7.0
    if snapshot_dates:
        current_date = snapshot_dates[-1]
        baseline_pool = [
            d
            for d in snapshot_dates[:-1]
            if (_days_between(d, current_date)) <= baseline_max_gap_days
        ]
        baseline_date = None
        if baseline_pool:
            back = min(baseline_snapshots_back, len(baseline_pool))
            baseline_date = baseline_pool[-back]
            baseline_gap = float(_days_between(baseline_date, current_date))
        for ticker in wanted:
            cur = _read_json(cache_dir / f"estimates_{current_date}_{ticker}.json")
            if cur:
                estimates_current[ticker] = cur
            if baseline_date:
                base = _read_json(cache_dir / f"estimates_{baseline_date}_{ticker}.json")
                if base:
                    estimates_baseline[ticker] = base

    earnings: dict[str, dict[str, Any]] = {}
    news_today: dict[str, list[dict[str, Any]]] = {}
    # News archives are labeled by refresh evening; a morning run on day D must
    # read the freshest archive at or before D (typically D-1 evening). The
    # per-article cutoff filter still applies downstream.
    news_dates = sorted(
        {p.name.split("_")[1] for p in cache_dir.glob("news_????-??-??_*.json")
         if p.name.split("_")[1] <= selector_date}
    )
    news_date = news_dates[-1] if news_dates else None
    for ticker in wanted:
        e = _read_json(cache_dir / f"earnings_{ticker}.json")
        if e:
            earnings[ticker] = e
        if news_date:
            n = _read_json(cache_dir / f"news_{news_date}_{ticker}.json")
            if n:
                news_today[ticker] = _normalize_av_news(n)

    hashes = {
        "universe": _group_hash([universe_path]),
        "daily": _group_hash([slim_path] if slim_path else []),
        "estimates": _group_hash(list(cache_dir.glob(f"estimates_{snapshot_dates[-1]}_*.json")) if snapshot_dates else []),
        "news": _group_hash(list(cache_dir.glob(f"news_{news_date}_*.json")) if news_date else []),
    }
    return SelectorInputs(
        selector_date=selector_date,
        selector_cutoff_at=selector_cutoff_at,
        calendar=sorted(calendar),
        universe=universe,
        open_positions=holdings,
        daily=daily,
        estimates_current=estimates_current,
        estimates_baseline=estimates_baseline,
        estimates_baseline_gap_days=baseline_gap,
        estimates_snapshot_date=snapshot_dates[-1] if snapshot_dates else "",
        revision_history=load_history_file(
            state_dir / "history_revision.json", before=selector_date
        ),
        earnings=earnings,
        news_today=news_today,
        news_volume_history=load_history_file(
            state_dir / "history_news_volume.json", before=selector_date
        ),
        sentiment_history=load_history_file(
            state_dir / "history_sentiment.json", before=selector_date
        ),
        news_title_history=load_title_history(
            state_dir / "history_news_titles.json", before=selector_date
        ),
        cooldown_state=_read_json(state_dir / "cooldown.json") or {},
        input_snapshot_hashes=hashes,
    )


def _days_between(earlier: str, later: str) -> int:
    from datetime import date

    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def _normalize_av_news(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten a raw NEWS_SENTIMENT response into per-article rows with the
    ticker-specific relevance/sentiment extracted from ticker_sentiment."""
    ticker = str(payload.get("_mypeice_ticker") or "").upper()
    articles: list[dict[str, Any]] = []
    for feed_item in payload.get("feed") or []:
        relevance = None
        sentiment = None
        for row in feed_item.get("ticker_sentiment") or []:
            if str(row.get("ticker") or "").upper() == ticker:
                try:
                    relevance = float(row.get("relevance_score"))
                    sentiment = float(row.get("ticker_sentiment_score"))
                except (TypeError, ValueError):
                    relevance, sentiment = None, None
                break
        articles.append(
            {
                "url": feed_item.get("url"),
                "title": feed_item.get("title"),
                "source": feed_item.get("source"),
                "time_published": feed_item.get("time_published"),
                "ticker_relevance": relevance if relevance is not None else 0.0,
                "sentiment_score": sentiment,
                "topics": feed_item.get("topics"),
            }
        )
    return articles


def persist_selector_state(
    state_dir: Path, artifact: dict[str, Any], inputs: SelectorInputs
) -> None:
    """Post-run state updates: cooldown ledger + per-ticker history series
    (idempotent per selector_date; reruns overwrite the same date row)."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    cooldown = update_cooldown_state(inputs.cooldown_state, artifact)
    tmp = state_dir / "cooldown.tmp"
    tmp.write_text(json.dumps(cooldown, sort_keys=True), encoding="utf-8")
    import os as _os

    _os.replace(tmp, state_dir / "cooldown.json")
    date = artifact["selector_date"]
    revision_values: dict[str, float] = {}
    news_volume: dict[str, float] = {}
    sentiment: dict[str, float] = {}
    for event in artifact.get("eligible_events") or []:
        features = event.get("raw_features") or {}
        if event.get("primary_family") == "revision_shock" and "delta_scaled" in features:
            revision_values[event["ticker"]] = float(features["delta_scaled"])
        if event.get("primary_family") == "news_shock":
            if features.get("weighted_article_count") is not None:
                news_volume[event["ticker"]] = float(features["weighted_article_count"])
            if features.get("weighted_sentiment") is not None:
                sentiment[event["ticker"]] = float(features["weighted_sentiment"])
    if revision_values:
        append_history_file(state_dir / "history_revision.json", date, revision_values)
    if news_volume:
        append_history_file(state_dir / "history_news_volume.json", date, news_volume)
    if sentiment:
        append_history_file(state_dir / "history_sentiment.json", date, sentiment)
    # 标题历史:为 staleness 攒 trailing 语料。对**所有**当日有新闻的票持久化
    # (不只 eligible)——staleness 必须在首次触发之前就有历史可比。
    # 每票每日最多 5 个最大簇的代表标题;keep=15 天(trailing-10 够用+余量)。
    titles: dict[str, Any] = {}
    for ticker, articles in inputs.news_today.items():
        if not articles:
            continue
        clusters = sorted(dedup_articles(articles), key=lambda c: -c["size"])[:5]
        reps = [t for c in clusters if (t := str(c["representative"].get("title") or ""))]
        if reps:
            titles[ticker] = reps
    if titles:
        append_history_file(state_dir / "history_news_titles.json", date, titles, keep=15)
