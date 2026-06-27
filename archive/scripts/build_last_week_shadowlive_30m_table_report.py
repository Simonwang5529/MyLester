#!/usr/bin/env python3
from __future__ import annotations

import json
from collections import defaultdict, Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
SRC_REPORT = _ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest" / "last_week_shadowlive_30m_report.json"
SRC_SIGNALS = _ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest" / "last_week_shadowlive_30m_signals.json"
OUT_MD = _ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest" / "last_week_shadowlive_30m_table_report.md"


def main() -> None:
    report = json.loads(SRC_REPORT.read_text())
    rows: list[dict[str, Any]] = json.loads(SRC_SIGNALS.read_text())
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[str(row.get("trading_date") or "")].append(row)

    lines: list[str] = []
    lines.append("# Last Week Shadow Live 30m Table Report")
    lines.append("")
    lines.append(f"Window: {report['window']['start']} to {report['window']['end']}")
    lines.append(f"History source: {report['history_source']}")
    lines.append("")
    lines.append("## Daily Snapshot")
    lines.append("")
    lines.append("| Date | 30m rows | Blocked reason | Top names |")
    lines.append("|---|---:|---|---|")
    for day in sorted(by_day):
        day_rows = by_day[day]
        top_rows = sorted(day_rows, key=lambda r: int(r.get("rank") or 999999))[:5]
        top_names = ", ".join(f"{r.get('ticker')}({r.get('rank')})" for r in top_rows)
        reason = Counter(str(r.get("blocked_reason") or "NONE") for r in day_rows).most_common(1)[0][0]
        lines.append(f"| {day} | {len(day_rows)} | {reason} | {top_names} |")
    lines.append("")
    lines.append("## Blocked Reasons")
    lines.append("")
    reason_counter = Counter(str(r.get("blocked_reason") or "NONE") for r in rows)
    for reason, count in reason_counter.most_common():
        lines.append(f"- {reason}: {count}")
    lines.append("")
    lines.append("## Interpretation")
    lines.append("")
    lines.append("- The loop is running on Schwab market data now.")
    lines.append("- The main blocker is still executable-state qualification, not quote availability.")
    lines.append("- Use this table to see which names stayed near the top across the week and whether the same block reason repeated.")
    OUT_MD.write_text("\n".join(lines))
    print(str(OUT_MD))


if __name__ == "__main__":
    main()
