from __future__ import annotations
import csv
import io
import json
from datetime import date
from pathlib import Path
from typing import Any


def format_metrics_table(metrics_list: list[dict[str, Any]]) -> str:
    header = (
        f"{'Strategy':<35} {'Ann%':>7} {'MaxDD%':>7} {'Sharpe':>7} "
        f"{'Calmar':>7} {'Exp%':>6} {'Pass':>5}"
    )
    sep = "-" * len(header)
    rows = [header, sep]
    for m in metrics_list:
        rows.append(
            f"{m.get('strategy',''):<35} "
            f"{m.get('annualized_return_pct', 0):>7.1f} "
            f"{m.get('max_drawdown_pct', 0):>7.1f} "
            f"{m.get('sharpe_like', 0):>7.3f} "
            f"{m.get('calmar', 0):>7.3f} "
            f"{m.get('exposure_ratio', 0) * 100:>6.1f} "
            f"{'PASS' if m.get('passes_all') else 'FAIL':>5}"
        )
    return "\n".join(rows)


def write_performance_summary(
    metrics_list: list[dict[str, Any]],
    output_path: Path,
    generated_date: str | None = None,
) -> None:
    payload = {
        "generated": generated_date or date.today().isoformat(),
        "strategies": metrics_list,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, default=str))


def write_shadow_csv(rows: list[dict[str, Any]], output_path: Path) -> None:
    if not rows:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    keys = list(rows[0].keys())
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    output_path.write_text(buf.getvalue())


def write_exposure_log_csv(exposure_log: list[dict], output_path: Path) -> None:
    if not exposure_log:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    keys = [
        "date",
        "strategy_id",
        "decision_exposure",
        "executed_exposure",
        "exposure_for_return",
        "timing_mode",
        "reason",
        "risk_state",
        "rebalance",
        "exposure",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(exposure_log)
    output_path.write_text(buf.getvalue())
