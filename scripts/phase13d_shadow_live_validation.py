#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

DEFAULT_RUNTIME_DIR = _ROOT / "runtime" / "shadow_live" / "phase13"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "phase13d_shadow_live_validation"
FROZEN_COMPONENTS = (
    "Flow",
    "Recovery",
    "Momentum",
    "RS",
    "Risk Protocol",
    "Execution Protocol",
    "Universe",
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 13D 30-day shadow-live validation reports.")
    parser.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args()
    report = write_phase13d_outputs(Path(args.runtime_dir), output_dir=Path(args.output_dir))
    print(json.dumps({"final_verdict": report["final_verdict"], "output_dir": str(args.output_dir)}, indent=2))


def write_phase13d_outputs(runtime_dir: Path, *, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    signals = _read_jsonl(runtime_dir / "shadow_signal_ledger.jsonl")
    trades = _read_jsonl(runtime_dir / "shadow_paper_trades.jsonl")
    outcomes = _latest_by_key(
        _read_jsonl(runtime_dir / "shadow_forward_outcomes.jsonl"),
        key_fields=("paper_trade_id", "signal_ledger_id", "ticker"),
    )
    joined = _join_trades_and_outcomes(trades, outcomes)
    daily = _daily_summary(signals, trades, outcomes)
    weekly = _weekly_summary(signals, joined)
    rank_rows = [
        {"rank_bucket": row.pop("bucket"), **row}
        for row in _bucket_rows(joined, "rank_bucket", ("RANK1", "RANK2", "RANK3"))
    ]
    regime_rows = _bucket_rows(joined, "market_regime", ("Risk On", "Risk Off"))
    add_rows = _bucket_rows(
        joined,
        "add_allowed_bucket",
        ("ADD_ALLOWED", "NON_ADD_ACTIONABLE"),
    )
    execution_rows = _execution_decay_rows(joined)
    audits = _audits(weekly, rank_rows, regime_rows, add_rows, execution_rows)
    final_verdict = _final_verdict(joined, audits)
    report = {
        "phase": "Phase 13D",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "objective": "30-Day Shadow Live Validation",
        "engine_freeze": {
            "status": "ENGINE_FREEZE_30D",
            "allowed_change": "Bug Fix",
            "forbidden_change": [
                "new_factor",
                "new_rule",
                "new_tier",
                "new_filter",
                "new_engine",
                "new_strategy",
            ],
            "frozen_components": list(FROZEN_COMPONENTS),
            "cadence_minutes": 15,
        },
        "daily_summary": daily,
        "weekly_summary": weekly,
        "audits": audits,
        "final_verdict": final_verdict,
    }
    _write_json(output_dir / "phase13d_shadow_live_report.json", report)
    _write_markdown(output_dir / "phase13d_weekly_report.md", report, rank_rows, regime_rows, add_rows)
    _write_csv(output_dir / "phase13d_rank_calibration.csv", rank_rows)
    _write_csv(output_dir / "phase13d_regime_split.csv", regime_rows)
    _write_csv(output_dir / "phase13d_add_allowed_audit.csv", add_rows)
    _write_csv(output_dir / "phase13d_execution_decay.csv", execution_rows)
    return report


def _daily_summary(
    signals: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
) -> dict[str, Any]:
    open_trade_count = sum(1 for row in trades if row.get("side", "BUY") == "BUY")
    closed_trade_count = sum(1 for row in trades if row.get("side") == "SELL")
    daily_pnl = sum(_num(row.get("realized_pnl")) or 0.0 for row in trades)
    return {
        "signals_generated": len(signals),
        "top3_count": sum(1 for row in signals if _rank_bucket(row) in {"RANK1", "RANK2", "RANK3"}),
        "actionable_small_trade_count": sum(
            1 for row in signals if row.get("signal_state") == "ACTIONABLE_SMALL_TRADE"
        ),
        "add_allowed_count": sum(1 for row in signals if bool(row.get("add_allowed"))),
        "paper_trades_opened": open_trade_count,
        "paper_trades_closed": closed_trade_count,
        "open_positions": max(0, open_trade_count - closed_trade_count),
        "forward_1d_matured": sum(1 for row in outcomes if row.get("forward_1d_state") == "REALIZED"),
        "forward_3d_matured": sum(1 for row in outcomes if row.get("forward_3d_state") == "REALIZED"),
        "daily_pnl": round(daily_pnl, 6),
    }


def _weekly_summary(signals: list[dict[str, Any]], joined: list[dict[str, Any]]) -> dict[str, Any]:
    actionable = [row for row in signals if row.get("signal_state") == "ACTIONABLE_SMALL_TRADE"]
    add_allowed = [row for row in signals if bool(row.get("add_allowed"))]
    return {
        "actionable_count": len(actionable),
        "add_allowed_count": len(add_allowed),
        **_metrics(joined),
    }


def _bucket_rows(
    rows: list[dict[str, Any]],
    field: str,
    buckets: tuple[str, ...],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for bucket in buckets:
        subset = [row for row in rows if str(row.get(field) or "") == bucket]
        result.append({"bucket": bucket, **_metrics(subset)})
    return result


def _execution_decay_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        f1 = _num(row.get("forward_1d_return"))
        f3 = _num(row.get("forward_3d_return"))
        result.append(
            {
                "paper_trade_id": row.get("paper_trade_id"),
                "ticker": row.get("ticker"),
                "rank_bucket": row.get("rank_bucket"),
                "replay_forward_1d_alpha": row.get("replay_forward_1d_alpha"),
                "shadow_forward_1d_alpha": f1,
                "replay_forward_3d_alpha": row.get("replay_forward_3d_alpha"),
                "shadow_forward_3d_alpha": f3,
                "t_plus_1_decay": _diff(f1, row.get("replay_forward_1d_alpha")),
                "t_plus_3_decay": _diff(f3, row.get("replay_forward_3d_alpha")),
                "entry_price": row.get("simulated_fill_price"),
                "fill_price_source": row.get("fill_price_source"),
                "slippage_bps": row.get("slippage_bps"),
            }
        )
    return result


def _audits(
    weekly: dict[str, Any],
    rank_rows: list[dict[str, Any]],
    regime_rows: list[dict[str, Any]],
    add_rows: list[dict[str, Any]],
    execution_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    actionable_ready = (weekly.get("forward_1d_matured") or 0) > 0 and (weekly.get("forward_3d_matured") or 0) > 0
    actionable_pass = actionable_ready and _gt(weekly.get("forward_1d_alpha"), 0) and _gt(weekly.get("forward_3d_alpha"), 0)
    add = _row_by_bucket(add_rows, "ADD_ALLOWED")
    non_add = _row_by_bucket(add_rows, "NON_ADD_ACTIONABLE")
    add_ready = (add.get("forward_3d_matured") or 0) > 0 and (non_add.get("forward_3d_matured") or 0) > 0
    rank = {row.get("rank_bucket") or row.get("bucket"): row for row in rank_rows}
    rank_ready = all((rank.get(bucket, {}).get("forward_3d_matured") or 0) > 0 for bucket in ("RANK1", "RANK2", "RANK3"))
    rank_pass = (
        rank_ready
        and
        _gt(rank.get("RANK1", {}).get("forward_3d_alpha"), rank.get("RANK2", {}).get("forward_3d_alpha"))
        and _gt(rank.get("RANK2", {}).get("forward_3d_alpha"), rank.get("RANK3", {}).get("forward_3d_alpha"))
    )
    return {
        "actionable": {
            "status": "PASS" if actionable_pass else "FAIL" if actionable_ready else "SAMPLE_LIMITED",
            "forward_1d_alpha": weekly.get("forward_1d_alpha"),
            "forward_3d_alpha": weekly.get("forward_3d_alpha"),
        },
        "add_allowed": {
            "status": (
                "PASS"
                if add_ready and _gt(add.get("forward_3d_alpha"), non_add.get("forward_3d_alpha"))
                else "FAIL" if add_ready else "SAMPLE_LIMITED"
            ),
            "add_allowed_3d_alpha": add.get("forward_3d_alpha"),
            "non_add_3d_alpha": non_add.get("forward_3d_alpha"),
        },
        "rank_calibration": {
            "status": "PASS" if rank_pass else "FAIL" if rank_ready else "SAMPLE_LIMITED",
            "rank1_3d_alpha": rank.get("RANK1", {}).get("forward_3d_alpha"),
            "rank2_3d_alpha": rank.get("RANK2", {}).get("forward_3d_alpha"),
            "rank3_3d_alpha": rank.get("RANK3", {}).get("forward_3d_alpha"),
        },
        "regime_split": {
            "status": "OBSERVE" if any((row.get("count") or 0) for row in regime_rows) else "SAMPLE_LIMITED",
            "rows": regime_rows,
        },
        "execution_reality": {
            "status": "OBSERVE" if execution_rows else "SAMPLE_LIMITED",
            "execution_decay_rows": len(execution_rows),
        },
    }


def _final_verdict(rows: list[dict[str, Any]], audits: dict[str, Any]) -> str:
    matured = [row for row in rows if row.get("forward_3d_state") == "REALIZED"]
    if len(matured) < 20:
        return "SHADOW_LIVE_SAMPLE_LIMITED"
    pass_count = sum(1 for row in audits.values() if row.get("status") == "PASS")
    if pass_count >= 3:
        return "SHADOW_LIVE_PASS"
    if pass_count >= 1:
        return "SHADOW_LIVE_PARTIAL"
    return "SHADOW_LIVE_FAIL"


def _join_trades_and_outcomes(
    trades: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_trade = {row.get("paper_trade_id"): row for row in outcomes if row.get("paper_trade_id")}
    by_signal = {row.get("signal_ledger_id"): row for row in outcomes if row.get("signal_ledger_id")}
    joined: list[dict[str, Any]] = []
    for trade in trades:
        outcome = by_trade.get(trade.get("paper_trade_id")) or by_signal.get(trade.get("signal_ledger_id")) or {}
        row = {**trade, **outcome}
        row["rank_bucket"] = _rank_bucket(row)
        row["market_regime"] = row.get("market_regime") or row.get("risk_regime") or "Unknown"
        row["add_allowed_bucket"] = "ADD_ALLOWED" if row.get("add_allowed") else "NON_ADD_ACTIONABLE"
        joined.append(row)
    return joined


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f1 = [_num(row.get("forward_1d_return")) for row in rows if row.get("forward_1d_state") == "REALIZED"]
    f3 = [_num(row.get("forward_3d_return")) for row in rows if row.get("forward_3d_state") == "REALIZED"]
    mae = [_num(row.get("mae_3d")) for row in rows if _num(row.get("mae_3d")) is not None]
    mfe = [_num(row.get("mfe_3d")) for row in rows if _num(row.get("mfe_3d")) is not None]
    f1v = [v for v in f1 if v is not None]
    f3v = [v for v in f3 if v is not None]
    return {
        "count": len(rows),
        "forward_1d_matured": len(f1v),
        "forward_3d_matured": len(f3v),
        "forward_1d_alpha": _mean(f1v),
        "forward_3d_alpha": _mean(f3v),
        "hit_rate_1d": _hit_rate(f1v),
        "hit_rate_3d": _hit_rate(f3v),
        "mae": _mean([v for v in mae if v is not None]),
        "mfe": _mean([v for v in mfe if v is not None]),
    }


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def _latest_by_key(rows: list[dict[str, Any]], *, key_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    seen: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = tuple(row.get(field) for field in key_fields)
        seen[key] = row
    return list(seen.values())


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_markdown(
    path: Path,
    report: dict[str, Any],
    rank_rows: list[dict[str, Any]],
    regime_rows: list[dict[str, Any]],
    add_rows: list[dict[str, Any]],
) -> None:
    weekly = report["weekly_summary"]
    lines = [
        "# Phase 13D Weekly Shadow Report",
        "",
        f"- Verdict: `{report['final_verdict']}`",
        f"- Engine freeze: `{report['engine_freeze']['status']}`",
        f"- ACTIONABLE count: `{weekly.get('actionable_count')}`",
        f"- ADD_ALLOWED count: `{weekly.get('add_allowed_count')}`",
        f"- 1D alpha: `{weekly.get('forward_1d_alpha')}`",
        f"- 3D alpha: `{weekly.get('forward_3d_alpha')}`",
        f"- Hit rate: `{weekly.get('hit_rate_3d')}`",
        f"- MAE: `{weekly.get('mae')}`",
        f"- MFE: `{weekly.get('mfe')}`",
        "",
        "## Rank Split",
        _markdown_table(rank_rows),
        "",
        "## Regime Split",
        _markdown_table(regime_rows),
        "",
        "## ADD_ALLOWED",
        _markdown_table(add_rows),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _markdown_table(rows: list[dict[str, Any]]) -> str:
    bucket_key = "rank_bucket" if rows and "rank_bucket" in rows[0] else "bucket"
    columns = [bucket_key, "count", "forward_1d_alpha", "forward_3d_alpha", "hit_rate_3d", "mae", "mfe"]
    output = ["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    for row in rows:
        output.append("| " + " | ".join(str(row.get(column, "")) for column in columns) + " |")
    return "\n".join(output)


def _rank_bucket(row: dict[str, Any]) -> str:
    existing = row.get("rank_bucket")
    if existing:
        return str(existing)
    rank = _num(row.get("rank"))
    if rank in {1.0, 2.0, 3.0}:
        return f"RANK{int(rank)}"
    return "OUTSIDE_TOP3"


def _row_by_bucket(rows: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    return next((row for row in rows if row.get("bucket") == bucket), {})


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0) / len(values), 6) if values else None


def _gt(left: Any, right: Any) -> bool:
    left_num = _num(left)
    right_num = _num(right)
    return left_num is not None and right_num is not None and left_num > right_num


def _diff(left: Any, right: Any) -> float | None:
    left_num = _num(left)
    right_num = _num(right)
    if left_num is None or right_num is None:
        return None
    return round(left_num - right_num, 6)


if __name__ == "__main__":
    main()
