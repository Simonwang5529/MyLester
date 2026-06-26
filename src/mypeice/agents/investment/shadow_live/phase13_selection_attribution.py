"""Phase13 candidate-day dataset with outcome labels.

Pure, analysis-only module that turns Phase13 tier1 replay outputs into a
candidate-day dataset: one row per snapshot candidate, enriched with trade
links, forward returns, and an outcome bucket.

Nothing here trades, mutates an account, or reads files. All I/O lives in
the CLI (Task 5). See docs/superpowers/plans/ for research context.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.shadow_live.entry_risk_sizing import stop_distance_pct
from mypeice.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)
from mypeice.agents.investment.shadow_live.selector_leader_filter import (
    classify_selector_leader_filter,
)


SCORE_SEPARATION_THRESHOLD = 10.0
RANK_SEPARATION_THRESHOLD = 1.0
BASKET_CORR_THRESHOLD = 0.60
BASKET_HARD_STOP_PNL_CAPTURE_THRESHOLD = 0.50
MIN_SELECTED_BIG_WINNER_COUNT = 5
MIN_HARD_STOP_LOSER_COUNT = 5
FORWARD_HORIZONS = (3, 5, 10, 21)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN guard
        return None
    return out


def _sell_sort_key(sell: dict[str, Any]) -> str:
    return str(sell.get("timestamp") or sell.get("exit_date") or "")


def _mean_from_rows(rows: list[dict[str, Any]], key: str) -> float | None:
    values = [_float_or_none(row.get(key)) for row in rows]
    clean = [value for value in values if value is not None]
    if not clean:
        return None
    return round(statistics.fmean(clean), 6)


def _build_panel_by_ticker(
    daily_panel_rows: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = {}
    for row in daily_panel_rows:
        ticker = str(row.get("ticker") or "").upper()
        panel.setdefault(ticker, []).append(row)
    for rows in panel.values():
        rows.sort(key=lambda r: str(r.get("date") or ""))
    return panel


def _panel_end_date(panel_by_ticker: dict[str, list[dict[str, Any]]]) -> str | None:
    dates = [
        str(row.get("date") or "")
        for rows in panel_by_ticker.values()
        for row in rows
        if row.get("date")
    ]
    return max(dates) if dates else None


def _pre_as_of_close_rows(
    panel_by_ticker: dict[str, list[dict[str, Any]]],
    ticker: str,
    as_of: str,
) -> list[dict[str, Any]]:
    rows = panel_by_ticker.get(str(ticker or "").upper()) or []
    return [row for row in rows if str(row.get("date") or "") < as_of]


def _close_returns(
    panel_by_ticker: dict[str, list[dict[str, Any]]],
    ticker: str,
    as_of: str,
) -> list[tuple[str, float]]:
    close_rows = _pre_as_of_close_rows(panel_by_ticker, ticker, as_of)
    if len(close_rows) < 11:
        return []

    preferred_window = 20 if len(close_rows) >= 21 else 10
    window_rows = close_rows[-(preferred_window + 1):]

    returns: list[tuple[str, float]] = []
    prev_close: float | None = None
    prev_date: str | None = None
    for row in window_rows:
        close = _float_or_none(row.get("close"))
        row_date = str(row.get("date") or "")
        if close is None or close == 0.0:
            prev_close = None
            prev_date = None
            continue
        if prev_close is not None and prev_date is not None:
            returns.append((row_date, close / prev_close - 1.0))
        prev_close = close
        prev_date = row_date
    return returns


def _aligned_pair_correlation(
    panel_by_ticker: dict[str, list[dict[str, Any]]],
    left_ticker: str,
    right_ticker: str,
    as_of: str,
) -> tuple[float | None, bool]:
    left_returns = dict(_close_returns(panel_by_ticker, left_ticker, as_of))
    right_returns = dict(_close_returns(panel_by_ticker, right_ticker, as_of))
    aligned_dates = sorted(set(left_returns) & set(right_returns))
    if len(aligned_dates) < 10:
        return None, True

    left_series = [left_returns[date] for date in aligned_dates]
    right_series = [right_returns[date] for date in aligned_dates]
    try:
        return statistics.correlation(left_series, right_series), False
    except statistics.StatisticsError:
        return None, True


# ---------------------------------------------------------------------------
# Public interfaces
# ---------------------------------------------------------------------------

def link_buys_by_ticker_date(
    replay_report: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Map (entry_date, ticker) -> BUY dict with linked_sell attached.

    For each BUY trade in ``replay_report["trades"]`` the key is
    ``(entry_date, ticker.upper())``. SELL rows are matched to BUYs via
    ``matched_entry_trade_id == paper_trade_id``; when multiple SELLs match,
    the latest by ``timestamp`` / ``exit_date`` wins.

    The matched SELL (if any) is attached to the BUY dict under
    ``linked_sell``. BUY dicts are shallow-cloned so the report is not
    mutated.
    """
    trades: list[dict[str, Any]] = replay_report.get("trades") or []

    # First pass: index all SELLs by entry_id, keeping latest
    latest_sell_by_entry: dict[str, dict[str, Any]] = {}
    for trade in trades:
        if str(trade.get("side") or "").upper() != "SELL":
            continue
        entry_id = trade.get("matched_entry_trade_id")
        if not entry_id:
            continue
        entry_id = str(entry_id)
        existing = latest_sell_by_entry.get(entry_id)
        if existing is None or _sell_sort_key(trade) >= _sell_sort_key(existing):
            latest_sell_by_entry[entry_id] = trade

    # Second pass: index BUYs by (entry_date, ticker)
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for trade in trades:
        if str(trade.get("side") or "").upper() != "BUY":
            continue
        ticker = str(trade.get("ticker") or "").upper()
        entry_date = str(trade.get("entry_date") or "")
        key = (entry_date, ticker)
        entry_id = str(trade.get("paper_trade_id") or "")
        buy_clone = dict(trade)
        buy_clone["linked_sell"] = latest_sell_by_entry.get(entry_id)
        result[key] = buy_clone

    return result


