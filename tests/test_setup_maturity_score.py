from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from mypeice.agents.investment.setup_maturity_score import (
    build_setup_maturity_snapshot,
    compute_setup_maturity,
    write_setup_maturity_snapshot,
)


def _rows_from_closes(
    closes: list[float],
    *,
    start: date = date(2025, 1, 2),
    volumes: list[float] | None = None,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for idx, close in enumerate(closes):
        day = start + timedelta(days=idx)
        volume = volumes[idx] if volumes and idx < len(volumes) else 1_000_000
        rows.append(
            {
                "date": day.isoformat(),
                "close": round(close, 4),
                "high": round(close * 1.01, 4),
                "low": round(close * 0.99, 4),
                "volume": volume,
            }
        )
    return rows


def _benchmark_rows_for_rs(stock_rows: list[dict[str, object]], rs_values: list[float]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for stock_row, rs in zip(stock_rows, rs_values):
        close = float(stock_row["close"]) / rs
        rows.append(
            {
                "date": stock_row["date"],
                "close": round(close, 4),
                "high": round(close * 1.01, 4),
                "low": round(close * 0.99, 4),
                "volume": 1_000_000,
            }
        )
    return rows


def _ready_rows() -> list[dict[str, object]]:
    closes = [80 + idx * 0.08 for idx in range(220)]
    closes.extend([100, 98, 97, 96, 95, 96, 97, 98, 99, 100] * 2)
    closes.extend([103, 101, 100, 99, 100, 101, 102, 103, 104, 105] * 2)
    closes.extend([106, 105, 104, 103.5, 104, 104.5, 105, 105.5, 106, 106.8] * 2)
    closes.extend([106.0, 106.5, 107.0, 107.3, 107.7])
    volumes = [1_500_000] * 220 + [1_200_000] * 20 + [900_000] * 20 + [600_000] * 25
    return _rows_from_closes(closes, volumes=volumes)


def test_stage_3_and_4_are_not_scored() -> None:
    rows = _ready_rows()
    qqq = _rows_from_closes([100 + idx * 0.02 for idx in range(len(rows))])

    result = compute_setup_maturity("NVDA", "STAGE_3_TOP", rows, qqq)

    assert result["setup_label"] == "NOT_SCORED"
    assert result["stage"] == "STAGE_3_TOP"
    assert result["observation_only"] is True
    assert result["selector_gate_enabled"] is False


def test_broken_has_priority_over_extended() -> None:
    rows = _ready_rows()
    rows[-1]["close"] = 80.0
    rows[-1]["high"] = 150.0
    qqq = _rows_from_closes([100 + idx * 0.02 for idx in range(len(rows))])

    result = compute_setup_maturity("BROK", "STAGE_2_ADVANCE", rows, qqq, structure="MIXED")

    assert result["setup_label"] == "BROKEN"
    assert result["darvas_box"]["box_low_broken"] is True


def test_extended_when_price_is_far_above_moving_averages() -> None:
    rows = _ready_rows()
    rows[-1]["close"] = 150.0
    rows[-1]["high"] = 151.0
    qqq = _rows_from_closes([100 + idx * 0.02 for idx in range(len(rows))])

    result = compute_setup_maturity("EXTD", "STAGE_2_ADVANCE", rows, qqq)

    assert result["setup_label"] == "EXTENDED"
    assert result["extension"]["extended"] is True


def test_setup_ready_requires_held_box_vcp_volume_dryup_and_rs_near_high() -> None:
    rows = _ready_rows()
    qqq = _rows_from_closes([100 + idx * 0.01 for idx in range(len(rows))])

    result = compute_setup_maturity("READ", "STAGE_2_ADVANCE", rows, qqq)

    assert result["setup_label"] == "SETUP_READY"
    assert result["darvas_box"]["box_high_held"] is True
    assert result["darvas_box"]["dist_to_box_high_pct"] <= 0.02
    assert result["darvas_box"]["recent_contraction_range_pct"] <= 0.15
    assert result["vcp"]["contraction_count"] >= 2
    assert result["vcp"]["depth_sequence_ok"] is True
    assert result["vcp"]["volume_dryup"] is True
    assert result["rs"]["rs_near_high"] is True
    assert "not_extended" in result["reasons"]


def test_setup_ready_uses_recent_contraction_range_not_full_40_day_box_width() -> None:
    closes = [80 + idx * 0.08 for idx in range(220)]
    closes.extend([100, 76, 73, 78, 84, 90, 95, 100, 98, 96] * 2)
    closes.extend([104, 90, 89, 92, 96, 100, 103, 104, 103, 102] * 2)
    closes.extend([106, 101, 100, 101, 103, 104, 105, 105.5, 106, 106.5] * 2)
    closes.extend([106.1, 106.4, 106.8, 107.0, 107.4])
    volumes = [1_500_000] * 220 + [1_200_000] * 20 + [900_000] * 20 + [600_000] * 25
    rows = _rows_from_closes(closes, volumes=volumes)
    qqq = _rows_from_closes([100 + idx * 0.01 for idx in range(len(rows))])

    result = compute_setup_maturity("COIL", "STAGE_2_ADVANCE", rows, qqq)

    assert result["darvas_box"]["box_width_pct"] > 0.15
    assert result["darvas_box"]["recent_contraction_range_pct"] <= 0.15
    assert result["setup_label"] == "SETUP_READY"


def test_setup_ready_uses_recent_volume_dryup_not_full_60_day_volume_decline() -> None:
    rows = _ready_rows()
    for row in rows[-60:-40]:
        row["volume"] = 1_000_000
    for row in rows[-40:-20]:
        row["volume"] = 2_000_000
    for row in rows[-20:-15]:
        row["volume"] = 1_500_000
    for row in rows[-15:]:
        row["volume"] = 900_000
    qqq = _rows_from_closes([100 + idx * 0.01 for idx in range(len(rows))])

    result = compute_setup_maturity("DRYU", "STAGE_2_ADVANCE", rows, qqq)

    assert result["vcp"]["volume_sequence_dryup"] is False
    assert result["vcp"]["recent_volume_dryup"] is True
    assert result["vcp"]["volume_dryup"] is True
    assert result["setup_label"] == "SETUP_READY"


def test_setup_ready_allows_rs_improving_in_upper_half_without_absolute_rs_near_high() -> None:
    rows = _ready_rows()
    rs_values = [1.0] * len(rows)
    rs_values[-120] = 2.0
    rs_values[-80] = 1.0
    rs_values[-21] = 1.4
    rs_values[-1] = 1.55
    qqq = _benchmark_rows_for_rs(rows, rs_values)

    result = compute_setup_maturity("IMRS", "STAGE_2_ADVANCE", rows, qqq)

    assert result["rs"]["rs_near_high"] is False
    assert result["rs"]["rs_slope_20d"] > 0
    assert result["rs"]["rs_range_position_52w"] >= 0.5
    assert result["rs"]["rs_improving_qualified"] is True
    assert result["setup_label"] == "SETUP_READY"


def test_continuous_new_high_without_held_box_is_not_setup_ready() -> None:
    closes = [50 + idx * 2.0 for idx in range(285)]
    rows = _rows_from_closes(closes)
    qqq = _rows_from_closes([100 + idx * 0.03 for idx in range(len(rows))])

    result = compute_setup_maturity("NEWH", "STAGE_2_ADVANCE", rows, qqq)

    assert result["darvas_box"]["box_high_held"] is False
    assert result["setup_label"] != "SETUP_READY"


def test_stage_eligible_but_incomplete_setup_is_early() -> None:
    closes = [90 + idx * 0.02 for idx in range(285)]
    rows = _rows_from_closes(closes)
    qqq = _rows_from_closes([100 + idx * 0.03 for idx in range(len(rows))])

    result = compute_setup_maturity("EARL", "STAGE_1_BASE", rows, qqq)

    assert result["setup_label"] == "EARLY"
    assert result["darvas_box"]["box_low_broken"] is False
    assert result["extension"]["extended"] is False


def test_build_snapshot_uses_stage_artifact_and_fails_open_per_ticker(tmp_path: Path) -> None:
    stage_path = tmp_path / "structural_stage_shadow.json"
    stage_path.write_text(
        json.dumps(
            {
                "artifact_name": "structural_stage_monitor_shadow",
                "as_of": "2026-06-16",
                "stages": [
                    {"ticker": "GOOD", "stage": "STAGE_2_ADVANCE", "structure": "HH_HL"},
                    {"ticker": "SKIP", "stage": "STAGE_4_DECLINE", "structure": "LH_LL"},
                    {"ticker": "BAD", "stage": "STAGE_2_ADVANCE", "structure": "HH_HL"},
                ],
            }
        ),
        encoding="utf-8",
    )

    class Provider:
        def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, object]]:
            if ticker == "BAD":
                raise ValueError("price failed")
            if ticker == "QQQ":
                return _rows_from_closes([100 + idx * 0.01 for idx in range(285)])
            return _ready_rows()

    snapshot = build_setup_maturity_snapshot(
        tickers=["GOOD", "SKIP", "BAD"],
        price_provider=Provider(),
        stage_artifact_path=stage_path,
        as_of="2026-06-16",
    )
    out = write_setup_maturity_snapshot(snapshot, tmp_path / "setup_maturity_shadow.json")

    payload = json.loads(out.read_text(encoding="utf-8"))
    by_ticker = {row["ticker"]: row for row in payload["setups"]}
    assert payload["artifact_name"] == "setup_maturity_score_shadow"
    assert payload["observation_only"] is True
    assert payload["selector_gate_enabled"] is False
    assert payload["participates_in_recommendation"] is False
    assert by_ticker["GOOD"]["setup_label"] in {"SETUP_READY", "EARLY", "EXTENDED", "BROKEN"}
    assert by_ticker["SKIP"]["setup_label"] == "NOT_SCORED"
    assert by_ticker["BAD"]["setup_label"] == "ERROR"


def test_runner_loads_tickers_from_current_universe(tmp_path: Path) -> None:
    import importlib.util

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "build_setup_maturity_shadow.py"
    spec = importlib.util.spec_from_file_location("build_setup_maturity_shadow", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    universe_path = tmp_path / "current_universe.json"
    universe_path.write_text(
        json.dumps({"universe": [{"ticker": "aaa"}, {"ticker": "BBB"}, {"ticker": "aaa"}]}),
        encoding="utf-8",
    )

    assert module.load_tickers_from_current_universe(universe_path) == ["AAA", "BBB"]
