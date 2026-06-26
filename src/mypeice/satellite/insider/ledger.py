from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from mypeice.satellite.insider.models import InsiderClusterEvent


@dataclass(frozen=True)
class LedgerAppendResult:
    appended: int
    skipped: int
    collisions: list[dict[str, object]] = field(default_factory=list)


def read_ledger(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []

    rows: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def append_ledger(path: Path, events: list[InsiderClusterEvent]) -> LedgerAppendResult:
    path.parent.mkdir(parents=True, exist_ok=True)

    existing = read_ledger(path)
    event_id_sequence = [str(row["event_id"]) for row in existing]
    rows_by_id = {str(row["event_id"]): row for row in existing}
    # A cluster's identity is (ticker, cluster_asof_date); the event_id carries
    # an accession_hash that can change when a re-run re-detects the same cluster
    # with a refined filing set. Key dedup on identity so one cluster maps to one
    # row and can never double-count toward the promotion gate's effective_n.
    key_to_event_id: dict[tuple[str, str], str] = {
        (str(row["ticker"]), str(row["cluster_asof_date"])): str(row["event_id"])
        for row in existing
    }

    skipped = 0
    appended = 0
    collisions: list[dict[str, object]] = []

    for event in events:
        payload = event.to_json_dict()
        key = (event.ticker, event.cluster_asof_date.isoformat())

        # Exact event_id match: same identity, refined fields -> replace in place.
        if event.event_id in rows_by_id:
            rows_by_id[event.event_id] = payload
            key_to_event_id[key] = event.event_id
            skipped += 1
            continue

        previous = key_to_event_id.get(key)
        if previous is not None:
            # Same cluster, different event_id -> merge into the existing row,
            # taking the union of accessions defensively and adopting the refined
            # event_id at the original position.
            previous_row = rows_by_id.pop(previous)
            merged_accessions = sorted(
                set(previous_row.get("source_accession") or [])
                | set(payload.get("source_accession") or [])
            )
            payload["source_accession"] = merged_accessions
            event_id_sequence[event_id_sequence.index(previous)] = event.event_id
            rows_by_id[event.event_id] = payload
            key_to_event_id[key] = event.event_id
            collisions.append(
                {
                    "ticker": event.ticker,
                    "cluster_asof_date": event.cluster_asof_date.isoformat(),
                    "event_ids": [previous, event.event_id],
                    "resolution": "merged",
                }
            )
            skipped += 1
            continue

        rows_by_id[event.event_id] = payload
        event_id_sequence.append(event.event_id)
        key_to_event_id[key] = event.event_id
        appended += 1

    if appended or skipped:
        ledger_rows = [rows_by_id[event_id] for event_id in event_id_sequence]
        path.write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in ledger_rows),
            encoding="utf-8",
        )

    return LedgerAppendResult(appended=appended, skipped=skipped, collisions=collisions)