def forward_return(
    panel: dict[str, list[dict[str, Any]]],
    ticker: str,
    as_of: str,
    horizon_days: int,
) -> float | None:
    """Compute forward return for ``ticker`` starting on or after ``as_of``.

    Finds the first row in ``panel[ticker]`` whose ``date >= as_of`` (the
    anchor). Then advances exactly ``horizon_days`` trading rows to get the
    horizon close. Returns ``horizon_close / anchor_close - 1``, or ``None``
    when either the anchor or horizon row is missing.

    ``panel`` must be sorted ascending by date.
    """
    rows = panel.get(ticker)
    if not rows:
        return None

    # Find anchor index: first row with date >= as_of (string compare is fine for ISO dates)
    anchor_idx: int | None = None
    for i, row in enumerate(rows):
        if str(row.get("date") or "") >= as_of:
            anchor_idx = i
            break

    if anchor_idx is None:
        return None

    anchor_close = _float_or_none(rows[anchor_idx].get("close"))
    if anchor_close is None or anchor_close == 0.0:
        return None

    horizon_idx = anchor_idx + horizon_days
    if horizon_idx >= len(rows):
        return None

    horizon_close = _float_or_none(rows[horizon_idx].get("close"))
    if horizon_close is None:
        return None

    return horizon_close / anchor_close - 1.0


def qqq_alpha(
    panel: dict[str, list[dict[str, Any]]],
    ticker: str,
    as_of: str,
    horizon_days: int,
) -> float | None:
    """Excess return of ``ticker`` over QQQ for the same horizon.

    Returns ``forward_return(ticker) - forward_return("QQQ")``, or ``None``
    when either side is None.
    """
    ticker_ret = forward_return(panel, ticker, as_of, horizon_days)
    qqq_ret = forward_return(panel, "QQQ", as_of, horizon_days)
    if ticker_ret is None or qqq_ret is None:
        return None
    return ticker_ret - qqq_ret


def pit_correlation_basket(
    candidate: dict[str, Any],
    peers: list[dict[str, Any]],
    panel_by_ticker: dict[str, list[dict[str, Any]]],
    as_of: str,
    *,
    threshold: float = 0.60,
) -> dict[str, Any]:
    """Summarize point-in-time correlation between a candidate and peer basket."""
    candidate_ticker = str(candidate.get("ticker") or "").upper()
    peer_corrs: list[float] = []
    insufficient_history = False

    for peer in peers:
        peer_ticker = str(peer.get("ticker") or "").upper()
        if not peer_ticker or peer_ticker == candidate_ticker:
            continue
        corr, pair_insufficient = _aligned_pair_correlation(
            panel_by_ticker,
            candidate_ticker,
            peer_ticker,
            as_of,
        )
        insufficient_history = insufficient_history or pair_insufficient
        if corr is not None:
            peer_corrs.append(corr)

    if not peer_corrs:
        return {
            "correlated_peer_count": 0,
            "max_pair_corr_to_peers": None,
            "avg_pair_corr_to_peers": None,
            "basket_insufficient_history": insufficient_history,
        }

    correlated_count = sum(1 for corr in peer_corrs if corr >= threshold)
    return {
        "correlated_peer_count": correlated_count,
        "max_pair_corr_to_peers": max(peer_corrs),
        "avg_pair_corr_to_peers": statistics.fmean(peer_corrs),
        "basket_insufficient_history": insufficient_history,
    }


