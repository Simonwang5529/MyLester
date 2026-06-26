from __future__ import annotations

import time

from mypeice.agents.investment.emotion_hunter import (
    EmotionHunterAgent,
    EmotionInputs,
    SECTOR_EMOTION_UNIVERSE,
    _authority_catalyst_score,
    _category,
    _emotion_score,
    _extract_tickers,
    _is_crowded,
    _opportunity_stage,
    _sector_for_ticker,
)


class FakeEmotionHunter(EmotionHunterAgent):
    def __init__(self) -> None:
        super().__init__(
            fixed_universe=["TSLA", "PLTR", "CRDO"],
            llm_enabled=False,
            include_broad_universe=False,
        )

    def discover_candidates(self, *, max_symbols: int = 12) -> list[str]:
        return ["HOOD", "XYZ"]

    def _collect_inputs(self, ticker: str) -> EmotionInputs:
        rows = {
            "TSLA": EmotionInputs(
                ticker="TSLA",
                social_growth_pct=180,
                social_growth_score=95,
                news_growth_score=80,
                news_24h_count=8,
                news_7d_avg_count=2,
                search_trend_score=20,
                premarket_volume_ratio=3.0,
                volume_score=60,
                price_momentum_score=65,
                change_pct=3,
                return_30d_pct=18,
                return_60d_pct=35,
                distance_to_52w_high_pct=12,
                rsi_14=62,
            ),
            "PLTR": EmotionInputs(
                ticker="PLTR",
                social_growth_pct=80,
                social_growth_score=67,
                news_growth_score=60,
                news_24h_count=3,
                news_7d_avg_count=2,
                search_trend_score=15,
                premarket_volume_ratio=2.0,
                volume_score=35,
                price_momentum_score=58,
                change_pct=2,
                return_30d_pct=10,
                return_60d_pct=15,
                distance_to_52w_high_pct=20,
                rsi_14=55,
            ),
            "CRDO": EmotionInputs(
                ticker="CRDO",
                social_growth_pct=300,
                social_growth_score=100,
                news_growth_score=90,
                news_24h_count=12,
                news_7d_avg_count=2,
                search_trend_score=25,
                premarket_volume_ratio=4.0,
                volume_score=80,
                price_momentum_score=95,
                change_pct=9,
                return_30d_pct=90,
                return_60d_pct=120,
                distance_to_52w_high_pct=1.5,
                rsi_14=84,
            ),
            "HOOD": EmotionInputs(
                ticker="HOOD",
                social_growth_pct=150,
                social_growth_score=90,
                news_growth_score=75,
                news_24h_count=7,
                news_7d_avg_count=2,
                search_trend_score=18,
                premarket_volume_ratio=2.5,
                volume_score=55,
                price_momentum_score=60,
                change_pct=2,
                return_30d_pct=15,
                return_60d_pct=25,
                distance_to_52w_high_pct=18,
                rsi_14=58,
            ),
        }
        return rows.get(ticker, rows["PLTR"])


class SlowEmotionHunter(EmotionHunterAgent):
    def __init__(self) -> None:
        super().__init__(
            fixed_universe=["FAST", "SLOW"],
            llm_enabled=False,
            include_broad_universe=False,
        )

    def discover_candidates(self, *, max_symbols: int = 12) -> list[str]:
        return []

    def evaluate_ticker(self, ticker: str, as_of: str) -> dict:
        if ticker == "SLOW":
            time.sleep(0.3)
        return {
            "ticker": ticker,
            "as_of": as_of,
            "emotion_score": 72.0,
            "raw_emotion_score": 72.0,
            "category": "B",
            "opportunity_stage": "Early",
            "crowded_trade": False,
            "trade_action": "watch_only",
            "action_reason": f"{ticker} test watch-only candidate.",
            "inputs": {},
            "why": f"{ticker} test candidate.",
        }


class NoActionEmotionHunter(EmotionHunterAgent):
    def __init__(self) -> None:
        super().__init__(
            fixed_universe=["AAA", "BBB", "CCC"],
            llm_enabled=False,
            include_broad_universe=False,
        )

    def discover_candidates(self, *, max_symbols: int = 12) -> list[str]:
        return []

    def _collect_inputs(self, ticker: str) -> EmotionInputs:
        return EmotionInputs(
            ticker=ticker,
            social_growth_pct=20,
            social_growth_score=43,
            news_growth_score=40,
            news_24h_count=1,
            news_7d_avg_count=1,
            search_trend_score=0,
            premarket_volume_ratio=1.1,
            volume_score=3,
            price_momentum_score=35,
            change_pct=-1,
            return_30d_pct=4,
            return_60d_pct=8,
            distance_to_52w_high_pct=30,
            rsi_14=45,
        )


