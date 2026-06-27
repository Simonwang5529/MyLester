from __future__ import annotations


def _sample_replay_report() -> dict:
    return {
        "config": {
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "initial_cash": 100000.0,
        },
        "deployments": [
            {
                "ticker": "AAA",
                "entry_date": "2026-01-03",
                "source": "alpha_radar",
                "market_regime": "Risk On",
                "thesis": "AAA:earnings:grade_A:entry_CONFIRMED",
                "memory_context": {"regime": "Risk On"},
            },
            {
                "ticker": "BBB",
                "entry_date": "2026-01-04",
                "source": "price_replay",
                "market_regime": "Neutral",
                "thesis": "BBB:market_chatter:grade_B:entry_CONSTRUCTIVE",
                "memory_context": {"regime": "Neutral"},
            },
        ],
        "trades": [
            {
                "ticker": "AAA",
                "entry_date": "2026-01-03",
                "exit_date": "2026-01-10",
                "pnl": 250.0,
                "alpha": 0.04,
                "portfolio_contribution_pct": 0.0025,
            },
            {
                "ticker": "AAA",
                "entry_date": "2026-01-20",
                "exit_date": "2026-01-25",
                "pnl": -50.0,
                "alpha": -0.01,
                "thesis": "AAA:sec_filing:grade_A:entry_CONFIRMED",
                "entry_reason": ["market_regime=Risk Off"],
                "portfolio_contribution_pct": -0.0005,
            },
            {
                "ticker": "BBB",
                "entry_date": "2026-01-04",
                "exit_date": "2026-01-08",
                "pnl": -100.0,
                "alpha": -0.02,
                "portfolio_contribution_pct": -0.001,
            },
        ],
        "layer_metrics": {
            "portfolio": {
                "total_return": 0.01,
                "sharpe_daily": 0.5,
                "max_drawdown": -0.02,
            }
        },
    }


def test_build_alpha_attribution_report_groups_realized_pnl_by_requested_dimensions() -> None:
    from mypeice.agents.investment.alpha_attribution_framework import (
        build_alpha_attribution_report,
    )

    report = build_alpha_attribution_report({"6M": _sample_replay_report()})

    assert report["summary"]["total_pnl"] == 100.0
    assert report["summary"]["trade_count"] == 3
    assert report["by_ticker"][0]["ticker"] == "AAA"
    assert report["by_ticker"][0]["pnl"] == 200.0
    assert report["by_discovery_source"][0]["discovery_source"] == "alpha_radar"
    assert report["by_discovery_source"][0]["pnl"] == 250.0
    assert report["by_catalyst_type"][0]["catalyst_type"] == "earnings"
    assert report["by_catalyst_type"][0]["pnl"] == 250.0
    assert report["by_market_regime"][0]["market_regime"] == "Risk On"
    assert report["by_market_regime"][0]["pnl"] == 250.0
    assert report["coverage"]["attributed_trade_count"] == 3
    assert report["coverage"]["unknown_discovery_source_count"] == 1


def test_build_layer_ablation_report_compares_named_layer_variants() -> None:
    from mypeice.agents.investment.alpha_attribution_framework import (
        build_layer_ablation_report,
    )

    variants = {
        "Full system": _sample_replay_report(),
        "No Discovery": {
            **_sample_replay_report(),
            "layer_metrics": {"portfolio": {"total_return": 0.0, "sharpe_daily": 0.0, "max_drawdown": -0.01}},
        },
        "No Context": {
            **_sample_replay_report(),
            "layer_metrics": {"portfolio": {"total_return": 0.004, "sharpe_daily": 0.2, "max_drawdown": -0.015}},
        },
        "No Risk": {
            **_sample_replay_report(),
            "layer_metrics": {"portfolio": {"total_return": -0.01, "sharpe_daily": -0.2, "max_drawdown": -0.05}},
        },
        "No Execution": {
            **_sample_replay_report(),
            "layer_metrics": {"portfolio": {"total_return": 0.002, "sharpe_daily": 0.1, "max_drawdown": -0.025}},
        },
    }

    report = build_layer_ablation_report(variants)

    assert [row["variant"] for row in report["variants"]] == [
        "Full system",
        "No Discovery",
        "No Context",
        "No Risk",
        "No Execution",
    ]
    assert report["variants"][1]["return_delta_vs_full"] == -0.01
    assert report["variants"][3]["max_drawdown_delta_vs_full"] == -0.03
    assert report["success_criteria"]["which_layer_generates_alpha"]["status"] == "measured"


def test_build_current_vs_shadow_replay_report_compares_overlap_returns_and_turnover() -> None:
    from mypeice.agents.investment.alpha_attribution_framework import (
        build_current_vs_shadow_replay_report,
    )

    current = {
        **_sample_replay_report(),
        "scorecard_rows": [
            {"date": "2026-01-01", "ticker": "AAA"},
            {"date": "2026-01-01", "ticker": "BBB"},
        ],
        "deployments": [
            {"date": "2026-01-02", "ticker": "AAA"},
            {"date": "2026-01-03", "ticker": "BBB"},
        ],
    }
    shadow = {
        **_sample_replay_report(),
        "scorecard_rows": [
            {"date": "2026-01-01", "ticker": "AAA"},
            {"date": "2026-01-01", "ticker": "CCC"},
        ],
        "deployments": [
            {"date": "2026-01-02", "ticker": "AAA"},
            {"date": "2026-01-04", "ticker": "CCC"},
        ],
        "trades": [{"ticker": "AAA", "pnl": 10.0}, {"ticker": "CCC", "pnl": 20.0}],
        "layer_metrics": {
            "portfolio": {
                "total_return": 0.008,
                "sharpe_daily": 0.4,
                "max_drawdown": -0.018,
            }
        },
    }

    report = build_current_vs_shadow_replay_report(current, shadow)

    assert report["candidate_overlap"] == {
        "current_count": 2,
        "shadow_count": 2,
        "overlap_count": 1,
        "overlap_rate": 0.3333,
    }
    assert report["portfolio_overlap"]["overlap_rate"] == 0.3333
    assert report["performance_delta"]["return"] == -0.002
    assert report["turnover"]["current_trade_count"] == 3
    assert report["turnover"]["shadow_trade_count"] == 2