def _quartile_threshold(pnls: list[float]) -> float | None:
    """Return the 75th-percentile PnL cutoff (top-quartile boundary).

    Uses the same algorithm as ``statistics.quantiles`` with n=4 (quartiles).
    Returns None when the list has fewer than 2 elements (undefined quartile).
    """
    clean = [p for p in pnls if p is not None]
    if len(clean) < 2:
        return None
    # statistics.quantiles returns [Q1, Q2, Q3]
    return statistics.quantiles(clean, n=4)[2]  # Q3 = 75th percentile


def _get_realized_fields(
    buy: dict[str, Any],
) -> tuple[float | None, float | None, str | None]:
    """Extract (realized_pnl, realized_return, exit_trigger) preferring the linked SELL."""
    sell: dict[str, Any] | None = buy.get("linked_sell")
    if sell is not None:
        pnl = _float_or_none(sell.get("realized_pnl"))
        ret = _float_or_none(sell.get("realized_return"))
        trigger = sell.get("exit_trigger")
        # Fall back to BUY fields when SELL fields are missing
        if pnl is None:
            pnl = _float_or_none(buy.get("realized_pnl"))
        if ret is None:
            ret = _float_or_none(buy.get("realized_return"))
    else:
        pnl = _float_or_none(buy.get("realized_pnl"))
        ret = _float_or_none(buy.get("realized_return"))
        trigger = None
    return pnl, ret, (str(trigger).strip().lower() if trigger else None)


