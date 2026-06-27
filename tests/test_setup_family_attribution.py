from __future__ import annotations

import csv
import json
from pathlib import Path

from mypeice.agents.investment.shadow_live.setup_family_attribution import (
    build_setup_family_attribution,
)


def _write_panel(path: Path) -> None:
    rows = []
    closes = {
        "AAA": [100, 102, 104, 106, 108, 110, 112, 114],
        "BBB": [100, 99, 98, 97, 96, 95, 94, 93],
        "CCC": [100, 101, 102, 103, 104, 105, 106, 107],
    }
    for ticker, series in closes.items():
        for idx, close in enumerate(series, start=1):
            rows.append({"date": f"2026-01-0{idx}", "ticker": ticker, "close": close})
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "ticker", "close"])
        writer.writeheader()
        writer.writerows(rows)


def _selector_row(ticker: str, *, selected: bool, rs: float, momentum: float) -> dict:
    return {
        "ticker": ticker,
        "daily_selected": selected,
        "active_factor_values": {
            "rs_score": rs,
            "momentum": momentum,
            "rotation_alignment": 30.0,
            "extension_score": 2.0,
            "extension_penalty": 0.0,
            "chasing_penalty_bucket": "none",
        },
    }


def test_build_setup_family_attribution_groups_family_and_state(tmp_path: Path) -> None:
    panel = tmp_path / "panel.csv"
    selector_dir = tmp_path / "selector"
    output = tmp_path / "out" / "setup_family_attribution.json"
    selector_dir.mkdir()
    _write_panel(panel)
    (selector_dir / "daily_selector_2026-01-01.json").write_text(
        json.dumps(
            {
                "as_of": "2026-01-01",
                "rows": [
                    _selector_row("AAA", selected=True, rs=90, momentum=90),
                    _selector_row("BBB", selected=False, rs=88, momentum=88),
                    _selector_row("CCC", selected=False, rs=40, momentum=30),
                ],
            }
        ),
        encoding="utf-8",
    )

    report = build_setup_family_attribution(
        daily_panel_path=panel,
        selector_dirs={"unit": selector_dir},
        output_json_path=output,
        horizons=(2,),
        min_n=5,
    )

    run = report["runs"][0]
    horizon = run["by_horizon"]["2d"]
    all_breakout = horizon["cohorts"]["all_candidates"]["by_setup_family"]["momentum_breakout"]
    selected_breakout = horizon["cohorts"]["selected_only"]["by_setup_family"]["momentum_breakout"]

    assert report["source_contract"] == "setup_family_attribution_v1"
    assert report["promotion_status"] == "observation_only_not_selector_promotion"
    assert all_breakout["sample_count"] == 2
    assert all_breakout["mean_forward_return"] == 0.01
    assert all_breakout["mean_diff_vs_pool"] == -0.0033333333
    assert all_breakout["non_overlapping_verdict"]["verdict"] == "underpowered"
    assert selected_breakout["sample_count"] == 1
    assert selected_breakout["mean_forward_return"] == 0.04
    assert (output.with_suffix(".md")).exists()


def test_setup_family_attribution_reports_setup_state_and_subtype(tmp_path: Path) -> None:
    panel = tmp_path / "panel.csv"
    selector_dir = tmp_path / "selector"
    selector_dir.mkdir()
    _write_panel(panel)
    (selector_dir / "daily_selector_2026-01-01.json").write_text(
        json.dumps(
            {
                "as_of": "2026-01-01",
                "rows": [
                    {
                        "ticker": "AAA",
                        "daily_selected": True,
                        "active_factor_values": {
                            "rs_score": 90,
                            "momentum": 90,
                            "extension_score": 55,
                            "extension_penalty": 18,
                            "chasing_penalty_bucket": "extended",
                        },
                    },
                    _selector_row("BBB", selected=False, rs=88, momentum=88),
                    _selector_row("CCC", selected=False, rs=40, momentum=30),
                ],
            }
        ),
        encoding="utf-8",
    )

    report = build_setup_family_attribution(
        daily_panel_path=panel,
        selector_dirs={"unit": selector_dir},
        horizons=(2,),
        min_n=5,
    )

    cohort = report["runs"][0]["by_horizon"]["2d"]["cohorts"]["selected_only"]
    assert "extended_momentum_risk" in cohort["by_setup_family"]
    assert "extended_do_not_chase" in cohort["by_setup_state"]
    assert "extended_momentum_risk::extended_or_chasing" in cohort["by_setup_subtype"]
