from __future__ import annotations

import json

from mypeice.agents.investment.shadow_live.candidate_forward_attribution import (
    build_candidate_forward_attribution,
    read_candidate_forward_attribution,
)


def test_candidate_forward_attribution_compares_selected_vs_rejected(tmp_path) -> None:
    report_path = tmp_path / "phase13_artifact_shadow_replay_report.json"
    report_path.write_text(
        json.dumps(
            {
                "entry_priority_trace": [
                    {
                        "as_of": "2026-01-02",
                        "run_timestamp": "2026-01-02T15:00:00+00:00",
                        "candidates": [
                            {
                                "ticker": "AAA",
                                "chosen": True,
                                "gate_outcome": "chosen",
                                "block_reason": None,
                                "entry_priority_rank": 1,
                                "momentum_52w_signal": "strong_momentum",
                                "entry_priority_momentum_52w_adjustment": 6,
                            },
                            {
                                "ticker": "BBB",
                                "chosen": False,
                                "gate_outcome": "blocked",
                                "block_reason": "daily_new_buy_cap",
                                "entry_priority_rank": 2,
                                "momentum_52w_signal": "junk",
                                "entry_priority_momentum_52w_adjustment": -10,
                            },
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    panel_path = tmp_path / "daily.csv"
    panel_path.write_text(
        "\n".join(
            [
                "ticker,date,open,high,low,close,volume",
                "AAA,2026-01-05,100,110,99,110,1000",
                "AAA,2026-01-06,110,121,109,121,1000",
                "BBB,2026-01-05,100,101,90,90,1000",
                "BBB,2026-01-06,90,91,80,81,1000",
                "QQQ,2026-01-05,100,101,99,101,1000",
                "QQQ,2026-01-06,101,103,100,103,1000",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    report = build_candidate_forward_attribution(
        report_paths=[report_path],
        price_panel_path=panel_path,
        output_dir=tmp_path / "out",
        horizons=(1, 2),
    )

    assert report["available"] is True
    assert report["candidate_count"] == 2
    assert report["priced_candidate_count"] == 2
    assert report["selected_vs_rejected"]["1d"]["chosen_avg_return"] == 0.1
    assert report["selected_vs_rejected"]["1d"]["rejected_avg_return"] == -0.1
    assert report["selected_vs_rejected"]["1d"]["chosen_minus_rejected_avg_return"] == 0.2
    signal_rows = {row["bucket"]: row for row in report["bucket_tables"]["momentum_52w_signal"]}
    assert signal_rows["strong_momentum"]["avg_return_2d"] == 0.21
    assert signal_rows["junk"]["avg_return_2d"] == -0.19

    loaded = read_candidate_forward_attribution(tmp_path / "out" / "phase13_candidate_forward_attribution.json")
    assert loaded["source_contract"] == "phase13_candidate_forward_attribution_v1"