def _canonical_utc_instant_string(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "T" not in raw:
        return raw
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _snapshot_timestamp_key(snapshot: dict[str, Any]) -> str:
    return _canonical_utc_instant_string(
        snapshot.get("generated_at")
        or snapshot.get("timestamp")
        or snapshot.get("as_of")
        or ""
    )


def _trace_timestamp_key(trace: dict[str, Any]) -> str:
    return _canonical_utc_instant_string(trace.get("timestamp") or trace.get("as_of") or "")


def _trace_is_executed_buy(trace: dict[str, Any] | None) -> bool:
    if trace is None:
        return False
    if trace.get("executed_buy") is True:
        return True
    return str(trace.get("terminal_disposition") or "").strip().lower() == "executed_buy"


def _setup_family_fields(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("setup_family"):
        return {
            "setup_family": row.get("setup_family"),
            "setup_subtype": row.get("setup_subtype") or "unknown",
            "setup_quality_score": row.get("setup_quality_score"),
            "score_role": row.get("score_role") or "coarse_filter_only",
            "selector_alpha_status": row.get("selector_alpha_status") or "not_validated_for_ranking",
        }
    unified = row.get("unified_score_payload") if isinstance(row.get("unified_score_payload"), dict) else row
    return classify_selector_setup_family(
        row=row,
        score=row,
        evidence=row,
        unified=unified,
    )


def _leader_filter_fields(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("leader_filter_status"):
        return {
            "leader_filter_pass": bool(row.get("leader_filter_pass")),
            "leader_filter_status": row.get("leader_filter_status"),
            "leader_filter_score": row.get("leader_filter_score"),
            "leader_filter_reasons": row.get("leader_filter_reasons"),
            "leader_filter_components": row.get("leader_filter_components"),
            "leader_filter_role": row.get("leader_filter_role") or "observation_only_filter_label",
            "leader_filter_alpha_status": row.get("leader_filter_alpha_status") or "not_validated_for_ranking",
        }
    unified = row.get("unified_score_payload") if isinstance(row.get("unified_score_payload"), dict) else row
    return classify_selector_leader_filter(
        row=row,
        score=row,
        evidence=row,
        unified=unified,
    )


def outcome_label_for_candidate(
    candidate: dict[str, Any],
    buy: dict[str, Any] | None,
    qqq_alpha_10d: float | None,
) -> str:
    """Assign one outcome bucket string to a candidate row.

    Bought candidates (``buy`` is not None):
      - ``hard_stop_loser``: linked SELL exit_trigger == "hard_stop" and
        realized PnL < 0.
      - ``selected_big_winner``: realized_return >= 0.15 OR realized PnL is in
        the top quartile threshold passed in ``candidate['selected_pnl_q3']``.
      - ``selected_positive``: realized PnL > 0 but not a big winner.
      - ``selected_open_unknown``: no realized exit outcome is available yet.
      - ``non_hard_stop_loser``: realized PnL < 0, trigger != hard_stop.

    Not-bought candidates (``buy`` is None):
      - ``rejected_winner``: eligible_but_not_bought is true and either
        fwd_10d_return >= 0.15 OR qqq_alpha_10d >= 0.08.
      - ``rejected_other``: otherwise.
    """
    if buy is not None:
        pnl, ret, trigger = _get_realized_fields(buy)

        if pnl is None and ret is None and trigger is None:
            return "selected_open_unknown"

        # hard_stop_loser
        if trigger == "hard_stop" and pnl is not None and pnl < 0:
            return "hard_stop_loser"

        # selected_big_winner via return threshold
        if ret is not None and ret >= 0.15:
            return "selected_big_winner"

        # selected_big_winner via top-quartile PnL
        q3 = _float_or_none(candidate.get("selected_pnl_q3"))
        if pnl is not None and pnl > 0 and q3 is not None and q3 > 0 and pnl >= q3:
            return "selected_big_winner"

        # selected_positive
        if pnl is not None and pnl > 0:
            return "selected_positive"

        # non_hard_stop_loser (pnl <= 0 and not hard_stop)
        return "non_hard_stop_loser"

    else:
        # Not bought — use forward return signals
        if not bool(candidate.get("eligible_but_not_bought")):
            return "rejected_other"

        fwd_10d = _float_or_none(candidate.get("fwd_10d_return"))
        alpha = _float_or_none(qqq_alpha_10d)

        if (fwd_10d is not None and fwd_10d >= 0.15) or (alpha is not None and alpha >= 0.08):
            return "rejected_winner"

        return "rejected_other"


def annotate_correlation_baskets(
    rows: list[dict[str, Any]],
    panel_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add point-in-time basket correlation fields to candidate rows."""
    panel_by_ticker = _build_panel_by_ticker(panel_rows)
    annotated = [dict(row) for row in rows]

    rows_by_as_of: dict[str, list[dict[str, Any]]] = {}
    for row in annotated:
        rows_by_as_of.setdefault(str(row.get("as_of") or ""), []).append(row)

    selected_buys = [row for row in annotated if bool(row.get("selected_for_buy"))]

    for row in annotated:
        row.setdefault("correlated_open_position_count", 0)
        row.setdefault("max_pair_corr_to_open_positions", None)
        row.setdefault("avg_pair_corr_to_open_positions", None)
        row.setdefault("same_day_correlated_selected_count", 0)
        row.setdefault("same_day_correlated_top_eligible_count", 0)
        row.setdefault("correlation_basket_id", None)
        row.setdefault("basket_insufficient_history", False)

        if not bool(row.get("selected_for_buy")):
            continue

        as_of = str(row.get("as_of") or "")
        row["correlation_basket_id"] = f"{as_of}|{row.get('ticker')}"

        open_positions = []
        for other in selected_buys:
            if other is row:
                continue
            other_as_of = str(other.get("as_of") or "")
            if other_as_of >= as_of:
                continue
            exit_date = str(other.get("exit_date") or "")
            if not exit_date or exit_date > as_of:
                open_positions.append(other)

        same_day_rows = rows_by_as_of.get(as_of, [])
        same_day_selected = [
            other
            for other in same_day_rows
            if other is not row and bool(other.get("selected_for_buy"))
        ]
        same_day_top_eligible = [
            other
            for other in same_day_rows
            if other is not row
            and (
                bool(other.get("selected_for_buy"))
                or bool(other.get("eligible_but_not_bought"))
            )
        ]

        open_summary = pit_correlation_basket(row, open_positions, panel_by_ticker, as_of)
        selected_summary = pit_correlation_basket(row, same_day_selected, panel_by_ticker, as_of)
        eligible_summary = pit_correlation_basket(row, same_day_top_eligible, panel_by_ticker, as_of)

        row["correlated_open_position_count"] = open_summary["correlated_peer_count"]
        row["max_pair_corr_to_open_positions"] = open_summary["max_pair_corr_to_peers"]
        row["avg_pair_corr_to_open_positions"] = open_summary["avg_pair_corr_to_peers"]
        row["same_day_correlated_selected_count"] = selected_summary["correlated_peer_count"]
        row["same_day_correlated_top_eligible_count"] = eligible_summary["correlated_peer_count"]
        row["basket_insufficient_history"] = bool(
            open_summary["basket_insufficient_history"]
            or selected_summary["basket_insufficient_history"]
            or eligible_summary["basket_insufficient_history"]
        )

    return annotated


def winner_vs_loser_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    big_winners = [row for row in rows if row.get("outcome_bucket") == "selected_big_winner"]
    hard_stops = [row for row in rows if row.get("outcome_bucket") == "hard_stop_loser"]

    big_winner_avg_score = _mean_from_rows(big_winners, "score")
    hard_stop_avg_score = _mean_from_rows(hard_stops, "score")
    big_winner_avg_rank = _mean_from_rows(big_winners, "rank")
    hard_stop_avg_rank = _mean_from_rows(hard_stops, "rank")

    score_spread = None
    if big_winner_avg_score is not None and hard_stop_avg_score is not None:
        score_spread = round(big_winner_avg_score - hard_stop_avg_score, 6)

    rank_spread = None
    if big_winner_avg_rank is not None and hard_stop_avg_rank is not None:
        rank_spread = round(hard_stop_avg_rank - big_winner_avg_rank, 6)

    return {
        "selected_big_winner_count": len(big_winners),
        "hard_stop_loser_count": len(hard_stops),
        "selected_big_winner_avg_score": big_winner_avg_score,
        "hard_stop_loser_avg_score": hard_stop_avg_score,
        "selected_big_winner_avg_rank": big_winner_avg_rank,
        "hard_stop_loser_avg_rank": hard_stop_avg_rank,
        "selected_big_winner_avg_stop_distance_pct": _mean_from_rows(big_winners, "stop_distance_pct"),
        "hard_stop_loser_avg_stop_distance_pct": _mean_from_rows(hard_stops, "stop_distance_pct"),
        "selected_big_winner_avg_fwd_10d_return": _mean_from_rows(big_winners, "fwd_10d_return"),
        "hard_stop_loser_avg_fwd_10d_return": _mean_from_rows(hard_stops, "fwd_10d_return"),
        "selected_big_winner_avg_qqq_alpha": _mean_from_rows(big_winners, "fwd_10d_alpha_vs_qqq"),
        "hard_stop_loser_avg_qqq_alpha": _mean_from_rows(hard_stops, "fwd_10d_alpha_vs_qqq"),
        "score_spread_big_winner_minus_hard_stop": score_spread,
        "rank_spread_big_winner_minus_hard_stop": rank_spread,
    }


def selected_vs_rejected_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    executed_winners = [row for row in rows if row.get("outcome_bucket") == "selected_big_winner"]
    eligible_rejected = [row for row in rows if bool(row.get("eligible_but_not_bought"))]
    rejected_winners = [row for row in eligible_rejected if row.get("outcome_bucket") == "rejected_winner"]
    raw_rejected_winners = [
        row for row in rejected_winners
        if (_float_or_none(row.get("fwd_10d_return")) or float("-inf")) >= 0.15
    ]
    alpha_rejected_winners = [
        row for row in rejected_winners
        if (_float_or_none(row.get("fwd_10d_alpha_vs_qqq")) or float("-inf")) >= 0.08
    ]

    executed_avg_rank = _mean_from_rows(executed_winners, "rank")
    rejected_avg_rank = _mean_from_rows(rejected_winners, "rank")
    executed_avg_score = _mean_from_rows(executed_winners, "score")
    rejected_avg_score = _mean_from_rows(rejected_winners, "score")
    executed_outrank = None
    if executed_avg_rank is not None and rejected_avg_rank is not None:
        executed_outrank = executed_avg_rank < rejected_avg_rank
    score_spread = None
    executed_score_beats_rejected = None
    if executed_avg_score is not None and rejected_avg_score is not None:
        score_spread = round(executed_avg_score - rejected_avg_score, 6)
        executed_score_beats_rejected = score_spread > 0.0

    return {
        "executed_winner_count": len(executed_winners),
        "eligible_rejected_count": len(eligible_rejected),
        "rejected_winner_count": len(rejected_winners),
        "raw_rejected_winner_count": len(raw_rejected_winners),
        "alpha_rejected_winner_count": len(alpha_rejected_winners),
        "executed_winner_avg_score": executed_avg_score,
        "rejected_winner_avg_score": rejected_avg_score,
        "executed_winner_avg_rank": executed_avg_rank,
        "rejected_winner_avg_rank": rejected_avg_rank,
        "executed_winners_outrank_rejected_winners": executed_outrank,
        "executed_winner_score_spread_vs_rejected_winners": score_spread,
        "executed_winner_score_beats_rejected_winners": executed_score_beats_rejected,
    }


def theme_exposure_attribution(rows: list[dict[str, Any]]) -> dict[str, Any]:
    hard_stops = [row for row in rows if row.get("outcome_bucket") == "hard_stop_loser"]
    correlated_hard_stops = [
        row
        for row in hard_stops
        if (_float_or_none(row.get("avg_pair_corr_to_open_positions")) is not None)
        and (_float_or_none(row.get("avg_pair_corr_to_open_positions")) or 0.0) >= BASKET_CORR_THRESHOLD
        and int(_float_or_none(row.get("correlated_open_position_count")) or 0) > 0
    ]

    abs_hard_stop_pnl = sum(
        abs(_float_or_none(row.get("realized_pnl")) or 0.0)
        for row in hard_stops
    )
    abs_correlated_pnl = sum(
        abs(_float_or_none(row.get("realized_pnl")) or 0.0)
        for row in correlated_hard_stops
    )
    pnl_capture_rate = round(abs_correlated_pnl / abs_hard_stop_pnl, 6) if abs_hard_stop_pnl else 0.0
    avg_pairwise_corr = _mean_from_rows(correlated_hard_stops, "avg_pair_corr_to_open_positions")
    theme_risk_dominates = (
        avg_pairwise_corr is not None
        and avg_pairwise_corr >= BASKET_CORR_THRESHOLD
        and pnl_capture_rate >= BASKET_HARD_STOP_PNL_CAPTURE_THRESHOLD
    )

    return {
        "hard_stop_loser_count": len(hard_stops),
        "correlated_hard_stop_count": len(correlated_hard_stops),
        "avg_pairwise_corr_hard_stop_basket": avg_pairwise_corr,
        "hard_stop_pnl_capture_rate": pnl_capture_rate,
        "theme_risk_dominates": theme_risk_dominates,
    }


def setup_family_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        family = str(row.get("setup_family") or "unclassified")
        grouped.setdefault(family, []).append(row)

    families: dict[str, dict[str, Any]] = {}
    for family, family_rows in sorted(grouped.items()):
        selected = [row for row in family_rows if bool(row.get("selected_for_buy"))]
        eligible_rejected = [row for row in family_rows if bool(row.get("eligible_but_not_bought"))]
        hard_stops = [row for row in family_rows if row.get("outcome_bucket") == "hard_stop_loser"]
        rejected_winners = [row for row in family_rows if row.get("outcome_bucket") == "rejected_winner"]
        daily_rows = _setup_family_daily_rows(family_rows)
        families[family] = {
            "candidate_count": len(family_rows),
            "day_count": len(daily_rows),
            "avg_daily_candidate_count": _mean_from_rows(daily_rows, "candidate_count"),
            "selected_count": len(selected),
            "eligible_rejected_count": len(eligible_rejected),
            "hard_stop_loser_count": len(hard_stops),
            "rejected_winner_count": len(rejected_winners),
            "avg_fwd_3d_alpha_vs_qqq": _mean_from_rows(daily_rows, "avg_fwd_3d_alpha_vs_qqq"),
            "avg_fwd_5d_alpha_vs_qqq": _mean_from_rows(daily_rows, "avg_fwd_5d_alpha_vs_qqq"),
            "avg_fwd_10d_alpha_vs_qqq": _mean_from_rows(daily_rows, "avg_fwd_10d_alpha_vs_qqq"),
            "avg_stop_distance_pct": _mean_from_rows(daily_rows, "avg_stop_distance_pct"),
        }

    return {
        "family_count": len(families),
        "families": families,
        "interpretation": "observation_only_not_execution_rule",
        "aggregation": "daily_mean_by_as_of",
    }


def _setup_family_daily_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        as_of = str(row.get("as_of") or "")
        grouped.setdefault(as_of, []).append(row)
    return [
        {
            "as_of": as_of,
            "candidate_count": len(day_rows),
            "avg_fwd_3d_alpha_vs_qqq": _mean_from_rows(day_rows, "fwd_3d_alpha_vs_qqq"),
            "avg_fwd_5d_alpha_vs_qqq": _mean_from_rows(day_rows, "fwd_5d_alpha_vs_qqq"),
            "avg_fwd_10d_alpha_vs_qqq": _mean_from_rows(day_rows, "fwd_10d_alpha_vs_qqq"),
            "avg_stop_distance_pct": _mean_from_rows(day_rows, "stop_distance_pct"),
        }
        for as_of, day_rows in sorted(grouped.items())
    ]


def selection_attribution_verdict(
    winner_loser: dict[str, Any],
    selected_rejected: dict[str, Any],
    theme: dict[str, Any],
) -> dict[str, Any]:
    selected_big_winner_count = int(
        _float_or_none(winner_loser.get("selected_big_winner_count")) or 0
    )
    hard_stop_loser_count = int(
        _float_or_none(winner_loser.get("hard_stop_loser_count")) or 0
    )
    sample_sufficient = (
        selected_big_winner_count >= MIN_SELECTED_BIG_WINNER_COUNT
        and hard_stop_loser_count >= MIN_HARD_STOP_LOSER_COUNT
    )
    score_spread = _float_or_none(winner_loser.get("score_spread_big_winner_minus_hard_stop"))
    rank_spread = _float_or_none(winner_loser.get("rank_spread_big_winner_minus_hard_stop"))
    has_material_winner_loser_edge = (
        score_spread is not None
        and rank_spread is not None
        and score_spread >= SCORE_SEPARATION_THRESHOLD
        and rank_spread >= RANK_SEPARATION_THRESHOLD
    )
    executed_outrank = selected_rejected.get("executed_winners_outrank_rejected_winners") is True
    executed_score_beats_rejected = (
        selected_rejected.get("executed_winner_score_beats_rejected_winners") is True
    )
    theme_risk_dominates = theme.get("theme_risk_dominates") is True

    if not sample_sufficient:
        verdict = "INSUFFICIENT_SAMPLE"
    elif has_material_winner_loser_edge and executed_outrank and executed_score_beats_rejected:
        verdict = "SCORE_HAS_SELECTION_EDGE"
    elif (not has_material_winner_loser_edge) and theme_risk_dominates:
        verdict = "SCORE_EDGE_WEAK_THEME_RISK_DOMINATES"
    else:
        verdict = "NO_CLEAR_SELECTION_EDGE"

    return {
        "verdict": verdict,
        "score_separation_threshold": SCORE_SEPARATION_THRESHOLD,
        "rank_separation_threshold": RANK_SEPARATION_THRESHOLD,
        "basket_corr_threshold": BASKET_CORR_THRESHOLD,
        "basket_hard_stop_pnl_capture_threshold": BASKET_HARD_STOP_PNL_CAPTURE_THRESHOLD,
        "min_selected_big_winner_count": MIN_SELECTED_BIG_WINNER_COUNT,
        "min_hard_stop_loser_count": MIN_HARD_STOP_LOSER_COUNT,
        "selected_big_winner_count": selected_big_winner_count,
        "hard_stop_loser_count": hard_stop_loser_count,
        "sample_sufficient": sample_sufficient,
        "has_material_winner_loser_edge": has_material_winner_loser_edge,
        "executed_winners_outrank_rejected_winners": executed_outrank,
        "executed_winner_score_beats_rejected_winners": executed_score_beats_rejected,
        "theme_risk_dominates": theme_risk_dominates,
    }


def build_candidate_dataset(
    snapshots: list[dict[str, Any]],
    trace_rows: list[dict[str, Any]],
    replay_report: dict[str, Any],
    daily_panel_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build one output row per snapshot candidate.

    Parameters
    ----------
    snapshots:
        List of snapshot dicts, each with ``as_of`` (str) and ``rows``
        (list of candidate dicts).
    trace_rows:
        Flat list of selection-trace dicts, each with at least ``as_of``,
        ``ticker``, ``terminal_stage``, ``terminal_disposition``.
    replay_report:
        A Phase13 replay report dict with ``trades`` list.
    daily_panel_rows:
        Flat list of daily OHLCV dicts ``{ticker, date, open, high, low, close, volume}``,
        sorted ascending by date per ticker (or will be sorted here).

    Returns a flat list of enriched candidate dicts.
    """
    # Build panel: group daily rows by ticker, sorted ascending by date
    panel = _build_panel_by_ticker(daily_panel_rows)
    panel_end_date = _panel_end_date(panel)

    # Build trade index keyed by (entry_date, ticker)
    buys_by_key = link_buys_by_ticker_date(replay_report)

    # Collect all selected PnLs for top-quartile calculation
    selected_pnls: list[float] = []
    for buy in buys_by_key.values():
        pnl, _, _ = _get_realized_fields(buy)
        if pnl is not None:
            selected_pnls.append(pnl)
    selected_pnl_q3 = _quartile_threshold(selected_pnls)

    # Build trace index keyed by (timestamp, ticker). When trace rows are
    # present, selection must use the exact timestamp key only. Legacy payloads
    # that omit timestamps still collapse to as_of because the timestamp helpers
    # fall back to as_of on both the snapshot and trace sides.
    trace_index: dict[tuple[str, str], dict[str, Any]] = {}
    for tr in trace_rows:
        t = str(tr.get("ticker") or "").upper()
        ts_key = _trace_timestamp_key(tr)
        trace_index[(ts_key, t)] = tr

    _ELIGIBLE_BUT_NOT_BOUGHT = {"blocked_execution_gate", "not_selected_by_priority"}

    output: list[dict[str, Any]] = []
    has_trace_rows = bool(trace_rows)

    for snapshot in snapshots:
        as_of = str(snapshot.get("as_of") or "")
        snapshot_ts_key = _snapshot_timestamp_key(snapshot)
        for row in snapshot.get("rows") or []:
            ticker = str(row.get("ticker") or "").upper()
            key = (as_of, ticker)

            # Trade link
            buy = buys_by_key.get(key)

            # Trace match
            trace = trace_index.get((snapshot_ts_key, ticker)) if has_trace_rows else None
            selected_for_buy = buy is not None and (
                _trace_is_executed_buy(trace) if has_trace_rows else True
            )
            terminal_stage = trace.get("terminal_stage") if trace else None
            terminal_disposition = trace.get("terminal_disposition") if trace else None
            eligible_but_not_bought = (
                str(terminal_disposition or "").lower() in _ELIGIBLE_BUT_NOT_BOUGHT
            )

            # Forward returns
            fwd_returns = {
                horizon: forward_return(panel, ticker, as_of, horizon)
                for horizon in FORWARD_HORIZONS
            }
            alphas = {
                horizon: qqq_alpha(panel, ticker, as_of, horizon)
                for horizon in FORWARD_HORIZONS
            }
            fwd_10d = fwd_returns[10]
            alpha_10d = alphas[10]

            # Realized fields
            realized_pnl: float | None = None
            realized_return_val: float | None = None
            exit_trigger: str | None = None
            exit_date: str | None = None
            effective_buy = buy if selected_for_buy else None
            if effective_buy is not None:
                realized_pnl, realized_return_val, exit_trigger = _get_realized_fields(effective_buy)
                sell = effective_buy.get("linked_sell")
                if sell is not None and sell.get("exit_date"):
                    exit_date = str(sell.get("exit_date"))

            # Stop distance
            entry_price = _float_or_none(row.get("entry_price"))
            stp_price = _float_or_none(row.get("stop_price"))
            sdp = stop_distance_pct({"entry_price": entry_price, "stop_price": stp_price})
            setup_family = _setup_family_fields(row)
            leader_filter = _leader_filter_fields(row)

            # Outcome bucket
            candidate_with_fwd = dict(row)
            candidate_with_fwd["fwd_10d_return"] = fwd_10d
            candidate_with_fwd["eligible_but_not_bought"] = eligible_but_not_bought
            candidate_with_fwd["selected_pnl_q3"] = selected_pnl_q3
            bucket = outcome_label_for_candidate(
                candidate_with_fwd,
                effective_buy,
                alpha_10d,
            )

            output.append({
                "as_of": as_of,
                "timestamp": snapshot_ts_key,
                "ticker": ticker,
                "daily_panel_end_date": panel_end_date,
                "rank": row.get("rank"),
                "score": row.get("score"),
                "risk_bucket": row.get("risk_bucket"),
                "first_cluster_flag": bool(row.get("first_cluster_flag")),
                "entry_state": row.get("entry_state"),
                "daily_selected": row.get("daily_selected"),
                "setup_family": setup_family["setup_family"],
                "setup_subtype": setup_family["setup_subtype"],
                "setup_quality_score": setup_family["setup_quality_score"],
                "score_role": setup_family["score_role"],
                "selector_alpha_status": setup_family["selector_alpha_status"],
                "leader_filter_pass": leader_filter["leader_filter_pass"],
                "leader_filter_status": leader_filter["leader_filter_status"],
                "leader_filter_score": leader_filter["leader_filter_score"],
                "leader_filter_reasons": leader_filter.get("leader_filter_reasons"),
                "leader_filter_components": leader_filter.get("leader_filter_components"),
                "leader_filter_role": leader_filter["leader_filter_role"],
                "leader_filter_alpha_status": leader_filter["leader_filter_alpha_status"],
                "stop_price": stp_price,
                "entry_price": entry_price,
                "stop_distance_pct": sdp,
                "selected_for_buy": selected_for_buy,
                "terminal_stage": terminal_stage,
                "terminal_disposition": terminal_disposition,
                "eligible_but_not_bought": eligible_but_not_bought,
                "fwd_3d_return": fwd_returns[3],
                "fwd_5d_return": fwd_returns[5],
                "fwd_10d_return": fwd_returns[10],
                "fwd_21d_return": fwd_returns[21],
                "fwd_3d_alpha_vs_qqq": alphas[3],
                "fwd_5d_alpha_vs_qqq": alphas[5],
                "fwd_10d_alpha_vs_qqq": alphas[10],
                "fwd_21d_alpha_vs_qqq": alphas[21],
                "realized_pnl": realized_pnl,
                "realized_return": realized_return_val,
                "exit_date": exit_date,
                "exit_trigger": exit_trigger,
                "outcome_bucket": bucket,
            })

    return annotate_correlation_baskets(output, daily_panel_rows)
