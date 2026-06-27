# tests/test_event_interpreter.py
from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock
import pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.event_interpreter import (
    EventInterpreter,
    _derive_money_type,
    _derive_time_horizon,
    _derive_mechanism,
    _derive_invalidators,
    _derive_event_family,
    _derive_event_subtype,
    _derive_materiality_tier,
    _derive_market_channel,
)


def _interp() -> tuple[EventInterpreter, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm_store = WorldModelStore(store=base)
    mock_collector = MagicMock()
    mock_collector.collect_all.return_value = [
        {"ticker": "NVDA", "title": "NVDA beats Q2 estimates",
         "published_at": "2026-06-03T09:00:00Z", "source": "Reuters",
         "collection_source": "ticker_rss"},
        {"ticker": "AAPL", "title": "Apple antitrust ruling looms",
         "published_at": "2026-06-03T08:00:00Z", "source": "WSJ",
         "collection_source": "theme_rss", "sector_theme": "regulation"},
    ]
    interp = EventInterpreter(wm_store=wm_store, event_collector=mock_collector)
    return interp, wm_store


# ── pure derivation helpers ─────────────────────────────────────────────────

def test_derive_money_type_earnings() -> None:
    assert _derive_money_type("earnings") == "institutional"

def test_derive_money_type_insider() -> None:
    assert _derive_money_type("insider_trade") == "smart_money"

def test_derive_money_type_short_pressure() -> None:
    assert _derive_money_type("short_pressure") == "retail"

def test_derive_money_type_general() -> None:
    assert _derive_money_type("general_news") == "unknown"

def test_derive_time_horizon_earnings() -> None:
    assert _derive_time_horizon("earnings") == "1-2d"

def test_derive_time_horizon_regulation() -> None:
    assert _derive_time_horizon("regulation") == "1-3m"

def test_derive_time_horizon_macro_rates() -> None:
    assert _derive_time_horizon("macro_rates") == "1-2w"

def test_derive_mechanism_earnings_bullish() -> None:
    assert _derive_mechanism("earnings", "bullish") == "gap_up"

def test_derive_mechanism_earnings_bearish() -> None:
    assert _derive_mechanism("earnings", "bearish") == "gap_down"

def test_derive_mechanism_analyst_bullish() -> None:
    assert _derive_mechanism("analyst_rating", "bullish") == "drift_up"

def test_derive_invalidators_earnings_bullish() -> None:
    inv = _derive_invalidators("earnings", "bullish")
    assert isinstance(inv, list)
    assert len(inv) >= 1
    assert any("hold" in i.lower() or "fail" in i.lower() for i in inv)

def test_derive_invalidators_general() -> None:
    inv = _derive_invalidators("general_news", "neutral")
    assert isinstance(inv, list)
    assert len(inv) >= 1


# ── integration ─────────────────────────────────────────────────────────────

def test_collect_and_interpret_saves_events() -> None:
    interp, wm_store = _interp()
    result = interp.collect_and_interpret(as_of="2026-06-03")
    assert result["events_found"] >= 1
    assert result["events_saved"] >= 1
    assert isinstance(result["event_ids"], list)


def test_collect_and_interpret_events_in_db() -> None:
    interp, wm_store = _interp()
    interp.collect_and_interpret(as_of="2026-06-03")
    events = wm_store.get_events_for_date("2026-06-03")
    assert len(events) >= 1
    ev = events[0]
    assert ev["event_type"] in (
        "earnings", "analyst_price_target", "analyst_rating", "sec_filing",
        "insider_trade", "macro_rates", "macro_inflation", "macro_jobs",
        "regulation", "product_launch", "competition", "supply_chain",
        "litigation", "valuation", "short_pressure", "general_news",
    )
    assert ev["money_type"] in ("institutional", "smart_money", "retail", "corp", "unknown")
    assert ev["time_horizon"] in ("intraday", "1-2d", "1-2w", "1-3m")
    assert isinstance(ev["invalidators"], list)


def test_collect_and_interpret_is_idempotent() -> None:
    interp, wm_store = _interp()
    r1 = interp.collect_and_interpret(as_of="2026-06-03")
    r2 = interp.collect_and_interpret(as_of="2026-06-03")
    events = wm_store.get_events_for_date("2026-06-03")
    # DB rows should equal first run's unique saves
    assert len(events) == r1["events_saved"]
    # Second run should save 0 new events (all duplicates)
    assert r2["events_saved"] == 0


# ── ontology derivation helpers ─────────────────────────────────────────────


def test_derive_event_family_earnings() -> None:
    assert _derive_event_family("earnings") == "corporate"

def test_derive_event_family_macro_rates() -> None:
    assert _derive_event_family("macro_rates") == "macro"

def test_derive_event_family_analyst_rating() -> None:
    assert _derive_event_family("analyst_rating") == "analyst"

def test_derive_event_family_regulation() -> None:
    assert _derive_event_family("regulation") == "regulatory"

def test_derive_event_subtype_earnings_bullish() -> None:
    assert _derive_event_subtype("earnings", "bullish") == "earnings.beat_and_raise"

def test_derive_event_subtype_earnings_bearish() -> None:
    assert _derive_event_subtype("earnings", "bearish") == "earnings.miss_or_cut"

def test_derive_event_subtype_analyst_rating_bullish() -> None:
    assert _derive_event_subtype("analyst_rating", "bullish") == "analyst.rating_upgrade"

def test_derive_materiality_tier_earnings() -> None:
    assert _derive_materiality_tier("earnings") == "tier1"

def test_derive_materiality_tier_analyst_rating() -> None:
    assert _derive_materiality_tier("analyst_rating") == "tier2"

def test_derive_materiality_tier_general_news() -> None:
    assert _derive_materiality_tier("general_news") == "tier3"

def test_derive_market_channel_earnings() -> None:
    assert _derive_market_channel("earnings") == "price"

def test_derive_market_channel_insider_trade() -> None:
    assert _derive_market_channel("insider_trade") == "flow"

def test_collect_and_interpret_events_have_ontology_fields() -> None:
    interp, wm_store = _interp()
    interp.collect_and_interpret(as_of="2026-06-03")
    events = wm_store.get_events_for_date("2026-06-03")
    assert len(events) >= 1
    ev = events[0]
    assert ev["event_family"] in ("corporate", "analyst", "macro", "regulatory", "technical")
    assert ev["materiality_tier"] in ("tier1", "tier2", "tier3")
    assert ev["market_channel"] in ("price", "flow", "options", "volume")
    assert ev["event_subtype"] != ""


def test_derive_event_subtype_unknown_falls_back() -> None:
    assert _derive_event_subtype("general_news", "bullish") == "general_news.bullish"


def test_derive_event_family_unknown_falls_back() -> None:
    assert _derive_event_family("nonexistent_type") == "corporate"
