from __future__ import annotations

import json
from datetime import date

import pytest

import scripts.run_insider_satellite as runner_module
from mypeice.satellite.insider.models import ClusterConfig, UniverseSnapshot
from scripts.run_insider_satellite import run_insider_satellite
from tests.test_insider_satellite_clusters import _cluster_purchases, _purchase


class FakePriceProvider:
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        return (day, {"ABCD": 100.0, "XLK": 200.0, "SPY": 500.0}[ticker])

    def close_after_trading_days(
        self,
        ticker: str,
        start_day: date,
        trading_days: int,
    ) -> tuple[date, float] | None:
        return None


def test_runner_writes_only_insider_satellite_artifacts(tmp_path) -> None:
    purchases = _cluster_purchases()
    metadata = {"ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)}

    status = run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=tmp_path / "runtime" / "insider_satellite",
        purchases=purchases,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )

    assert status["events_detected"] == 1
    assert (tmp_path / "runtime" / "insider_satellite" / "event_ledger.jsonl").exists()
    assert (tmp_path / "runtime" / "insider_satellite" / "base_rate_report.json").exists()
    assert (tmp_path / "runtime" / "insider_satellite" / "base_rate_report.md").exists()


def test_runner_requires_metadata_for_cluster_events(tmp_path) -> None:
    purchases = _cluster_purchases()

    status = run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=tmp_path / "runtime" / "insider_satellite",
        purchases=purchases,
        metadata=None,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )

    assert status["events_detected"] == 0
    assert status["events_appended"] == 0


def test_runner_builds_live_adapters_when_inputs_are_not_injected(tmp_path, monkeypatch) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite"
    purchases = _cluster_purchases()
    metadata = {"ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)}
    calls: list[str] = []

    monkeypatch.setattr(
        runner_module,
        "fetch_form4",
        lambda asof, user_agent: purchases,
    )
    monkeypatch.setattr(
        runner_module,
        "build_universe_metadata",
        lambda fetched, config: calls.append("metadata") or metadata,
    )
    monkeypatch.setattr(
        runner_module,
        "build_price_provider",
        lambda: calls.append("price") or FakePriceProvider(),
    )

    status = runner_module.run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        sec_user_agent="test@example.com",
        go_live_date=date(2026, 6, 12),
    )

    assert calls == ["metadata", "price"]
    assert status["events_detected"] == 1


def test_runner_detects_cluster_from_rolling_purchase_store(tmp_path) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite"
    metadata = {"ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)}

    day_one_status = run_insider_satellite(
        asof=date(2026, 6, 11),
        runtime_dir=runtime_dir,
        purchases=[
            _purchase(
                insider="A",
                transaction_date="2026-06-01",
                accepted_at="2026-06-10T20:01:00+00:00",
                accession="a1",
            ),
            _purchase(
                insider="B",
                transaction_date="2026-06-02",
                accepted_at="2026-06-11T20:01:00+00:00",
                accession="b1",
            ),
        ],
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 11),
    )

    day_two_status = run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        purchases=[
            _purchase(
                insider="C",
                transaction_date="2026-06-03",
                accepted_at="2026-06-12T20:01:00+00:00",
                accession="c1",
            )
        ],
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 11),
    )

    purchase_rows = [
        json.loads(line)
        for line in (runtime_dir / "purchase_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    event_rows = [
        json.loads(line)
        for line in (runtime_dir / "event_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert day_one_status["events_detected"] == 0
    assert day_two_status["events_detected"] == 1
    assert len(purchase_rows) == 3
    assert len(event_rows) == 1


def test_runner_accepts_custom_cluster_config_for_threshold_sensitivity(tmp_path) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite"
    metadata = {"ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)}
    purchases = [
        _purchase(
            insider="A",
            value=50_000.0,
            transaction_date="2026-06-01",
            accepted_at="2026-06-10T20:01:00+00:00",
            accession="a1",
        ),
        _purchase(
            insider="B",
            value=50_000.0,
            transaction_date="2026-06-02",
            accepted_at="2026-06-11T20:01:00+00:00",
            accession="b1",
        ),
        _purchase(
            insider="C",
            value=50_000.0,
            transaction_date="2026-06-03",
            accepted_at="2026-06-12T20:01:00+00:00",
            accession="c1",
        ),
    ]

    default_status = run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir / "default",
        purchases=purchases,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )
    relaxed_status = run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir / "relaxed",
        purchases=purchases,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
        cluster_config=ClusterConfig(min_cluster_value_usd=100_000.0),
    )

    assert default_status["events_detected"] == 0
    assert relaxed_status["events_detected"] == 1


def test_runner_dedupes_purchase_store_when_acceptance_timestamp_is_refined(tmp_path) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite"
    metadata = {"ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)}
    fallback_purchase = _purchase(
        insider="A",
        transaction_date="2026-06-01",
        accepted_at="2026-06-12T00:00:00+00:00",
        accession="a1",
        value=60_000.0,
    )
    refined_purchase = _purchase(
        insider="A",
        transaction_date="2026-06-01",
        accepted_at="2026-06-12T20:01:00+00:00",
        accession="a1",
        value=60_000.0,
    )

    run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        purchases=[fallback_purchase],
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )
    run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        purchases=[refined_purchase],
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )

    purchase_rows = [
        json.loads(line)
        for line in (runtime_dir / "purchase_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert len(purchase_rows) == 1
    assert purchase_rows[0]["accepted_at"] == "2026-06-12T20:01:00+00:00"


def test_runner_updates_existing_event_when_purchase_timestamp_is_refined(tmp_path) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite"
    metadata = {"ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)}

    fallback_purchases = [
        _purchase(
            insider="A",
            transaction_date="2026-06-01",
            accepted_at="2026-06-10T20:01:00+00:00",
            accession="a1",
        ),
        _purchase(
            insider="B",
            transaction_date="2026-06-02",
            accepted_at="2026-06-11T20:01:00+00:00",
            accession="b1",
        ),
        _purchase(
            insider="C",
            transaction_date="2026-06-03",
            accepted_at="2026-06-12T00:00:00+00:00",
            accession="c1",
        ),
    ]
    refined_purchases = [
        _purchase(
            insider="C",
            transaction_date="2026-06-03",
            accepted_at="2026-06-12T20:01:00+00:00",
            accession="c1",
        )
    ]

    run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        purchases=fallback_purchases,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )
    run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        purchases=refined_purchases,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        go_live_date=date(2026, 6, 12),
    )

    event_rows = [
        json.loads(line)
        for line in (runtime_dir / "event_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert len(event_rows) == 1
    assert event_rows[0]["source_timestamp"] == "2026-06-12T20:01:00+00:00"


def test_runner_blocks_historical_asof_before_go_live_date(tmp_path, monkeypatch) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite"
    called = False

    def _unexpected_fetch(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("fetch_form4 should not be called")

    monkeypatch.setattr(runner_module, "fetch_form4", _unexpected_fetch)

    with pytest.raises(ValueError, match="go_live_date"):
        runner_module.run_insider_satellite(
            asof=date(2026, 6, 12),
            runtime_dir=runtime_dir,
            sec_user_agent="test@example.com",
            go_live_date=date(2026, 6, 13),
        )

    assert called is False
    assert (runtime_dir / "capture_state.json").exists()
    assert not (runtime_dir / "purchase_ledger.jsonl").exists()
    assert not (runtime_dir / "event_ledger.jsonl").exists()
