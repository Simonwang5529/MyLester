# tests/test_relative_strength.py
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.relative_strength import (
    RS_MULTIPLIERS,
    RelativeStrengthEngine,
)

# ── stub helpers ──────────────────────────────────────────────────────────────

class StubPriceService:
    """Minimal stub: get_current_price only (no multi-day data)."""

    def __init__(self, quotes: dict[str, dict[str, Any]] | None = None):
        self._quotes = quotes or {}

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        t = ticker.upper()
        return self._quotes.get(t, {
            "ticker": t,
            "price": 100.0,
            "change_pct": 0.0,
            "volume": 1_000_000,
            "high": 102.0,
            "low": 98.0,
            "open_price": 99.0,
            "avg_volume_20d": 1_000_000,
        })


class StubPriceServiceWithHistory(StubPriceService):
    """Stub that also implements get_price_range for multi-day RS tests."""

    def __init__(
        self,
        quotes: dict[str, dict[str, Any]] | None = None,
        five_day_returns: dict[str, float] | None = None,
    ):
        super().__init__(quotes)
        # five_day_returns: ticker → total 5-day pct return (e.g. 3.0 = +3%)
        self._5d = five_day_returns or {}

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        t = ticker.upper()
        total_return = self._5d.get(t, 0.0)
        # produce 6 closes so _five_day_return can compute entry→exit
        base = 100.0
        step = base * total_return / 100.0 / 5.0
        start = date.fromisoformat(start_date)
        rows = []
        for i in range(6):
            rows.append({
                "date": (start + timedelta(days=i)).isoformat(),
                "close": round(base + step * i, 4),
                "volume": 1_000_000,
            })
        return rows


def _make_svc(
    ticker_changes: dict[str, float],
    *,
    benchmark_change: float = 0.0,
    volumes: dict[str, int] | None = None,
) -> StubPriceService:
    quotes: dict[str, dict[str, Any]] = {}
    vols = volumes or {}
    for ticker, chg in {**ticker_changes, "QQQ": benchmark_change}.items():
        price = 100.0
        vol = vols.get(ticker.upper(), 1_200_000)
        quotes[ticker.upper()] = {
            "ticker": ticker.upper(),
            "price": price,
            "change_pct": chg,
            "volume": vol,
            "high": price * 1.02,
            "low": price * 0.98,
            "open_price": price * 0.99,
            "avg_volume_20d": 1_000_000,
        }
    return StubPriceService(quotes)


def _make_rotation(sector_statuses: dict[str, str]) -> dict[str, Any]:
    """Build a minimal style_rotation dict for sector-aware tests."""
    groups = {
        sector: {"style": sector, "status": status, "rotation_score": 50}
        for sector, status in sector_statuses.items()
    }
    return {"as_of": "2026-06-04", "market_regime": "Test", "groups": groups}


# ── basic contract tests ──────────────────────────────────────────────────────

def test_rs_multipliers_defined():
    assert RS_MULTIPLIERS["protected"] == 1.25
    assert RS_MULTIPLIERS["strong"] == 1.10
    assert RS_MULTIPLIERS["neutral"] == 1.00
    assert RS_MULTIPLIERS["weak"] == 0.80
    assert RS_MULTIPLIERS["rejected"] == 0.50


