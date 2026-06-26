from __future__ import annotations

import json
import importlib.util
from datetime import date, timedelta
from pathlib import Path

from mypeice.agents.investment.structural_stage_monitor import (
    build_structural_stage_snapshot,
    compute_structural_stage,
    write_structural_stage_snapshot,
)


def _daily_rows(
    *,
    start: date = date(2025, 1, 6),
    weeks: int = 42,
    weekly_step: float = 1.0,
    start_close: float = 50.0,
    weekly_range_pct: float = 0.04,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    close = start_close
    for week in range(weeks):
        close = start_close + week * weekly_step
        for day_idx in range(5):
            day = start + timedelta(days=week * 7 + day_idx)
            day_close = close + day_idx * weekly_step / 10
            rows.append(
                {
                    "date": day.isoformat(),
                    "close": round(day_close, 4),
                    "high": round(day_close * (1 + weekly_range_pct / 2), 4),
                    "low": round(day_close * (1 - weekly_range_pct / 2), 4),
                    "volume": 1_000_000 - week * 1_000,
                }
            )
    return rows


def _daily_rows_from_weekly_bars(
    weekly_bars: list[tuple[float, float, float]],
    *,
    start: date = date(2025, 1, 6),
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for week, (close, high, low) in enumerate(weekly_bars):
        for day_idx in range(5):
            day = start + timedelta(days=week * 7 + day_idx)
            rows.append(
                {
                    "date": day.isoformat(),
                    "close": close,
                    "high": high,
                    "low": low,
                    "volume": 1_000_000,
                }
            )
    return rows


def test_compute_structural_stage_marks_stage_2_when_price_ma_rs_and_structure_align() -> None:
    ticker_rows = _daily_rows(weekly_step=1.4, start_close=40)
    benchmark_rows = _daily_rows(weekly_step=0.3, start_close=100)

    result = compute_structural_stage("AAA", ticker_rows, benchmark_rows, benchmark="QQQ")

    assert result["ticker"] == "AAA"
    assert result["stage"] == "STAGE_2_ADVANCE"
    assert result["sma30w_slope_state"] == "RISING"
    assert result["price_vs_sma30w"] == "ABOVE"
    assert result["rs_state"] in {"RISING", "RISING_NEW_HIGH"}
    assert result["structure"] == "HH_HL"
    assert result["confidence_only"] is True
    assert result["selector_gate_enabled"] is False


def test_compute_structural_stage_treats_moderate_30w_sma_lift_as_rising_for_leaders() -> None:
    ticker_rows = _daily_rows(weekly_step=0.45, start_close=95)
    benchmark_rows = _daily_rows(weekly_step=0.05, start_close=100)

    result = compute_structural_stage("LEAD", ticker_rows, benchmark_rows, benchmark="QQQ")

    assert 0 < result["sma30w_slope_5w_pct_per_week"] < 0.005
    assert result["sma30w_slope_state"] == "RISING"
    assert result["price_vs_sma30w"] == "ABOVE"
    assert result["rs_state"] in {"RISING", "RISING_NEW_HIGH"}
    assert result["structure"] == "HH_HL"
    assert result["stage"] == "STAGE_2_ADVANCE"


def test_compute_structural_stage_marks_stage_4_when_trend_rs_and_structure_break_down() -> None:
    ticker_rows = _daily_rows(weekly_step=-1.2, start_close=120)
    benchmark_rows = _daily_rows(weekly_step=0.2, start_close=100)

    result = compute_structural_stage("BBB", ticker_rows, benchmark_rows, benchmark="QQQ")

    assert result["stage"] == "STAGE_4_DECLINE"
    assert result["sma30w_slope_state"] == "FALLING"
    assert result["price_vs_sma30w"] == "BELOW"
    assert result["rs_state"] == "FALLING"
    assert result["structure"] == "LH_LL"


def test_stage_3_requires_distribution_evidence_not_merely_missing_stage_2() -> None:
    ticker_rows = _daily_rows(weekly_step=0.45, start_close=95)
    benchmark_rows = _daily_rows(weekly_step=0.05, start_close=100)

    result = compute_structural_stage("LEAD", ticker_rows, benchmark_rows, benchmark="QQQ")

    assert result["stage"] != "STAGE_3_TOP"


def test_clean_price_advance_is_stage_2_even_when_short_rs_softens() -> None:
    ticker_rows = _daily_rows(weekly_step=0.45, start_close=95)
    benchmark_rows = _daily_rows(weekly_step=1.2, start_close=100)

    result = compute_structural_stage("PRICELEAD", ticker_rows, benchmark_rows, benchmark="QQQ")

    assert result["price_vs_sma30w"] == "ABOVE"
    assert result["sma30w_slope_state"] == "RISING"
    assert result["structure"] == "HH_HL"
    assert result["rs_state"] == "FALLING"
    assert result["stage"] == "STAGE_2_ADVANCE"


def test_stage_3_top_when_price_is_above_ma_but_structure_and_rs_weaken() -> None:
    ticker_bars = [(80 + idx, 82 + idx, 78 + idx) for idx in range(30)]
    ticker_bars.extend(
        [
            (122, 126, 116),
            (121, 125, 115),
            (120, 124, 114),
            (119, 123, 113),
            (118, 122, 112),
            (117, 121, 111),
            (116, 120, 110),
            (115, 119, 109),
            (114, 118, 108),
            (113, 117, 107),
            (112, 116, 106),
            (111, 115, 105),
        ]
    )
    ticker_rows = _daily_rows_from_weekly_bars(ticker_bars)
    benchmark_rows = _daily_rows(weekly_step=0.15, start_close=100)

    result = compute_structural_stage("TOP", ticker_rows, benchmark_rows, benchmark="QQQ")

    assert result["price_vs_sma30w"] == "ABOVE"
    assert result["rs_state"] == "FALLING"
    assert result["structure"] == "LH_LL"
    assert result["stage"] == "STAGE_3_TOP"


def test_build_snapshot_writes_observation_only_shadow_artifact(tmp_path: Path) -> None:
    class Provider:
        def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, object]]:
            if ticker == "QQQ":
                return _daily_rows(weekly_step=0.2, start_close=100)
            return _daily_rows(weekly_step=1.1, start_close=50)

    snapshot = build_structural_stage_snapshot(
        tickers=["aaa"],
        price_provider=Provider(),
        as_of="2025-10-24",
        benchmark="QQQ",
    )
    out = write_structural_stage_snapshot(snapshot, tmp_path / "structural_stage_shadow.json")

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["artifact_name"] == "structural_stage_monitor_shadow"
    assert payload["observation_only"] is True
    assert payload["selector_gate_enabled"] is False
    assert payload["benchmark"] == "QQQ"
    assert payload["stages"][0]["ticker"] == "AAA"