class MarvellAuthorityHunter(EmotionHunterAgent):
    def __init__(self) -> None:
        super().__init__(fixed_universe=[], llm_enabled=False)

    def discover_candidates(self, *, max_symbols: int = 12) -> list[str]:
        return ["MRVL", "ABC"]

    def _collect_inputs(self, ticker: str) -> EmotionInputs:
        if ticker == "MRVL":
            return EmotionInputs(
                ticker="MRVL",
                social_growth_pct=25,
                social_growth_score=45,
                news_growth_score=95,
                news_24h_count=9,
                news_7d_avg_count=1,
                search_trend_score=20,
                premarket_volume_ratio=4.5,
                volume_score=88,
                price_momentum_score=96,
                change_pct=18,
                return_30d_pct=32,
                return_60d_pct=45,
                distance_to_52w_high_pct=4,
                rsi_14=69,
                recent_headlines=[
                    "Marvell shares surge after Nvidia CEO Jensen Huang calls it next trillion-dollar company"
                ],
                authority_catalyst_score=100,
                catalyst_labels=["kingmaker_endorsement", "nvidia_ecosystem"],
            )
        return EmotionInputs(
            ticker=ticker,
            social_growth_pct=10,
            social_growth_score=39,
            news_growth_score=35,
            news_24h_count=1,
            news_7d_avg_count=1,
            search_trend_score=0,
            premarket_volume_ratio=1.0,
            volume_score=0,
            price_momentum_score=45,
            change_pct=0,
            return_30d_pct=0,
            return_60d_pct=0,
            distance_to_52w_high_pct=30,
            rsi_14=45,
        )


def test_emotion_score_formula_weights_inputs() -> None:
    inputs = EmotionInputs(
        ticker="TEST",
        social_growth_pct=100,
        social_growth_score=80,
        news_growth_score=60,
        news_24h_count=5,
        news_7d_avg_count=2,
        search_trend_score=0,
        premarket_volume_ratio=2,
        volume_score=50,
        price_momentum_score=40,
        change_pct=1,
        return_30d_pct=10,
        return_60d_pct=20,
        distance_to_52w_high_pct=10,
        rsi_14=50,
    )
    assert _emotion_score(inputs) == 63


def test_authority_catalyst_adds_score_for_jensen_nvidia_headline() -> None:
    catalyst = _authority_catalyst_score([
        "Marvell surges after Nvidia CEO Jensen Huang calls it next trillion-dollar company"
    ])
    assert catalyst["score"] == 100
    assert "kingmaker_endorsement" in catalyst["labels"]
    assert "nvidia_ecosystem" in catalyst["labels"]


def test_extract_tickers_maps_company_aliases_for_mover_headlines() -> None:
    assert "MRVL" in _extract_tickers(
        "Marvell Technology surges after Nvidia CEO highlights AI infrastructure role"
    )
    assert "VKTX" in _extract_tickers(
        "Viking Therapeutics surges premarket after trial data"
    )


def test_broad_universe_spans_multiple_emotion_sectors() -> None:
    agent = EmotionHunterAgent(llm_enabled=False, max_scan_universe=48)
    broad = agent._broad_universe()  # noqa: SLF001
    represented = {_sector_for_ticker(ticker) for ticker in broad[:48]}
    assert set(SECTOR_EMOTION_UNIVERSE) <= represented
    assert broad.index("VKTX") < 48
    assert broad.index("MARA") < 48
    assert broad.index("RKLB") < 48
    assert broad.index("OKLO") < 48


def test_crowded_filter_detects_late_stage_trade() -> None:
    inputs = EmotionInputs(
        ticker="HOT",
        social_growth_pct=200,
        social_growth_score=95,
        news_growth_score=90,
        news_24h_count=10,
        news_7d_avg_count=1,
        search_trend_score=0,
        premarket_volume_ratio=4,
        volume_score=80,
        price_momentum_score=90,
        change_pct=8,
        return_30d_pct=60,
        return_60d_pct=100,
        distance_to_52w_high_pct=2,
        rsi_14=82,
    )
    assert _is_crowded(inputs) is True
    assert _opportunity_stage(inputs, 85, crowded=True) == "Exhaustion"


