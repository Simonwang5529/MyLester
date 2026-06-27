from __future__ import annotations

from mypeice.agents.investment.candidate_universe_builder import CandidateUniverseBuilder
from mypeice.agents.investment.opportunity_evidence import CandidateSeed


def _builder() -> CandidateUniverseBuilder:
    return CandidateUniverseBuilder()


def test_holdings_appear_in_universe() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA", "QQQ"],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    tickers = {s.ticker for s in seeds}
    assert "NVDA" in tickers
    assert "QQQ" in tickers


def test_radar_tickers_appear_in_universe() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=["AMPG", "ASTS"],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    tickers = {s.ticker for s in seeds}
    assert "AMPG" in tickers
    assert "ASTS" in tickers


def test_world_model_tickers_appear_in_universe() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=["CRDO", "ALAB"],
        sympathy_tickers=[],
    )
    tickers = {s.ticker for s in seeds}
    assert "CRDO" in tickers


def test_duplicate_tickers_are_deduplicated() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=["NVDA"],
        radar_tickers=["NVDA"],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    nvda_seeds = [s for s in seeds if s.ticker == "NVDA"]
    assert len(nvda_seeds) == 1


def test_deduplicated_ticker_carries_all_source_metadata() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=["NVDA"],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    nvda = next(s for s in seeds if s.ticker == "NVDA")
    source_names = {src.source for src in nvda.sources}
    assert "holdings" in source_names
    assert "watchlist" in source_names


def test_every_seed_has_source_metadata() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=["AMPG"],
        radar_tickers=["ASTS"],
        world_model_tickers=["CRDO"],
        sympathy_tickers=["MRVL"],
    )
    for seed in seeds:
        assert len(seed.sources) > 0, f"{seed.ticker} has no sources"


def test_unknown_ticker_not_in_any_fixed_list_can_enter_via_radar() -> None:
    """A ticker outside all fixed lists can enter the scorecard when evidence is strong."""
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=["NEWT"],   # not in any sleeve or known list
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    assert any(s.ticker == "NEWT" for s in seeds)


def test_obscure_breakout_source_can_add_unknown_small_name() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
        obscure_breakout_tickers=["SMLL"],
    )
    seed = next(s for s in seeds if s.ticker == "SMLL")
    assert {src.source for src in seed.sources} == {"obscure_breakout"}


def test_market_mover_and_dynamic_core_sources_are_preserved() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
        dynamic_core_tickers=["META"],
        market_mover_tickers=["META"],
    )
    meta = next(s for s in seeds if s.ticker == "META")
    assert {"dynamic_core", "market_mover"} <= {src.source for src in meta.sources}


def test_dynamic_universe_source_can_add_emotion_name() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
        dynamic_universe_tickers=["MRVL"],
    )

    mrvl = next(s for s in seeds if s.ticker == "MRVL")
    assert {src.source for src in mrvl.sources} == {"dynamic_universe"}
    assert mrvl.sources[0].reason == "emotion dynamic universe bridge"


def test_empty_inputs_returns_empty_list() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    assert seeds == []


def test_result_type_is_list_of_candidate_seeds() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    assert all(isinstance(s, CandidateSeed) for s in seeds)
