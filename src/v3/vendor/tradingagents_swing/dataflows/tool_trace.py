"""Per-run trace of live tool fetches (news/social) for audit.

Committee review defect 9: tool outputs only exist transiently in
``state["messages"]`` and are wiped by Msg Clear, so what the News Catalyst /
Positioning analysts actually read was unauditable. Every live fetch records
itself here; ``TradingAgentsGraph._log_state`` writes the buffer next to
``full_states_log_{date}.json`` as ``tool_trace_{date}.json``.

ponytail: module-level buffer — committee runs are sequential (adhoc is
single-slot, the lane iterates tickers one at a time); switch to
thread-local if runs ever parallelize.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_trace: list[dict[str, Any]] = []


def reset() -> None:
    """Drop any leftovers (e.g. from a crashed prior run)."""
    _trace.clear()


def record(tool: str, args: dict[str, Any], result: Any) -> None:
    _trace.append(
        {
            "tool": tool,
            "args": args,
            "result": str(result),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
    )


def write(directory: Path, trade_date) -> Path | None:
    """Write and clear the buffer; None when no live fetch happened."""
    trace = list(_trace)
    _trace.clear()
    if not trace:
        return None
    path = Path(directory) / f"tool_trace_{trade_date}.json"
    path.write_text(
        json.dumps(trace, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return path
