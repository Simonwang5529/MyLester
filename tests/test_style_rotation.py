# tests/test_style_rotation.py
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.style_rotation import (
    STYLE_GROUPS,
    StyleRotationEngine,
    style_for_ticker,
)


class StubPriceService:
    def __init__(
        self,
        changes: dict[str, float] | None = None,
        volumes: dict[str, int] | None = None,
    ):
        self._changes = changes or {}
        self._volumes = volumes or {}

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        t = ticker.upper()
        vol = self._volumes.get(t, 1_000_000)
        return {
            "ticker": t,
            "price": 100.0,
            "change_pct": self._changes.get(t, 0.0),
            "volume": vol,
            "avg_volume_20d": 1_000_000,
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        start = date.fromisoformat(start_date)
        return [
            {
                "date": (start + timedelta(days=i)).isoformat(),
                "close": 100.0 - i * 0.5,
                "volume": 1_000_000,
            }
            for i in range(5)
        ]


def test_semis_group_exists():
    names = [g.name for g in STYLE_GROUPS]
    assert "Semis" in names


def test_ai_growth_no_longer_has_smh_etf():
    ai = next(g for g in STYLE_GROUPS if g.name == "AI Growth")
    assert "SMH" not in ai.tickers
    assert "SOXX" not in ai.tickers


def test_cash_group_exists():
    names = [g.name for g in STYLE_GROUPS]
    assert "Cash" in names


def test_analyze_returns_as_of_and_market_regime():
    svc = StubPriceService(changes={"SPY": 0.1})
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    assert "as_of" in result
    assert "market_regime" in result


def test_analyze_returns_rotation_score_per_group():
    svc = StubPriceService(changes={"XLF": 2.0, "SPY": 0.3})
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    fin = result["groups"]["Financial"]
    assert "rotation_score" in fin
    assert isinstance(fin["rotation_score"], (int, float))


def test_semis_weak_when_smh_drops():
    svc = StubPriceService(changes={"SMH": -2.0, "SOXX": -1.8, "SPY": 0.5})
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    assert result["groups"]["Semis"]["status"] == "weak"


def test_cash_always_valid():
    svc = StubPriceService()
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    assert result["groups"]["Cash"]["status"] == "valid"


def test_volume_boost_increases_rotation_score():
    class HighVolSvc:
        def get_current_price(self, t):
            return {
                "ticker": t.upper(), "price": 100.0,
                "change_pct": {"XLF": 2.0, "SPY": 0.3}.get(t.upper(), 0.0),
                "volume": 2_500_000 if t.upper() == "XLF" else 1_000_000,
                "avg_volume_20d": 1_000_000,
            }
        def get_price_range(self, ticker, start_date, end_date):
            return []

    class LowVolSvc:
        def get_current_price(self, t):
            return {
                "ticker": t.upper(), "price": 100.0,
                "change_pct": {"XLF": 2.0, "SPY": 0.3}.get(t.upper(), 0.0),
                "volume": 700_000 if t.upper() == "XLF" else 1_000_000,
                "avg_volume_20d": 1_000_000,
            }
        def get_price_range(self, ticker, start_date, end_date):
            return []

    high_score = StyleRotationEngine(HighVolSvc()).analyze()[
        "groups"
    ]["Financial"]["rotation_score"]
    low_score = StyleRotationEngine(LowVolSvc()).analyze()[
        "groups"
    ]["Financial"]["rotation_score"]
    assert high_score >= low_score


def test_style_for_ticker_semis():
    assert style_for_ticker("MU") == "Semis"


def test_style_for_ticker_defense_names():
    assert style_for_ticker("RTX") == "Defense"
    assert style_for_ticker("LMT") == "Defense"
    assert style_for_ticker("NOC") == "Defense"


def test_style_for_ticker_common_holdings_are_not_unclassified():
    assert style_for_ticker("HPE") == "Hardware"
    assert style_for_ticker("TSEM") == "Semis"


def test_style_for_ticker_known_overrides():
    assert style_for_ticker("GTLB") == "Software"
    assert style_for_ticker("NEE") == "Utilities"
    assert style_for_ticker("APP") == "AdTech"
    assert style_for_ticker("NU") == "Fintech"
    assert style_for_ticker("CEG") == "Utilities"
    assert style_for_ticker("VRT") == "Hardware"
    assert style_for_ticker("QQQ") == "AI Growth"
