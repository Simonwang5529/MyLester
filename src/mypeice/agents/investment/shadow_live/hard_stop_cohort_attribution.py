"""Replay-only hard-stop cohort entry attribution.

Pure, analysis-only functions that read existing Phase13 artifact replay
reports, link each BUY to its exit outcome, extract entry-time features, and
summarize how hard-stop losers looked at entry versus winners and other losers.

This module never trades, never mutates an account, and never promotes an
execution gate. It exists to answer one question: can the bad (hard-stop)
cohort be separated from winners using entry-time information alone? See
docs/superpowers/plans/2026-06-22-hard-stop-cohort-entry-attribution.md.
"""

from __future__ import annotations

from typing import Any

from mypeice.agents.investment.shadow_live.entry_risk_sizing import stop_distance_pct

# Source tiers. Only tier1 may ever support a promotion claim.
TIER1 = "tier1_live_profile_baseline"
TIER2 = "tier2_live_profile_sensitivity"
TIER3 = "tier3_diagnostic_legacy_or_challenger"

OUTCOME_BUCKETS = ("hard_stop_loser", "winner", "non_hard_stop_loser", "open_unknown")


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN
        return None
    return out


def _sell_sort_key(sell: dict[str, Any]) -> str:
    return str(sell.get("timestamp") or sell.get("exit_date") or "")


