from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .paper_execution_simulator import ShadowPositionLedger


def load_position_ledger(path: str | Path) -> ShadowPositionLedger:
    source = Path(path)
    if not source.exists():
        return ShadowPositionLedger.empty()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return ShadowPositionLedger.empty()
    positions = payload.get("open_positions", payload)
    if not isinstance(positions, dict):
        return ShadowPositionLedger.empty()
    opened_dates = {
        (str(row[0]), str(row[1]).upper())
        for row in payload.get("opened_dates", [])
        if isinstance(row, (list, tuple)) and len(row) == 2
    }
    closed_dates = {
        (str(row[0]), str(row[1]).upper())
        for row in payload.get("closed_dates", [])
        if isinstance(row, (list, tuple)) and len(row) == 2
    }
    trade_keys = {
        tuple(str(part) for part in row)
        for row in payload.get("trade_keys", [])
        if isinstance(row, (list, tuple)) and len(row) == 6
    }
    judgment_keys = {
        tuple(str(part) for part in row)
        for row in payload.get("judgment_keys", [])
        if isinstance(row, (list, tuple)) and len(row) == 4
    }
    return ShadowPositionLedger.from_positions(
        positions,
        opened_dates=opened_dates or None,
        closed_dates=closed_dates or None,
        trade_keys=trade_keys or None,
        judgment_keys=judgment_keys or None,
    )


def save_position_ledger(path: str | Path, ledger: ShadowPositionLedger) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "open_positions": ledger.open_positions,
                "opened_dates": [list(row) for row in sorted(ledger.opened_dates)],
                "closed_dates": [list(row) for row in sorted(ledger.closed_dates)],
                "trade_keys": [list(row) for row in sorted(ledger.trade_keys)],
                "judgment_keys": [list(row) for row in sorted(ledger.judgment_keys)],
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
