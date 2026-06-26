from __future__ import annotations

import json
import pathlib
import tempfile

from fastapi.testclient import TestClient

from mypeice.agents.investment.macro_event_engine import MacroEventEngine, MacroEventStore
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.api import main


def _engine() -> tuple[MacroEventEngine, MacroEventStore]:
    tmp = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(tmp) / "macro.db")
    store = MacroEventStore(store=base)
    return MacroEventEngine(store=store), store


FORBIDDEN_SIGNAL_FIELDS = {
    "buy_signal",
    "sell_signal",
    "ranking_score_adjustment",
    "position_sizing_adjustment",
    "macro_regime_score",
    "sector_rotation_score",
    "risk_on_probability",
    "risk_off_probability",
}


def test_interpret_cpi_hotter_than_expected_stores_event_without_trade_signals() -> None:
    engine, _ = _engine()

    result = engine.interpret_release(
        event_type="CPI",
        actual_value=3.4,
        consensus_value=3.2,
        previous_value=3.1,
        released_at="2026-06-09T08:30:00Z",
    )

    assert result["event_type"] == "CPI"
    assert result["surprise"] == 0.2
    assert result["classification"] == "hotter_than_expected"
    assert set(result["historical_mapping"]) == {"QQQ", "NVDA", "XLE", "XLU", "XLF"}
    assert result["engine_stage"] == "event_research_only"
    assert result["risk_layer_eligible"] is False
    assert result["confidence_estimate"]["event_count"] == 0
    assert FORBIDDEN_SIGNAL_FIELDS.isdisjoint(result)


def test_inline_release_stays_neutral_with_small_surprise() -> None:
    engine, _ = _engine()

    result = engine.interpret_release(
        event_type="PPI",
        actual_value=2.31,
        consensus_value=2.30,
        previous_value=2.2,
        released_at="2026-06-09T08:30:00Z",
    )

    assert result["classification"] == "inline"
    assert result["risk_layer_eligible"] is False
    assert FORBIDDEN_SIGNAL_FIELDS.isdisjoint(result)


def test_historical_reaction_mapping_updates_future_scores() -> None:
    engine, store = _engine()
    first = engine.interpret_release(
        event_type="NFP",
        actual_value=160_000,
        consensus_value=190_000,
        previous_value=185_000,
        released_at="2026-06-05T08:30:00Z",
    )
    store.record_market_reaction(
        event_id=first["event_id"],
        ticker="QQQ",
        horizon="5d",
        return_pct=2.4,
        benchmark_return_pct=0.0,
    )
    store.record_market_reaction(
        event_id=first["event_id"],
        ticker="NVDA",
        horizon="5d",
        return_pct=3.1,
        benchmark_return_pct=0.0,
    )

    second = engine.interpret_release(
        event_type="NFP",
        actual_value=150_000,
        consensus_value=180_000,
        previous_value=160_000,
        released_at="2026-07-02T08:30:00Z",
    )

    assert second["classification"] == "cooler_than_expected"
    assert second["historical_mapping"]["QQQ"]["sample_count"] == 1
    assert second["historical_mapping"]["QQQ"]["avg_return_pct"] == 2.4
    assert second["historical_mapping"]["NVDA"]["avg_return_pct"] == 3.1
    assert second["confidence_estimate"]["event_count"] == 1
    assert second["confidence_estimate"]["confidence"] < 0.25
    assert second["risk_layer_eligible"] is False


def test_reinterpreting_same_release_excludes_its_own_reaction_history() -> None:
    engine, store = _engine()
    first = engine.interpret_release(
        event_type="CPI",
        actual_value=3.8,
        consensus_value=3.7,
        previous_value=3.3,
        released_at="2026-05-12T08:30:00-04:00",
    )
    store.record_market_reaction(
        event_id=first["event_id"],
        ticker="QQQ",
        horizon="5d",
        return_pct=4.2,
    )

    rerun = engine.interpret_release(
        event_type="CPI",
        actual_value=3.8,
        consensus_value=3.7,
        previous_value=3.3,
        released_at="2026-05-12T08:30:00-04:00",
    )

    assert rerun["event_id"] == first["event_id"]
    assert rerun["historical_mapping"]["QQQ"]["sample_count"] == 0
    assert rerun["historical_mapping"]["QQQ"]["source"] == "insufficient_history"


