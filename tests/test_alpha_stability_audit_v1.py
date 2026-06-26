from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "alpha_stability_audit_v1",
    _SCRIPTS / "alpha_stability_audit_v1.py",
)
assert _SPEC and _SPEC.loader
alpha = importlib.util.module_from_spec(_SPEC)
sys.modules["alpha_stability_audit_v1"] = alpha
_SPEC.loader.exec_module(alpha)


class FakePriceProvider:
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        if ticker.upper() == "QQQ":
            return [{"close": 100.0}, {"close": 110.0}]
        if ticker.upper() == "SPY":
            return [{"close": 100.0}, {"close": 104.0}]
        return [{"close": 100.0}, {"close": 101.0}]


def _trade(entry_date: str, exit_date: str, ticker: str, rank: int, net_return: float, pnl: float) -> dict[str, Any]:
    return {
        "entry_date": entry_date,
        "exit_date": exit_date,
        "ticker": ticker,
        "rank": rank,
        "net_return": net_return,
        "pnl": pnl,
    }


def _phase8(count: int, selected: list[str]) -> dict[str, Any]:
    return {
        "topn_results": {
            "top1": {"count": count // 2, "selected_tickers": selected[:1], "forward_3d_alpha": 0.04},
            "top3": {"count": count, "selected_tickers": selected, "forward_3d_alpha": 0.06},
            "top5": {"count": count + 2, "selected_tickers": selected + ["ZZZ"], "forward_3d_alpha": 0.07},
        },
        "input_row_count": count + 5,
        "small_trade_risk": {"forward_3d_alpha": 0.02},
    }


def _phase10(count: int) -> dict[str, Any]:
    return {
        "actionable_row_count": count,
        "policy_comparison": {
            "baseline": {
                "trade_count": count,
                "weighted_3d_alpha": 0.10,
                "add_allowed_weight_share": 0.50,
            }
        },
    }


def _phase11(count: int) -> dict[str, Any]:
    return {
        "actionable_row_count": count,
        "bucket_results": [{"bucket": "A", "trade_count": count // 2}, {"bucket": "B", "trade_count": count // 2}],
        "risk_improvement": {"mean_alpha": 0.03},
    }


def _phase12c(top1_alpha: float, top3_alpha: float) -> dict[str, Any]:
    regime = {}
    for bucket in ("QQQ_above_200dma", "QQQ_below_200dma"):
        regime[f"qqq_200dma_regime:{bucket}:top1_only"] = {"alpha": top1_alpha, "trade_count": 5}
        regime[f"qqq_200dma_regime:{bucket}:top3_equal_weight"] = {"alpha": top3_alpha, "trade_count": 12}
    for bucket in ("Risk On", "Neutral", "Risk Off"):
        regime[f"macro_regime:{bucket}:top1_only"] = {"alpha": top1_alpha / 2, "trade_count": 5}
        regime[f"macro_regime:{bucket}:top3_equal_weight"] = {"alpha": top3_alpha / 2, "trade_count": 12}
    return {"regime_audit": regime}


def _phase12e(
    total_return: float,
    trade_returns: list[float],
    tickers: list[str],
    entry_dates: list[str] | None = None,
    actionable_row_count: int | None = None,
    extra_row_fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rows = []
    for i, (ret, ticker) in enumerate(zip(trade_returns, tickers, strict=True), start=1):
        entry = entry_dates[i - 1] if entry_dates else f"2026-01-0{i}"
        row = _trade(entry, f"2026-01-0{i+1}", ticker, i, ret, round(ret * 1000, 2))
        if extra_row_fields:
            row.update(extra_row_fields[i - 1])
        rows.append(row)
    return {
        "percent_model_comparison": {
            "top3_2pct": {
                "trade_count": len(rows),
                "total_return": total_return,
                "CAGR": total_return / 2,
                "Sharpe": 1.4,
            }
        },
        "trade_ledgers": {"top3_2pct": rows},
        "actionable_row_count": len(rows) if actionable_row_count is None else actionable_row_count,
    }


def _phase75(strategy_return: float) -> dict[str, Any]:
    return {
        "topk_sensitivity_report": {
            "current_k": 0.481,
            "fragility_warning": False,
            "alpha_decay_pattern": "PARTIAL",
            "topk_results": {
                "top_1": {"return": 0.12, "alpha": 0.11, "sharpe": 2.1, "drawdown": -0.2, "trade_count": 3, "win_rate": 0.6, "profit_factor": 1.5},
                "top_3": {"return": 0.15, "alpha": 0.14, "sharpe": 2.0, "drawdown": -0.18, "trade_count": 9, "win_rate": 0.58, "profit_factor": 1.4},
                "top_5": {"return": 0.14, "alpha": 0.13, "sharpe": 1.8, "drawdown": -0.16, "trade_count": 15, "win_rate": 0.57, "profit_factor": 1.35},
                "top_10": {"return": 0.11, "alpha": 0.10, "sharpe": 1.6, "drawdown": -0.14, "trade_count": 30, "win_rate": 0.55, "profit_factor": 1.25},
                "top_20": {"return": 0.09, "alpha": 0.08, "sharpe": 1.4, "drawdown": -0.12, "trade_count": 60, "win_rate": 0.54, "profit_factor": 1.20},
            },
        },
        "selected_vs_nonselected_report": {
            "selected_mean_future_alpha": {"future_20d_alpha": 0.12},
            "nonselected_mean_future_alpha": {"future_20d_alpha": 0.04},
            "spread": {"future_20d_alpha": 0.08},
            "selected_win_rate": {"future_20d_alpha": 0.60},
            "nonselected_win_rate": {"future_20d_alpha": 0.50},
            "sample_size": {"selected_candidates": 241, "nonselected_candidates": 10130},
            "verdict": "PASS",
        },
        "rank_ic_summary": {"mean_rank_ic_20d": -0.02},
        "ranking_shuffle_benchmark": {
            "current_metrics": {"return": strategy_return, "alpha": 0.16, "sharpe": 3.0, "drawdown": -0.5, "trade_count": 206},
            "shuffle_variants": {
                "full_daily_rank_shuffle": {"mean_return": 0.05, "median_return": 0.05, "std_return": 0.02, "p_value_return": 0.0},
                "top_band_shuffle": {"mean_return": 0.07, "median_return": 0.07, "std_return": 0.02, "p_value_return": 0.1},
                "topk_replacement_shuffle": {"mean_return": 0.06, "median_return": 0.06, "std_return": 0.02, "p_value_return": 0.01},
            },
        },
    }


def _write_bundle(root: Path, phase: str, report: dict[str, Any]) -> None:
    path = root / phase
    path.mkdir(parents=True, exist_ok=True)
    (path / alpha.PHASE_FILES[phase][0].split("/", 1)[-1]).write_text(json.dumps(report, indent=2))


def _bundle(root: Path, *, strategy_return: float, top1_alpha: float, top3_alpha: float, total_return: float, count: int, trade_returns: list[float], tickers: list[str]) -> None:
    _write_bundle(root, "phase8", _phase8(count, ["AAA", "BBB", "CCC"]))
    _write_bundle(root, "phase10", _phase10(count))
    _write_bundle(root, "phase11", _phase11(count))
    _write_bundle(root, "phase12c", _phase12c(top1_alpha, top3_alpha))
    _write_bundle(root, "phase12e", _phase12e(total_return, trade_returns, tickers))
    _write_bundle(root, "phase75", _phase75(strategy_return))


def test_alpha_stability_audit_v1_reads_sample_distribution_regime_and_rank_layers(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    pit = tmp_path / "pit"
    _bundle(
        baseline,
        strategy_return=0.10,
        top1_alpha=0.03,
        top3_alpha=0.05,
        total_return=0.10,
        count=4,
        trade_returns=[0.10, 0.05, -0.02, 0.03],
        tickers=["AAA", "BBB", "CCC", "DDD"],
    )
    _bundle(
        pit,
        strategy_return=0.16,
        top1_alpha=0.05,
        top3_alpha=0.07,
        total_return=0.16,
        count=4,
        trade_returns=[0.18, 0.08, -0.01, 0.05],
        tickers=["AAA", "BBB", "CCC", "DDD"],
    )

    report = alpha.build_alpha_stability_audit_v1(
        baseline_dir=baseline,
        pit_dir=pit,
        price_provider=FakePriceProvider(),
    )

    assert report["sample_integrity"]["before"] == {"trade_count": 4.0, "signal_count": 4.0, "unique_symbols": 4.0}
    assert report["sample_integrity"]["after"] == {"trade_count": 4.0, "signal_count": 4.0, "unique_symbols": 4.0}
    assert report["sample_integrity"]["drift_flags"] == {"trade_count": False, "signal_count": False, "unique_symbols": False}
    assert report["distribution_audit"]["before"]["p50"] == 0.04
    assert report["distribution_audit"]["after"]["p50"] == 0.065
    assert report["contribution_audit"]["after"]["top_5_positive_share"] == 1.0
    assert report["market_regime_audit"]["after"]["bull"]["top1_only"]["alpha"] == 0.05
    assert report["selection_vs_market_audit"]["after"]["benchmarks"]["QQQ"]["return"] == 0.1
    assert report["selection_vs_market_audit"]["after"]["alpha_vs_random_rank"]["full_daily_rank_shuffle"] == 0.11
    assert report["rank_attribution_audit"]["readout"]["top1_over_top3"]["delta"] == -0.03
    assert report["alpha_source_decomposition"]["readout"]["strategy_lift"] == 0.06
    assert report["final_verdict"] == "PASS_ALPHA_STABLE"


def test_write_alpha_stability_outputs_creates_json_and_summary(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    pit = tmp_path / "pit"
    _bundle(
        baseline,
        strategy_return=0.10,
        top1_alpha=0.03,
        top3_alpha=0.05,
        total_return=0.10,
        count=3,
        trade_returns=[0.10, 0.05, -0.02],
        tickers=["AAA", "BBB", "CCC"],
    )
    _bundle(
        pit,
        strategy_return=0.12,
        top1_alpha=0.04,
        top3_alpha=0.06,
        total_return=0.12,
        count=3,
        trade_returns=[0.12, 0.04, -0.01],
        tickers=["AAA", "BBB", "CCC"],
    )

    report = alpha.write_alpha_stability_outputs(
        baseline_dir=baseline,
        pit_dir=pit,
        out_dir=tmp_path / "out",
        price_provider=FakePriceProvider(),
    )

    assert (tmp_path / "out" / "alpha_stability_audit_v1_report.json").exists()
    assert (tmp_path / "out" / "alpha_stability_audit_v1_summary.md").exists()
    written = json.loads((tmp_path / "out" / "alpha_stability_audit_v1_report.json").read_text())
    assert written["final_verdict"] == report["final_verdict"]


def test_default_pit_dir_points_to_repo_pit_artifact() -> None:
    assert str(alpha.DEFAULT_PIT_DIR).endswith("runtime/full_backtest_core48_pit_20260610")


def test_signal_count_uses_phase12e_actionable_when_phase11_missing(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    pit = tmp_path / "pit"
    _bundle(
        baseline,
        strategy_return=0.10,
        top1_alpha=0.03,
        top3_alpha=0.05,
        total_return=0.10,
        count=4,
        trade_returns=[0.10, 0.05, -0.02, 0.03],
        tickers=["AAA", "BBB", "CCC", "DDD"],
    )
    # PIT artifact dir only contains phase12e (like runtime/full_backtest_core48_pit_20260610)
    _write_bundle(
        pit,
        "phase12e",
        _phase12e(0.16, [0.18, 0.08, -0.01, 0.05], ["AAA", "BBB", "CCC", "DDD"], actionable_row_count=99),
    )

    report = alpha.build_alpha_stability_audit_v1(
        baseline_dir=baseline,
        pit_dir=pit,
        price_provider=FakePriceProvider(),
    )

    assert report["sample_integrity"]["after"]["signal_count"] == 99.0


def test_window_matched_sample_integrity_clips_to_overlapping_entry_window(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    pit = tmp_path / "pit"
    _bundle(
        baseline,
        strategy_return=0.10,
        top1_alpha=0.03,
        top3_alpha=0.05,
        total_return=0.10,
        count=4,
        trade_returns=[0.10, 0.05, -0.02, 0.03],
        tickers=["AAA", "BBB", "CCC", "DDD"],
    )
    # Baseline covers 2024-2026; PIT only covers 2026 -> raw drift, but the overlap window matches.
    _write_bundle(
        baseline,
        "phase12e",
        _phase12e(
            0.10,
            [0.10, 0.05, -0.02, 0.03],
            ["AAA", "BBB", "CCC", "DDD"],
            entry_dates=["2024-03-01", "2025-03-01", "2026-01-02", "2026-01-03"],
        ),
    )
    _bundle(
        pit,
        strategy_return=0.16,
        top1_alpha=0.05,
        top3_alpha=0.07,
        total_return=0.16,
        count=4,
        trade_returns=[0.18, 0.08],
        tickers=["CCC", "DDD"],
    )
    _write_bundle(
        pit,
        "phase12e",
        _phase12e(
            0.16,
            [0.18, 0.08],
            ["CCC", "DDD"],
            entry_dates=["2026-01-02", "2026-01-03"],
        ),
    )

    report = alpha.build_alpha_stability_audit_v1(
        baseline_dir=baseline,
        pit_dir=pit,
        price_provider=FakePriceProvider(),
    )

    matched = report["sample_integrity"]["window_matched"]
    assert matched["window"] == {"start_date": "2026-01-02", "end_date": "2026-01-03"}
    assert matched["before"]["trade_count"] == 2.0
    assert matched["after"]["trade_count"] == 2.0
    assert matched["drift_flags"]["trade_count"] is False
    # Raw comparison still shows the shrinkage so it is not hidden.
    assert report["sample_integrity"]["before"]["trade_count"] == 4.0


def test_engine_alignment_buckets_by_rank_risk_and_protocol(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    pit = tmp_path / "pit"
    extra = [
        {"risk_bucket": "low", "add_allowed": True, "stopped": False, "forward_3d": 0.05},
        {"risk_bucket": "high", "add_allowed": False, "stopped": True, "forward_3d": -0.01},
        {"risk_bucket": "low", "add_allowed": False, "stopped": False, "forward_3d": 0.02},
    ]
    _bundle(
        baseline,
        strategy_return=0.10,
        top1_alpha=0.03,
        top3_alpha=0.05,
        total_return=0.10,
        count=3,
        trade_returns=[0.10, -0.02, 0.03],
        tickers=["AAA", "BBB", "CCC"],
    )
    _write_bundle(
        baseline,
        "phase12e",
        _phase12e(0.10, [0.10, -0.02, 0.03], ["AAA", "BBB", "CCC"], extra_row_fields=extra),
    )
    _bundle(
        pit,
        strategy_return=0.16,
        top1_alpha=0.05,
        top3_alpha=0.07,
        total_return=0.16,
        count=3,
        trade_returns=[0.12, -0.01, 0.04],
        tickers=["AAA", "BBB", "CCC"],
    )
    _write_bundle(
        pit,
        "phase12e",
        _phase12e(0.16, [0.12, -0.01, 0.04], ["AAA", "BBB", "CCC"], extra_row_fields=extra),
    )

    report = alpha.build_alpha_stability_audit_v1(
        baseline_dir=baseline,
        pit_dir=pit,
        price_provider=FakePriceProvider(),
    )

    engine = report["engine_alignment_audit"]
    assert engine["after"]["rank_buckets"]["rank1"]["trade_count"] == 1
    assert engine["after"]["rank_buckets"]["rank1"]["mean_net_return"] == 0.12
    assert engine["after"]["risk_buckets"]["low"]["trade_count"] == 2
    assert engine["after"]["add_allowed_share"] == round(1 / 3, 6)
    assert engine["after"]["stop_rate"] == round(1 / 3, 6)
