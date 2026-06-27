from __future__ import annotations

import csv
import json

from mypeice.agents.investment.tier_attribution_framework import (
    build_tier_attribution_audit,
    write_tier_attribution_outputs,
)


def _row(
    *,
    ticker: str,
    tier: str,
    f3: float,
    flow: bool,
    rs: bool,
    momentum: bool,
    event: bool,
    catalyst: bool,
    mfe: float = 0.04,
    mae: float = -0.02,
) -> dict:
    return {
        "date": "2026-01-01",
        "ticker": ticker,
        "opportunity_tier": tier,
        "flow_support": flow,
        "rs_support": rs,
        "momentum_support": momentum,
        "event_support": event,
        "catalyst_support": catalyst,
        "forward_3d": f3,
        "mfe": mfe,
        "mae": mae,
        "drawdown_after_signal": mae,
    }


def test_tier_attribution_builds_tier1_component_ledger() -> None:
    report = build_tier_attribution_audit(
        [
            _row(ticker="NVDA", tier="TIER_1_SIGNIFICANT", f3=0.012, flow=True, rs=True, momentum=True, event=False, catalyst=True),
            _row(ticker="META", tier="TIER_2_DAILY_TRADE", f3=0.02, flow=True, rs=True, momentum=True, event=False, catalyst=False),
        ]
    )

    ledger = report["tier1_component_ledger"]
    assert ledger[0]["ticker"] == "NVDA"
    assert ledger[0]["tier"] == "TIER_1"
    assert ledger[0]["event_support"] is False
    assert ledger[0]["future_3d_alpha"] == 0.012


def test_tier_attribution_compares_winner_loser_component_frequency() -> None:
    report = build_tier_attribution_audit(
        [
            _row(ticker="A", tier="TIER_1_SIGNIFICANT", f3=0.03, flow=True, rs=True, momentum=True, event=False, catalyst=False),
            _row(ticker="B", tier="TIER_1_SIGNIFICANT", f3=-0.02, flow=True, rs=True, momentum=True, event=True, catalyst=True),
            _row(ticker="C", tier="TIER_1_SIGNIFICANT", f3=-0.01, flow=True, rs=False, momentum=True, event=True, catalyst=True),
        ]
    )

    attribution = report["winner_loser_attribution"]
    assert attribution["winner_count"] == 1
    assert attribution["loser_count"] == 2
    assert attribution["components"]["event"]["winner_frequency"] == 0.0
    assert attribution["components"]["event"]["loser_frequency"] == 1.0


def test_tier_attribution_remove_one_finds_event_as_negative_layer() -> None:
    rows = [
        _row(ticker="A", tier="TIER_1_SIGNIFICANT", f3=-0.02, flow=True, rs=True, momentum=True, event=True, catalyst=True, mae=-0.04),
        _row(ticker="B", tier="TIER_1_SIGNIFICANT", f3=0.01, flow=True, rs=True, momentum=True, event=True, catalyst=True, mae=-0.03),
        _row(ticker="C", tier="TIER_2_DAILY_TRADE", f3=0.04, flow=True, rs=True, momentum=True, event=False, catalyst=True, mae=-0.01),
    ]

    report = build_tier_attribution_audit(rows, min_tier1_rows=1)

    remove_event = report["remove_one_audit"]["without_event"]
    assert remove_event["forward_3d_alpha_delta"] > 0
    assert "event" in report["rebuild_hypothesis"]["negative_or_noise_components"]
    assert report["rebuild_hypothesis"]["rename_current_tier1_to"] == "TIER_1_CONFLUENCE"


def test_tier_attribution_detects_tautological_components_when_winners_and_losers_are_identical() -> None:
    report = build_tier_attribution_audit(
        [
            _row(ticker="A", tier="TIER_1_SIGNIFICANT", f3=0.03, flow=True, rs=True, momentum=True, event=True, catalyst=False),
            _row(ticker="B", tier="TIER_1_SIGNIFICANT", f3=-0.02, flow=True, rs=True, momentum=True, event=True, catalyst=False),
        ],
        min_tier1_rows=1,
    )

    assert report["winner_loser_attribution"]["components"]["flow"]["winner_minus_loser"] == 0.0
    assert report["component_identifiability"]["identifiable"] is False
    assert report["final_verdict"] == "TIER_DEFINITION_NOT_IDENTIFIABLE"


def test_tier_attribution_writes_required_outputs(tmp_path) -> None:
    rows = [
        _row(ticker="A", tier="TIER_1_SIGNIFICANT", f3=0.03, flow=True, rs=True, momentum=True, event=True, catalyst=True),
        _row(ticker="B", tier="TIER_2_DAILY_TRADE", f3=0.04, flow=True, rs=True, momentum=True, event=False, catalyst=True),
    ]

    report = write_tier_attribution_outputs(rows, out_dir=tmp_path)

    for name in [
        "tier_attribution_report.json",
        "tier_attribution_summary.md",
        "tier1_component_ledger.csv",
        "tier1_winner_loser_attribution.csv",
        "tier1_remove_one_audit.csv",
        "tier_hierarchy_rebuild_hypothesis.json",
    ]:
        assert (tmp_path / name).exists()
    written = json.loads((tmp_path / "tier_attribution_report.json").read_text())
    assert written["final_verdict"] == report["final_verdict"]
    with (tmp_path / "tier1_component_ledger.csv").open() as fh:
        assert list(csv.DictReader(fh))[0]["ticker"] == "A"
