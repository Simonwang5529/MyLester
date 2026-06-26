from __future__ import annotations

from datetime import date

from mypeice.satellite.insider.ledger import append_ledger, read_ledger
from mypeice.satellite.insider.models import InsiderClusterEvent


def _event(event_id: str) -> InsiderClusterEvent:
    return InsiderClusterEvent(
        event_id=event_id,
        ticker="ABCD",
        cik="0000000001",
        cluster_asof_date=date(2026, 6, 12),
        latest_purchase_date=date(2026, 6, 3),
        n_insiders=3,
        insiders=["A", "B", "C"],
        roles=["director"],
        total_value_usd=225_000.0,
        cluster_value_bps_mcap=7.5,
        sector_etf="XLK",
        sector_source="gics",
        sector_unknown=False,
        entry_ref_price=None,
        source_accession=["a1", "b1", "c1"],
        source_timestamp="2026-06-12T20:01:00+00:00",
        capture_timestamp="2026-06-12T20:05:00+00:00",
    )


def _event_with_source_timestamp(event_id: str, source_timestamp: str) -> InsiderClusterEvent:
    base = _event(event_id)
    return InsiderClusterEvent(
        **{
            **base.__dict__,
            "source_timestamp": source_timestamp,
        }
    )


def test_append_ledger_is_idempotent_by_event_id(tmp_path) -> None:
    path = tmp_path / "event_ledger.jsonl"

    first = append_ledger(path, [_event("ABCD|2026-06-12|abc")])
    second = append_ledger(path, [_event("ABCD|2026-06-12|abc")])

    assert first.appended == 1
    assert second.appended == 0
    assert len(read_ledger(path)) == 1


def test_append_ledger_replaces_existing_event_when_fields_are_refined(tmp_path) -> None:
    path = tmp_path / "event_ledger.jsonl"
    event_id = "ABCD|2026-06-12|abc"

    append_ledger(path, [_event_with_source_timestamp(event_id, "2026-06-12T00:00:00+00:00")])
    result = append_ledger(
        path,
        [_event_with_source_timestamp(event_id, "2026-06-12T20:01:00+00:00")],
    )

    rows = read_ledger(path)
    assert result.appended == 0
    assert result.skipped == 1
    assert len(rows) == 1
    assert rows[0]["source_timestamp"] == "2026-06-12T20:01:00+00:00"


def _event_with_accessions(event_id: str, accessions: list[str]) -> InsiderClusterEvent:
    base = _event(event_id)
    return InsiderClusterEvent(
        **{
            **base.__dict__,
            "source_accession": accessions,
        }
    )


def test_append_ledger_merges_same_day_cluster_into_one_row(tmp_path) -> None:
    # A later run of the same as-of day can re-detect the same cluster with a
    # refined filing set (different accession_hash -> different event_id). The
    # cluster identity is (ticker, cluster_asof_date), so it must MERGE into a
    # single row, never produce a duplicate that would double-count toward the
    # promotion gate's effective_n.
    path = tmp_path / "event_ledger.jsonl"

    append_ledger(path, [_event_with_accessions("ABCD|2026-06-12|abc", ["a1", "b1", "c1"])])
    result = append_ledger(
        path,
        [_event_with_accessions("ABCD|2026-06-12|def", ["a1", "b1", "c1", "d1"])],
    )

    rows = read_ledger(path)
    assert len(rows) == 1
    assert result.appended == 0
    assert result.skipped == 1
    # collision is still surfaced for visibility, now marked as merged
    assert result.collisions == [
        {
            "ticker": "ABCD",
            "cluster_asof_date": "2026-06-12",
            "event_ids": ["ABCD|2026-06-12|abc", "ABCD|2026-06-12|def"],
            "resolution": "merged",
        }
    ]
    # surviving row keeps the refined event_id and the union of accessions
    assert rows[0]["event_id"] == "ABCD|2026-06-12|def"
    assert rows[0]["source_accession"] == ["a1", "b1", "c1", "d1"]