def test_hunter_ignores_portfolio_and_outputs_required_keys() -> None:
    result = FakeEmotionHunter().run(as_of="2026-06-03")
    assert set(result) >= {
        "top_10_emotion_candidates",
        "best_3_opportunities",
        "crowded_trades",
        "emotion_leaderboard",
        "opening_risk_level",
        "scan_completed_count",
        "scan_requested_count",
        "timed_out_tickers",
        "actionable_candidates",
        "final_recommendation",
    }
    tickers = [row["ticker"] for row in result["emotion_leaderboard"]]
    assert "HOOD" in tickers
    assert len(result["best_3_opportunities"]) == 3
    assert result["best_3_opportunities"][0]["ticker"] in {"TSLA", "HOOD"}
    assert result["final_recommendation"]["action"] == "stand_down"
    assert result["final_recommendation"]["candidate_tickers"] == [
        row["ticker"] for row in result["best_3_opportunities"]
    ]
    assert any(row["ticker"] == "CRDO" for row in result["crowded_trades"])


def test_hunter_always_returns_three_ranked_candidates_even_when_standing_down() -> None:
    result = NoActionEmotionHunter().run(as_of="2026-06-03")
    assert len(result["best_3_opportunities"]) == 3
    assert result["actionable_candidates"] == []
    assert result["final_recommendation"]["action"] == "stand_down"
    assert set(result["final_recommendation"]["candidate_tickers"]) == {"AAA", "BBB", "CCC"}
    assert all(row["trade_action"] == "stand_down" for row in result["best_3_opportunities"])


def test_authority_catalyst_candidate_is_ranked_even_without_fixed_watchlist() -> None:
    result = MarvellAuthorityHunter().run(as_of="2026-06-03")
    assert result["best_3_opportunities"][0]["ticker"] == "MRVL"
    mrvl = result["best_3_opportunities"][0]
    assert mrvl["emotion_score"] >= 85
    assert mrvl["opportunity_stage"] == "Expansion"
    assert "kingmaker_endorsement" in mrvl["inputs"]["catalyst_labels"]


def test_llm_reasoning_can_upgrade_guarded_candidate(monkeypatch) -> None:
    def fake_call(system: str, user: str, max_tokens: int = 512) -> str:
        return """
        {
          "candidates": [
            {
              "ticker": "TSLA",
              "trade_decision": "trade_candidate",
              "llm_read": "Fresh emotion is forming without crowding.",
              "decision_reason": "B-score is acceptable because stage is Early and evidence is accelerating."
            },
            {
              "ticker": "CRDO",
              "trade_decision": "trade_candidate",
              "llm_read": "Too popular but still moving.",
              "decision_reason": "Should be blocked by crowded guardrail."
            }
          ]
        }
        """

    monkeypatch.setattr(
        "mypeice.agents.investment.emotion_hunter.call_llm",
        fake_call,
    )
    agent = FakeEmotionHunter()
    agent.llm_enabled = True
    result = agent.run(as_of="2026-06-03")

    by_ticker = {row["ticker"]: row for row in result["best_3_opportunities"]}
    assert by_ticker["TSLA"]["trade_action"] == "trade_candidate"
    assert by_ticker["TSLA"]["max_risk_dollars"] == 250
    assert by_ticker["CRDO"]["trade_action"] == "stand_down"
    assert result["final_recommendation"]["action"] == "probe_only"
    assert result["final_recommendation"]["candidate_tickers"] == ["TSLA"]


def test_hunter_returns_partial_results_when_one_ticker_exceeds_deadline() -> None:
    result = SlowEmotionHunter().run(as_of="2026-06-03", deadline_seconds=0.05)
    tickers = [row["ticker"] for row in result["emotion_leaderboard"]]
    assert "FAST" in tickers
    assert "SLOW" in result["timed_out_tickers"]
    assert result["scan_completed_count"] == 1
    assert result["scan_requested_count"] == 2


def test_category_thresholds() -> None:
    assert _category(86) == "A"
    assert _category(70) == "B"
    assert _category(69.9) == "C"