def test_build_snapshot_is_fail_open_per_ticker_when_provider_raises() -> None:
    class FlakyProvider:
        def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, object]]:
            if ticker == "QQQ":
                return _daily_rows(weekly_step=0.2, start_close=100)
            if ticker == "BAD":
                raise ValueError("Price sanity check failed for BAD.")
            return _daily_rows(weekly_step=1.1, start_close=50)

    snapshot = build_structural_stage_snapshot(
        tickers=["GOOD", "BAD"],
        price_provider=FlakyProvider(),
        as_of="2025-10-24",
        benchmark="QQQ",
    )

    by_ticker = {row["ticker"]: row for row in snapshot["stages"]}
    # One ticker raising must not abort the whole 74-pool snapshot.
    assert set(by_ticker) == {"GOOD", "BAD"}
    assert by_ticker["GOOD"]["stage"] != "ERROR"
    assert by_ticker["BAD"]["stage"] == "ERROR"
    assert "error" in by_ticker["BAD"]
    assert by_ticker["BAD"]["confidence_only"] is True
    assert by_ticker["BAD"]["selector_gate_enabled"] is False


def test_build_snapshot_is_fail_open_when_benchmark_fetch_raises() -> None:
    class BenchmarkFailsProvider:
        def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, object]]:
            if ticker == "QQQ":
                raise ValueError("Price sanity check failed for QQQ.")
            return _daily_rows(weekly_step=1.1, start_close=50)

    snapshot = build_structural_stage_snapshot(
        tickers=["GOOD"],
        price_provider=BenchmarkFailsProvider(),
        as_of="2025-10-24",
        benchmark="QQQ",
    )

    # Benchmark failure degrades gracefully (no RS) rather than crashing the run.
    assert snapshot["stages"][0]["ticker"] == "GOOD"
    assert snapshot["stages"][0]["stage"] == "INSUFFICIENT_DATA"


def test_runner_loads_tickers_from_current_universe_artifact(tmp_path: Path) -> None:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "build_structural_stage_shadow.py"
    spec = importlib.util.spec_from_file_location("build_structural_stage_shadow", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    universe_path = tmp_path / "current_universe.json"
    universe_path.write_text(
        json.dumps(
            {
                "universe": [
                    {"ticker": "aaa"},
                    {"ticker": "BBB"},
                    {"ticker": "aaa"},
                    {"ticker": ""},
                ]
            }
        ),
        encoding="utf-8",
    )

    assert module.load_tickers_from_current_universe(universe_path) == ["AAA", "BBB"]