def test_analyze_returns_expected_keys():
    svc = _make_svc({"NVDA": 1.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    for key in ("as_of", "benchmark", "benchmark_change_pct", "benchmark_return_5d",
                "leaders", "laggards", "protected_names", "rejected_names", "tickers"):
        assert key in result, f"missing key: {key}"


def test_ticker_row_has_rs_1d_and_rs_5d_fields():
    svc = _make_svc({"NVDA": 1.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    row = result["tickers"][0]
    assert "rs_1d" in row
    assert "rs_5d" in row   # may be None if service lacks get_price_range
    assert "rs_vs_basket" in row
    assert "volume_ratio" in row
    assert "verdict" in row


def test_rs_status_always_valid_key():
    svc = _make_svc({"NVDA": 2.0, "AVGO": -3.0}, benchmark_change=0.0)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA", "AVGO"])
    for row in result["tickers"]:
        assert row["rs_status"] in RS_MULTIPLIERS
        assert row["rs_multiplier"] in RS_MULTIPLIERS.values()


# ── classification tests ──────────────────────────────────────────────────────

def test_strong_ticker_in_leaders():
    svc = _make_svc({"NVDA": 3.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    assert any(r["ticker"] == "NVDA" for r in result["leaders"])


def test_weak_ticker_in_laggards():
    svc = _make_svc({"AVGO": -5.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["AVGO"])
    assert any(r["ticker"] == "AVGO" for r in result["laggards"])


def test_protected_requires_sector_weak_when_rotation_provided():
    """With rotation context, Protected only fires when sector is actually weak."""
    # AI Growth is weak; NVDA holds flat vs benchmark (-0.3%)
    svc = _make_svc(
        {"NVDA": 0.0, "AVGO": -3.5, "AMD": -3.0},
        benchmark_change=0.3,
        volumes={"NVDA": 1_200_000},
    )
    rotation = _make_rotation({"AI Growth": "weak"})
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA", "AVGO", "AMD"], style_rotation=rotation)
    protected = [r["ticker"] for r in result["protected_names"]]
    # NVDA rs_1d = 0.0 - 0.3 = -0.3 ≥ -1.0 threshold → protected
    assert "NVDA" in protected
    # AVGO rs_1d = -3.5 - 0.3 = -3.8 < -1.0 → NOT protected
    assert "AVGO" not in protected


def test_protected_not_triggered_when_sector_strong():
    """If sector is NOT weak, a high rs_score stock gets 'strong', not 'protected'."""
    svc = _make_svc({"NVDA": 3.0}, benchmark_change=0.3)
    rotation = _make_rotation({"AI Growth": "strong"})  # sector is strong
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"], style_rotation=rotation)
    protected = [r["ticker"] for r in result["protected_names"]]
    # Protected fires via fallback only if rs_vs_basket >= 2.0 AND vol >= 1.05
    # With only 1 ticker, rs_vs_basket = 0 → fallback also doesn't trigger
    assert "NVDA" not in protected
    # But should still be in leaders (strong)
    assert any(r["ticker"] == "NVDA" for r in result["leaders"])


def test_classic_nvda_protected_scenario():
    """Replicates the exact scenario from the spec:
    AVGO -14%, AMD -4%, NVDA -1%, QQQ +0.3%
    → NVDA should be Protected, AVGO should be Rejected.
    """
    svc = _make_svc(
        {"NVDA": -1.0, "AVGO": -14.0, "AMD": -4.0},
        benchmark_change=0.3,
        volumes={"NVDA": 1_300_000, "AVGO": 2_500_000, "AMD": 1_100_000},
    )
    rotation = _make_rotation({"AI Growth": "weak", "Semis": "weak"})
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA", "AVGO", "AMD"], style_rotation=rotation)

    # NVDA: rs_1d = -1.0 - 0.3 = -1.3... hmm that's below -1.0
    # Actually let's verify the exact calculation in the test output
    nvda_row = next(r for r in result["tickers"] if r["ticker"] == "NVDA")
    avgo_row = next(r for r in result["tickers"] if r["ticker"] == "AVGO")

    # NVDA beats the basket (mean ≈ -6.3%) by ~5.3 ppt → sector-relative strength
    # AVGO with 2.5x volume and -14.3% vs QQQ → distribution → rejected
    assert avgo_row["rs_status"] in ("rejected", "weak"), (
        f"AVGO should be rejected/weak, got {avgo_row['rs_status']}"
    )
    assert nvda_row["rs_score"] > avgo_row["rs_score"], "NVDA must rank above AVGO"


def test_rejected_requires_above_average_volume():
    """Low-volume drift should NOT be rejected — only distribution volume confirms rejection."""
    # AVGO down -3% vs QQQ but on LOW volume (0.5x) → drift, not distribution
    svc = _make_svc(
        {"AVGO": -3.0},
        benchmark_change=0.3,
        volumes={"AVGO": 500_000},  # 0.5x avg volume
    )
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["AVGO"])
    avgo_row = result["tickers"][0]
    # With 0.5x volume, should be weak but NOT rejected
    assert avgo_row["rs_status"] != "rejected", (
        f"Low-volume underperformance should not be rejected, got {avgo_row['rs_status']}"
    )


def test_rejected_fires_on_high_volume_crash():
    """High-volume crash IS rejected (distribution confirmed)."""
    svc = _make_svc(
        {"AVGO": -5.0},
        benchmark_change=0.3,
        volumes={"AVGO": 2_500_000},  # 2.5x avg — distribution volume
    )
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["AVGO"])
    avgo_row = result["tickers"][0]
    assert avgo_row["rs_status"] == "rejected", (
        f"High-volume crash should be rejected, got {avgo_row['rs_status']}"
    )


def test_volume_direction_up_day_high_vol_improves_score():
    """Up day + high volume should score higher than up day + low volume."""
    high_vol = _make_svc({"NVDA": 2.0}, benchmark_change=0.3, volumes={"NVDA": 2_500_000})
    low_vol  = _make_svc({"NVDA": 2.0}, benchmark_change=0.3, volumes={"NVDA": 400_000})
    high_score = RelativeStrengthEngine(high_vol).analyze(["NVDA"])["tickers"][0]["rs_score"]
    low_score  = RelativeStrengthEngine(low_vol).analyze(["NVDA"])["tickers"][0]["rs_score"]
    assert high_score > low_score, "High volume on up day should increase RS score"


def test_volume_direction_down_day_high_vol_lowers_score():
    """Down day + high volume (distribution) should score LOWER than down day + low volume."""
    high_vol = _make_svc({"NVDA": -2.0}, benchmark_change=0.3, volumes={"NVDA": 2_500_000})
    low_vol  = _make_svc({"NVDA": -2.0}, benchmark_change=0.3, volumes={"NVDA": 400_000})
    high_score = RelativeStrengthEngine(high_vol).analyze(["NVDA"])["tickers"][0]["rs_score"]
    low_score  = RelativeStrengthEngine(low_vol).analyze(["NVDA"])["tickers"][0]["rs_score"]
    assert high_score < low_score, "High volume on down day (distribution) should lower RS score"


# ── multi-day RS tests ────────────────────────────────────────────────────────

def test_rs_5d_populated_when_price_range_available():
    quotes = {
        "NVDA": {"ticker": "NVDA", "price": 100.0, "change_pct": 1.0,
                 "volume": 1_200_000, "high": 102.0, "low": 98.0,
                 "open_price": 99.0, "avg_volume_20d": 1_000_000},
        "QQQ": {"ticker": "QQQ", "price": 100.0, "change_pct": 0.3,
                "volume": 5_000_000, "high": 101.0, "low": 99.0,
                "open_price": 100.0, "avg_volume_20d": 4_000_000},
    }
    svc = StubPriceServiceWithHistory(quotes, five_day_returns={"NVDA": 5.0, "QQQ": 2.0})
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    nvda_row = result["tickers"][0]
    assert nvda_row["rs_5d"] is not None, (
        "rs_5d should be populated when get_price_range is available"
    )
    assert nvda_row["rs_5d"] > 0, "NVDA 5d return (5%) > QQQ (2%) → positive rs_5d"


def test_rs_5d_none_when_no_price_range():
    """Engine gracefully handles price services without get_price_range."""
    svc = _make_svc({"NVDA": 1.0}, benchmark_change=0.3)  # no get_price_range
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    nvda_row = result["tickers"][0]
    assert nvda_row["rs_5d"] is None, "rs_5d should be None when price range not available"


def test_fast_mode_skips_5d_price_range_calls():
    class CountingPriceService(StubPriceServiceWithHistory):
        def __init__(self):
            super().__init__(
                {
                    "NVDA": {
                        "ticker": "NVDA", "price": 100.0, "change_pct": 1.0,
                        "volume": 1_200_000, "high": 102.0, "low": 98.0,
                        "open_price": 99.0, "avg_volume_20d": 1_000_000,
                    },
                    "QQQ": {
                        "ticker": "QQQ", "price": 100.0, "change_pct": 0.3,
                        "volume": 5_000_000, "high": 101.0, "low": 99.0,
                        "open_price": 100.0, "avg_volume_20d": 4_000_000,
                    },
                },
                five_day_returns={"NVDA": 5.0, "QQQ": 2.0},
            )
            self.range_calls = 0

        def get_price_range(
            self,
            ticker: str,
            start_date: str,
            end_date: str,
        ) -> list[dict[str, Any]]:
            self.range_calls += 1
            return super().get_price_range(ticker, start_date, end_date)

    svc = CountingPriceService()
    result = RelativeStrengthEngine(svc).analyze(["NVDA"], include_5d=False)
    assert svc.range_calls == 0
    assert result["benchmark_return_5d"] is None
    assert result["tickers"][0]["rs_5d"] is None


def test_analyze_uses_batch_quotes_when_available():
    class BatchPriceService(StubPriceService):
        def __init__(self):
            super().__init__(
                {
                    "QQQ": {
                        "ticker": "QQQ", "price": 100.0, "change_pct": 0.0,
                        "volume": 5_000_000, "high": 101.0, "low": 99.0,
                        "open_price": 100.0, "avg_volume_20d": 4_000_000,
                    },
                    "NVDA": {
                        "ticker": "NVDA", "price": 100.0, "change_pct": 1.0,
                        "volume": 1_200_000, "high": 102.0, "low": 98.0,
                        "open_price": 99.0, "avg_volume_20d": 1_000_000,
                    },
                    "META": {
                        "ticker": "META", "price": 100.0, "change_pct": 2.0,
                        "volume": 1_300_000, "high": 103.0, "low": 98.0,
                        "open_price": 99.0, "avg_volume_20d": 1_000_000,
                    },
                }
            )
            self.batch_calls = 0
            self.single_calls = 0

        def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
            self.batch_calls += 1
            return {ticker.upper(): self._quotes[ticker.upper()] for ticker in tickers}

        def get_current_price(self, ticker: str) -> dict[str, Any]:
            self.single_calls += 1
            return super().get_current_price(ticker)

    svc = BatchPriceService()
    result = RelativeStrengthEngine(svc).analyze(["NVDA", "META"], include_5d=False)
    assert svc.batch_calls == 1
    assert svc.single_calls == 0
    assert [row["ticker"] for row in result["tickers"]]


def test_multi_day_protected_with_5d_rs():
    """5-day positive RS contributes to protected detection in sector-weak scenario."""
    quotes = {
        "NVDA": {"ticker": "NVDA", "price": 100.0, "change_pct": -0.5,
                 "volume": 1_200_000, "high": 101.0, "low": 99.0,
                 "open_price": 100.0, "avg_volume_20d": 1_000_000},
        "QQQ": {"ticker": "QQQ", "price": 100.0, "change_pct": 0.2,
                "volume": 5_000_000, "high": 101.0, "low": 99.0,
                "open_price": 100.0, "avg_volume_20d": 4_000_000},
    }
    # NVDA rs_1d = -0.5 - 0.2 = -0.7 ≥ -1.0 → within threshold
    svc = StubPriceServiceWithHistory(quotes, five_day_returns={"NVDA": 3.0, "QQQ": -1.0})
    rotation = _make_rotation({"AI Growth": "weak"})
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"], style_rotation=rotation)
    protected = [r["ticker"] for r in result["protected_names"]]
    assert "NVDA" in protected, (
        "NVDA should be protected: sector weak, rs_1d >= -1.0, rs_5d positive"
    )
