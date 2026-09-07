from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class AuditLedger:
    """Append-only, deterministic record: signal -> decision -> fill -> outcome."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def log(self, **fields: Any) -> None:
        self.rows.append(dict(fields))

    def to_jsonl(self, path: str | Path) -> None:
        Path(path).write_text(
            "".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in self.rows)
        )
