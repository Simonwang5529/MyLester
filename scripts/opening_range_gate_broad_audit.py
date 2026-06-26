#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENTRY_GATE = _ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest" / "last_week_shadowlive_30m_entry_gate_audit.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_hit(row: dict[str, Any], allowed_states: set[str]) -> bool:
    return (
        float(row.get("score") or 0.0) >= 58
        and bool(row.get("vwap_ok"))
        and bool(row.get("quote_fresh"))
        and str(row.get("entry_state") or "").upper() in allowed_states
        and not bool(row.get("confirmed_entry_window"))
    )


def _by_reason(rows: list[dict[str, Any]]) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for row in rows:
        reasons = [x.strip() for x in str(row.get("why_not_confirmed") or "").split(";") if x.strip()]
        for reason in reasons:
            counter[reason] += 1
    return dict(counter.most_common())


def _rows_for_reason(rows: list[dict[str, Any]], needle: str) -> list[dict[str, Any]]:
    return [row for row in rows if needle in str(row.get("why_not_confirmed") or "")]


def _augment(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        opening_high = float(row.get("opening_range_high") or 0.0) if row.get("opening_range_high") is not None else None
        latest_price = float(row.get("entry_price") or 0.0) if row.get("entry_price") is not None else None
        latest_minus = None if latest_price is None or opening_high is None else round(latest_price - opening_high, 4)
        latest_pct = None if latest_price is None or opening_high in (None, 0) else round((latest_price / opening_high - 1.0) * 100.0, 4)
        out.append(
            {
                "ticker": row.get("ticker"),
                "decision_time": row.get("decision_time"),
                "session_open_time": row.get("session_open_time"),
                "opening_range_start": row.get("opening_range_start"),
                "opening_range_end": row.get("opening_range_end"),
                "opening_range_high": row.get("opening_range_high"),
                "opening_range_low": row.get("opening_range_low"),
                "latest_price": latest_price,
                "latest_price_minus_or_high": latest_minus,
                "latest_price_vs_or_high_pct": latest_pct,
                "bars_used_for_opening_range_count": row.get("bars_used_for_opening_range_count"),
                "whether_opening_range_window_is_complete": row.get("opening_range_window_is_complete") or row.get("whether_opening_range_window_is_complete"),
                "timezone used for bar filtering": row.get("timezone_used_for_bar_filtering"),
                "whether_premarket_or_afterhours_bars_were_included": row.get("whether_premarket_or_afterhours_bars_were_included"),
                "why_not_confirmed": row.get("why_not_confirmed"),
                "entry_state": row.get("entry_state"),
                "score": row.get("score"),
            }
        )
    return out


def run(entry_gate_path: Path, out_dir: Path) -> dict[str, Any]:
    report = _load(entry_gate_path)
    rows = report.get("rows", [])
    strict = [row for row in rows if _is_hit(row, {"CONFIRMED", "STRONG"}) and "opening_range_not_broken" in str(row.get("why_not_confirmed") or "")]
    constructive = [row for row in rows if _is_hit(row, {"CONFIRMED", "STRONG", "CONSTRUCTIVE"}) and "opening_range_not_broken" in str(row.get("why_not_confirmed") or "")]
    any_opening = _rows_for_reason(rows, "opening_range_not_broken")
    any_failed = [row for row in rows if not bool(row.get("confirmed_entry_window")) and str(row.get("why_not_confirmed") or "")]

    summary = {
        "generated_at": report.get("generated_at"),
        "source": str(entry_gate_path),
        "strict": {
            "count": len(strict),
            "top_reasons": _by_reason(strict),
            "rows": _augment(strict),
        },
        "constructive": {
            "count": len(constructive),
            "top_reasons": _by_reason(constructive),
            "rows": _augment(constructive),
        },
        "opening_range_related": {
            "count": len(any_opening),
            "top_reasons": _by_reason(any_opening),
            "rows": _augment(any_opening),
        },
        "all_failed_non_confirmed": {
            "count": len(any_failed),
            "top_reasons": _by_reason(any_failed),
        },
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "opening_range_gate_broad_audit.json").write_text(json.dumps(summary, indent=2))
    lines = [
        "# Opening Range Gate Broad Audit",
        "",
        f"- source: `{entry_gate_path}`",
        "",
        "| variant | count |",
        "|---|---:|",
        f"| strict | {summary['strict']['count']} |",
        f"| constructive | {summary['constructive']['count']} |",
        f"| opening_range_related | {summary['opening_range_related']['count']} |",
        f"| all_failed_non_confirmed | {summary['all_failed_non_confirmed']['count']} |",
        "",
        "## Top Reasons",
        "",
    ]
    for label in ("strict", "constructive", "opening_range_related", "all_failed_non_confirmed"):
        lines.append(f"### {label}")
        for reason, count in summary[label]["top_reasons"].items():
            lines.append(f"- `{reason}`: {count}")
        lines.append("")
    (out_dir / "opening_range_gate_broad_audit.md").write_text("\n".join(lines))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run broad opening range gate audit.")
    parser.add_argument("--entry-gate", default=str(DEFAULT_ENTRY_GATE))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args()
    report = run(Path(args.entry_gate).expanduser().resolve(), Path(args.out_dir).expanduser().resolve())
    print(json.dumps({
        "strict": report["strict"]["count"],
        "constructive": report["constructive"]["count"],
        "opening_range_related": report["opening_range_related"]["count"],
    }, indent=2))


if __name__ == "__main__":
    main()
