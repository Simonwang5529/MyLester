from __future__ import annotations

import pathlib
import tempfile

from mypeice.agents.investment.earnings_sympathy_mapper import EarningsSympathyMapper
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore


def test_avgo_earnings_maps_to_industry_candidates() -> None:
    mapper = EarningsSympathyMapper()

    result = mapper.map_earnings_event(
        "avgo",
        event_text="AI custom silicon, networking, and hyperscaler guidance accelerated.",
    )

    tickers = [item["ticker"] for item in result["sympathy_candidates"]]
    assert result["source_ticker"] == "AVGO"
    assert "not an automatic buy" in result["principle"]
    assert "MRVL" in tickers
    assert "ANET" in tickers
    assert "CRDO" in tickers
    assert "NVDA" in tickers
    assert "ai_custom_silicon" in result["industry_signal"]["themes"]
    assert "networking" in result["industry_signal"]["themes"]


def test_source_ticker_is_marked_as_signal_not_forced_trade() -> None:
    mapper = EarningsSympathyMapper()

    result = mapper.map_earnings_event("AVGO")
    source = result["sympathy_candidates"][0]

    assert source["ticker"] == "AVGO"
    assert source["relationship"] == "source_event_ticker"
    assert "open-price confirmation" in result["source_trade_warning"]
    assert source["portfolio_role"] == "active_profit"
    assert source["objective"] == "near_term_profit"
    assert source["invalidators"]


def test_existing_portfolio_exposure_is_flagged() -> None:
    mapper = EarningsSympathyMapper()

    result = mapper.map_earnings_event("AVGO", portfolio_tickers=["nvda", "qqq"])

    candidates = {item["ticker"]: item for item in result["sympathy_candidates"]}
    assert candidates["NVDA"]["existing_exposure"] is True
    assert candidates["MRVL"]["existing_exposure"] is False


def test_sympathy_watchlist_prioritizes_peers_before_source() -> None:
    mapper = EarningsSympathyMapper()

    watchlist = mapper.sympathy_watchlist_for("AVGO")

    assert watchlist[0] != "AVGO"
    assert "MRVL" in watchlist[:4]
    assert "ANET" in watchlist[:5]
    assert watchlist == list(dict.fromkeys(watchlist))


def test_map_earnings_event_persists_sympathy_edges_when_store_provided() -> None:
    mapper = EarningsSympathyMapper()
    tmp = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    wm = WorldModelStore(store=InvestmentStore(db_path=tmp))

    mapper.map_earnings_event("AVGO", wm_store=wm, as_of="2026-06-03")

    edges = wm.get_sympathy_edges("AVGO", as_of="2026-06-03")
    affected = {edge["affected_ticker"] for edge in edges}
    assert "MRVL" in affected
    assert "CRDO" in affected