def link_entry_exit_trades(trades: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map each entry trade id to its linked SELL.

    Only SELL rows link. The link key is ``matched_entry_trade_id``. When more
    than one SELL matches the same entry, the latest by timestamp/exit_date
    wins. SELL rows without an entry id are ignored.
    """
    linked: dict[str, dict[str, Any]] = {}
    for trade in trades:
        if str(trade.get("side") or "").upper() != "SELL":
            continue
        entry_id = trade.get("matched_entry_trade_id")
        if not entry_id:
            continue
        entry_id = str(entry_id)
        existing = linked.get(entry_id)
        if existing is None or _sell_sort_key(trade) >= _sell_sort_key(existing):
            linked[entry_id] = trade
    return linked


def _resolved_entry_price(buy: dict[str, Any]) -> float | None:
    return _float_or_none(buy.get("entry_price")) or _float_or_none(buy.get("simulated_fill_price"))


def _outcome_bucket(buy: dict[str, Any], sell: dict[str, Any] | None) -> str:
    if sell is None:
        # No realized exit. Fall back to mark-to-market only when reliable.
        mtm = _float_or_none(buy.get("realized_pnl"))
        if mtm is None:
            mtm = _float_or_none(buy.get("peak_return_during_hold"))
        if mtm is not None and mtm > 0:
            return "winner"
        return "open_unknown"
    pnl = _float_or_none(sell.get("realized_pnl"))
    trigger = str(sell.get("exit_trigger") or "").strip().lower()
    if pnl is None:
        return "open_unknown"
    if pnl > 0:
        return "winner"
    if pnl < 0 and trigger == "hard_stop":
        return "hard_stop_loser"
    if pnl < 0:
        return "non_hard_stop_loser"
    # Exactly flat closed trade: treat as non-hard-stop, non-winner loser-neutral.
    return "non_hard_stop_loser"


def _holding_days(buy: dict[str, Any], sell: dict[str, Any] | None) -> int | None:
    if sell is None:
        return None
    explicit = sell.get("holding_days")
    if explicit is not None:
        try:
            return int(explicit)
        except (TypeError, ValueError):
            pass
    entry = buy.get("entry_date")
    exit_date = sell.get("exit_date")
    if not entry or not exit_date:
        return None
    try:
        from datetime import date

        e = date.fromisoformat(str(entry)[:10])
        x = date.fromisoformat(str(exit_date)[:10])
        return (x - e).days
    except (TypeError, ValueError):
        return None


def _profile_compatible(report: dict[str, Any]) -> bool:
    return str(report.get("buyday_entry_engine") or "") == "vwap_only" and report.get("time_stop_days") == 21


def entry_feature_row(
    report: dict[str, Any],
    buy: dict[str, Any],
    exit_by_entry_id: dict[str, dict[str, Any]],
    *,
    source_report: str,
    source_tier: str,
) -> dict[str, Any]:
    """Normalize one BUY into an entry-feature attribution row linked to its exit."""
    entry_id = str(buy.get("paper_trade_id") or buy.get("signal_ledger_id") or "")
    sell = exit_by_entry_id.get(entry_id)

    entry_price = _resolved_entry_price(buy)
    stop_price = _float_or_none(buy.get("stop_price"))
    distance = stop_distance_pct({"entry_price": entry_price, "stop_price": stop_price})

    source_contract = report.get("source_contract")
    if not isinstance(source_contract, dict):
        source_contract = {"execution": str(source_contract)} if source_contract else {}

    return {
        # provenance
        "source_tier": source_tier,
        "source_report": source_report,
        "runtime_dir": report.get("runtime_dir"),
        "source_contract": source_contract,
        "profile_compatible": _profile_compatible(report),
        "entry_window_mode": report.get("entry_window_mode"),
        "trade_start": report.get("trade_start"),
        "entry_risk_policy": report.get("entry_risk_policy"),
        "exit_policy": report.get("exit_policy"),
        "buyday_entry_engine": report.get("buyday_entry_engine"),
        "time_stop_days": report.get("time_stop_days"),
        # entry features
        "entry_trade_id": entry_id,
        "ticker": str(buy.get("ticker") or "").upper(),
        "entry_date": buy.get("entry_date"),
        "entry_timestamp": buy.get("entry_timestamp") or buy.get("timestamp"),
        "entry_price": entry_price,
        "initial_position_pct": _float_or_none(buy.get("initial_position_pct")),
        "target_notional": _float_or_none(buy.get("target_notional")),
        "rank": buy.get("rank"),
        "score": _float_or_none(buy.get("score")),
        "entry_state": buy.get("entry_state"),
        "setup_maturity_label": buy.get("setup_maturity_label"),
        "universe_tier": buy.get("universe_tier"),
        "first_cluster_flag": bool(buy.get("first_cluster_flag")),
        "cluster_id": buy.get("cluster_id"),
        "liquidity_score": _float_or_none(buy.get("liquidity_score")),
        "stop_price": stop_price,
        "stop_distance_pct": round(distance, 6) if distance is not None else None,
        "entry_risk_atr_pct": _float_or_none(buy.get("entry_risk_atr_pct")),
        "entry_risk_high_volatility": buy.get("entry_risk_high_volatility"),
        # outcome
        "realized_pnl": _float_or_none(sell.get("realized_pnl")) if sell else _float_or_none(buy.get("realized_pnl")),
        "realized_return": (
            _float_or_none(sell.get("realized_return")) if sell else _float_or_none(buy.get("realized_return"))
        ),
        "exit_trigger": sell.get("exit_trigger") if sell else None,
        "exit_date": sell.get("exit_date") if sell else None,
        "holding_days": _holding_days(buy, sell),
        "outcome_bucket": _outcome_bucket(buy, sell),
    }


def build_entry_feature_rows(
    reports: list[tuple[str, str, dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Flatten multiple (source_tier, source_report, report) tuples into BUY rows."""
    rows: list[dict[str, Any]] = []
    for source_tier, source_report, report in reports:
        trades = report.get("trades") or []
        exit_by_entry = link_entry_exit_trades(trades)
        for trade in trades:
            if str(trade.get("side") or "").upper() != "BUY":
                continue
            rows.append(
                entry_feature_row(
                    report,
                    trade,
                    exit_by_entry,
                    source_report=source_report,
                    source_tier=source_tier,
                )
            )
    return rows


def _avg(values: list[float]) -> float | None:
    clean = [v for v in values if v is not None]
    return round(sum(clean) / len(clean), 6) if clean else None


def summarize_outcome_cohorts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-outcome-bucket counts, PnL, and average entry features."""
    bucket_counts = {bucket: 0 for bucket in OUTCOME_BUCKETS}
    cohorts: dict[str, Any] = {}
    for bucket in OUTCOME_BUCKETS:
        members = [r for r in rows if r.get("outcome_bucket") == bucket]
        bucket_counts[bucket] = len(members)
        pnls = [_float_or_none(r.get("realized_pnl")) or 0.0 for r in members]
        top = sorted(
            members,
            key=lambda r: abs(_float_or_none(r.get("realized_pnl")) or 0.0),
            reverse=True,
        )[:5]
        cohorts[bucket] = {
            "count": len(members),
            "total_realized_pnl": round(sum(pnls), 6) if members else 0.0,
            "avg_realized_return": _avg([_float_or_none(r.get("realized_return")) for r in members]),
            "avg_stop_distance_pct": _avg([_float_or_none(r.get("stop_distance_pct")) for r in members]),
            "avg_atr_pct": _avg([_float_or_none(r.get("entry_risk_atr_pct")) for r in members]),
            "avg_initial_position_pct": _avg([_float_or_none(r.get("initial_position_pct")) for r in members]),
            "top_tickers_by_abs_pnl": [
                {"ticker": r.get("ticker"), "realized_pnl": _float_or_none(r.get("realized_pnl"))}
                for r in top
            ],
        }
    return {"bucket_counts": bucket_counts, "cohorts": cohorts, "total_rows": len(rows)}


def _split_predicate(feature: str, operator: str, threshold: Any):
    def predicate(row: dict[str, Any]) -> bool | None:
        value = row.get(feature)
        if operator == "==":
            if value is None:
                return None
            return str(value).upper() == str(threshold).upper()
        num = _float_or_none(value)
        if num is None:
            return None
        if operator == ">=":
            return num >= threshold
        if operator == ">":
            return num > threshold
        if operator == "<":
            return num < threshold
        return None

    return predicate


_FIXED_SPLITS = [
    ("stop_distance_pct", ">=", 0.10),
    ("stop_distance_pct", ">=", 0.15),
    ("entry_risk_atr_pct", ">=", 0.06),
    ("initial_position_pct", ">=", 0.15),
    ("score", "<", 60),
    ("rank", ">", 3),
    ("setup_maturity_label", "==", "EARLY"),
]


def admission_rule_verdict(
    tier1_rows: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
    *,
    min_pnl_capture: float = 0.50,
    max_winner_collision: float = 0.25,
    min_hard_stop_sample: int = 5,
) -> dict[str, Any]:
    """Objective admission-rule research verdict from tier1 evidence only.

    Verdicts (no others permitted):
      - ``REPLAY_ONLY_RULE_CANDIDATE``: some entry-time split captures >= 50% of
        hard-stop loser PnL with winner collision strictly below 25% and a tier1
        sample of at least 5 hard-stop entries.
      - ``WEAK_DIAGNOSTIC_PATTERN``: a split captures meaningful hard-stop PnL but
        cannot clear the winner-collision bar (or the sample is too small).
      - ``NO_SEPARABLE_COHORT``: no entry-time split meaningfully captures the
        hard-stop cohort.
    """
    hard_stop_n = sum(1 for r in tier1_rows if r.get("outcome_bucket") == "hard_stop_loser")
    sample_ok = hard_stop_n >= min_hard_stop_sample

    qualifying = [
        d for d in diagnostics
        if d["hard_stop_pnl_capture_rate"] >= min_pnl_capture
        and d["winner_collision_rate"] < max_winner_collision
    ]
    pnl_only = [d for d in diagnostics if d["hard_stop_pnl_capture_rate"] >= min_pnl_capture]

    if qualifying and sample_ok:
        verdict = "REPLAY_ONLY_RULE_CANDIDATE"
        best = min(qualifying, key=lambda d: d["winner_collision_rate"])
    elif pnl_only:
        verdict = "WEAK_DIAGNOSTIC_PATTERN"
        best = min(pnl_only, key=lambda d: d["winner_collision_rate"])
    else:
        verdict = "NO_SEPARABLE_COHORT"
        best = None

    return {
        "verdict": verdict,
        "tier1_hard_stop_sample": hard_stop_n,
        "sample_sufficient": sample_ok,
        "thresholds": {
            "min_pnl_capture": min_pnl_capture,
            "max_winner_collision": max_winner_collision,
            "min_hard_stop_sample": min_hard_stop_sample,
        },
        "best_split": (
            {
                "feature": best["feature"],
                "operator": best["operator"],
                "threshold": best["threshold"],
                "hard_stop_pnl_capture_rate": best["hard_stop_pnl_capture_rate"],
                "winner_collision_rate": best["winner_collision_rate"],
            }
            if best
            else None
        ),
    }


def feature_split_diagnostics(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Evaluate fixed entry-time splits for hard-stop capture vs winner collision."""
    hard_stop_rows = [r for r in rows if r.get("outcome_bucket") == "hard_stop_loser"]
    winner_rows = [r for r in rows if r.get("outcome_bucket") == "winner"]
    total_hs_pnl = sum(_float_or_none(r.get("realized_pnl")) or 0.0 for r in hard_stop_rows)

    out: list[dict[str, Any]] = []
    for feature, operator, threshold in _FIXED_SPLITS:
        predicate = _split_predicate(feature, operator, threshold)
        inside = [r for r in rows if predicate(r) is True]
        unknown = [r for r in rows if predicate(r) is None]
        inside_hs = [r for r in inside if r.get("outcome_bucket") == "hard_stop_loser"]
        inside_win = [r for r in inside if r.get("outcome_bucket") == "winner"]
        inside_hs_pnl = sum(_float_or_none(r.get("realized_pnl")) or 0.0 for r in inside_hs)
        out.append(
            {
                "feature": feature,
                "operator": operator,
                "threshold": threshold,
                "hard_stop_capture_rate": round(len(inside_hs) / len(hard_stop_rows), 6) if hard_stop_rows else 0.0,
                "hard_stop_pnl_capture_rate": round(inside_hs_pnl / total_hs_pnl, 6) if total_hs_pnl else 0.0,
                "winner_collision_rate": round(len(inside_win) / len(winner_rows), 6) if winner_rows else 0.0,
                "net_pnl_inside": round(sum(_float_or_none(r.get("realized_pnl")) or 0.0 for r in inside), 6),
                "net_pnl_outside": round(
                    sum(
                        _float_or_none(r.get("realized_pnl")) or 0.0
                        for r in rows
                        if predicate(r) is False
                    ),
                    6,
                ),
                "inside_count": len(inside),
                "inside_hard_stop_count": len(inside_hs),
                "inside_winner_count": len(inside_win),
                "unknown_feature_count": len(unknown),
            }
        )
    return out