def test_records_required_market_reaction_horizons() -> None:
    engine, store = _engine()
    result = engine.interpret_release(
        event_type="FOMC",
        actual_value=5.25,
        consensus_value=5.25,
        previous_value=5.25,
        released_at="2026-06-17T14:00:00Z",
    )

    engine.record_market_reactions(
        event_id=result["event_id"],
        reactions={
            "QQQ": {
                "5m": 0.1,
                "30m": 0.3,
                "1d": 0.6,
                "5d": 1.2,
            }
        },
    )

    rows = store.market_reactions(event_id=result["event_id"])
    assert [row["horizon"] for row in rows] == ["5m", "30m", "1d", "5d"]
    assert rows[-1]["ticker"] == "QQQ"
    assert rows[-1]["return_pct"] == 1.2


def test_macro_event_api_interprets_and_records_reactions(monkeypatch) -> None:
    engine, store = _engine()
    monkeypatch.setattr(main, "macro_event_engine", engine)
    client = TestClient(main.app)

    response = client.post(
        "/investment/macro-events/interpret",
        json={
            "event_type": "CPI",
            "actual_value": 3.4,
            "consensus_value": 3.2,
            "previous_value": 3.1,
            "released_at": "2026-06-09T08:30:00Z",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["classification"] == "hotter_than_expected"
    assert payload["risk_layer_eligible"] is False
    assert FORBIDDEN_SIGNAL_FIELDS.isdisjoint(payload)

    reaction_response = client.post(
        f"/investment/macro-events/{payload['event_id']}/reactions",
        json={"reactions": {"QQQ": {"5m": -0.2, "30m": -0.6, "1d": -1.1, "5d": -1.8}}},
    )

    assert reaction_response.status_code == 200
    assert reaction_response.json()["saved"] == 4
    assert len(store.market_reactions(event_id=payload["event_id"])) == 4


def test_risk_layer_gate_requires_100_events_and_validation_tests() -> None:
    engine, store = _engine()
    event = engine.interpret_release(
        event_type="CPI",
        actual_value=3.4,
        consensus_value=3.2,
        previous_value=3.1,
        released_at="2026-06-09T08:30:00Z",
    )

    locked = store.risk_layer_gate()

    assert locked["eligible"] is False
    assert locked["event_count"] == 1
    assert locked["requirements"]["min_event_count"] == 100
    assert locked["requirements"]["event_shuffle_test"] is False
    assert locked["requirements"]["event_placebo_test"] is False
    assert locked["requirements"]["regime_segmentation_test"] is False
    assert locked["forbidden_until_unlocked"] == sorted(FORBIDDEN_SIGNAL_FIELDS)
    assert event["risk_layer_gate"]["eligible"] is False


def test_saved_event_raw_json_has_no_forbidden_signal_fields() -> None:
    engine, store = _engine()
    event = engine.interpret_release(
        event_type="CPI",
        actual_value=3.4,
        consensus_value=3.2,
        previous_value=3.1,
        released_at="2026-06-09T08:30:00Z",
    )

    with store.store.connect() as conn:
        row = conn.execute(
            "SELECT raw_json FROM macro_events WHERE event_id = ?",
            (event["event_id"],),
        ).fetchone()

    assert row is not None
    raw = json.loads(row["raw_json"])
    assert _forbidden_keys(raw) == set()


def _forbidden_keys(value: object) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_SIGNAL_FIELDS:
                found.add(key)
            found.update(_forbidden_keys(child))
    elif isinstance(value, list):
        for child in value:
            found.update(_forbidden_keys(child))
    return found
