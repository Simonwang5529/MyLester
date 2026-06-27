from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from mypeice.agents.investment.shadow_live.hard_stop_cohort_attribution import (
    admission_rule_verdict,
    build_entry_feature_rows,
    entry_feature_row,
    feature_split_diagnostics,
    link_entry_exit_trades,
    summarize_outcome_cohorts,
)

_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Task 1: trade linking + feature rows
# ---------------------------------------------------------------------------


def _buy(**overrides):
    base = {
        "paper_trade_id": "buy-asts",
        "ticker": "ASTS",
        "side": "BUY",
        "entry_date": "2026-05-22",
        "timestamp": "2026-05-22T19:30:00+00:00",
        "simulated_fill_price": 123.35,
        "entry_price": 123.35,
        "stop_price": 101.30,
        "initial_position_pct": 0.20,
        "target_notional": 2000.0,
        "rank": 1,
        "score": 72.0,
        "entry_state": "constructive",
        "setup_maturity_label": None,
        "universe_tier": "core",
        "first_cluster_flag": True,
        "cluster_id": "current_cluster_first_valid",
        "liquidity_score": 60.0,
    }
    base.update(overrides)
    return base


def _sell(**overrides):
    base = {
        "paper_trade_id": "sell-asts",
        "ticker": "ASTS",
        "side": "SELL",
        "exit_date": "2026-06-05",
        "timestamp": "2026-06-05T17:00:00+00:00",
        "matched_entry_trade_id": "buy-asts",
        "exit_trigger": "hard_stop",
        "realized_pnl": -352.71,
        "realized_return": -0.18,
    }
    base.update(overrides)
    return base


def _report(**overrides):
    base = {
        "runtime_dir": "runtime/example",
        "source_contract": {"execution": "simulate_shadow_run"},
        "entry_window_mode": "per_ticker_3d",
        "trade_start": "2026-05-22",
        "buyday_entry_engine": "vwap_only",
        "time_stop_days": 21,
        "exit_policy": "baseline",
        "entry_risk_policy": "baseline",
    }
    base.update(overrides)
    return base


def test_link_entry_exit_trades_matches_sell_to_buy():
    buy, sell = _buy(), _sell()
    linked = link_entry_exit_trades([buy, sell])
    assert linked["buy-asts"] == sell


def test_link_entry_exit_trades_keeps_latest_sell_for_same_entry():
    buy = _buy()
    early = _sell(paper_trade_id="sell-1", exit_date="2026-06-01", timestamp="2026-06-01T17:00:00+00:00")
    late = _sell(paper_trade_id="sell-2", exit_date="2026-06-05", timestamp="2026-06-05T17:00:00+00:00")
    linked = link_entry_exit_trades([buy, early, late])
    assert linked["buy-asts"]["paper_trade_id"] == "sell-2"


def test_link_entry_exit_trades_ignores_sell_without_entry_id():
    orphan = _sell(matched_entry_trade_id=None)
    assert link_entry_exit_trades([orphan]) == {}


def test_entry_feature_row_hard_stop_loser():
    buy, sell = _buy(), _sell()
    exit_by_entry = link_entry_exit_trades([buy, sell])
    row = entry_feature_row(
        _report(),
        buy,
        exit_by_entry,
        source_report="runtime/example/report.json",
        source_tier="tier1_live_profile_baseline",
    )
    assert row["outcome_bucket"] == "hard_stop_loser"
    # (123.35 - 101.30) / 123.35
    assert row["stop_distance_pct"] == pytest.approx(0.178760, abs=1e-6)
    assert row["source_tier"] == "tier1_live_profile_baseline"
    assert row["profile_compatible"] is True
    assert row["exit_trigger"] == "hard_stop"
    assert row["realized_pnl"] == pytest.approx(-352.71)


def test_entry_feature_row_winner_and_open_unknown():
    buy = _buy(paper_trade_id="buy-win")
    sell = _sell(paper_trade_id="sell-win", matched_entry_trade_id="buy-win", exit_trigger="profit_protection", realized_pnl=500.0, realized_return=0.2)
    row = entry_feature_row(
        _report(),
        buy,
        link_entry_exit_trades([buy, sell]),
        source_report="r.json",
        source_tier="tier1_live_profile_baseline",
    )
    assert row["outcome_bucket"] == "winner"

    open_buy = _buy(paper_trade_id="buy-open")
    open_row = entry_feature_row(
        _report(),
        open_buy,
        {},
        source_report="r.json",
        source_tier="tier1_live_profile_baseline",
    )
    assert open_row["outcome_bucket"] == "open_unknown"


def test_entry_feature_row_profile_incompatible_when_flags_differ():
    buy, sell = _buy(), _sell()
    row = entry_feature_row(
        _report(buyday_entry_engine="orb_vwap", time_stop_days=10),
        buy,
        link_entry_exit_trades([buy, sell]),
        source_report="r.json",
        source_tier="tier3_diagnostic_legacy_or_challenger",
    )
    assert row["profile_compatible"] is False


def test_build_entry_feature_rows_only_buys():
    buy, sell = _buy(), _sell()
    rows = build_entry_feature_rows([("tier1_live_profile_baseline", "r.json", {**_report(), "trades": [buy, sell]})])
    assert len(rows) == 1
    assert rows[0]["entry_trade_id"] == "buy-asts"


# ---------------------------------------------------------------------------
# Task 2: cohort summary + feature split diagnostics
# ---------------------------------------------------------------------------


def _row(bucket, stop, atr, pnl, **extra):
    base = {
        "ticker": extra.get("ticker", "TST"),
        "outcome_bucket": bucket,
        "stop_distance_pct": stop,
        "entry_risk_atr_pct": atr,
        "realized_pnl": pnl,
        "realized_return": extra.get("realized_return", 0.0),
        "initial_position_pct": extra.get("initial_position_pct", 0.20),
        "rank": extra.get("rank", 1),
        "score": extra.get("score", 70.0),
        "setup_maturity_label": extra.get("setup_maturity_label"),
    }
    base.update({k: v for k, v in extra.items() if k not in base})
    return base


def test_summarize_outcome_cohorts():
    rows = [
        _row("hard_stop_loser", 0.18, 0.08, -350, ticker="ASTS"),
        _row("winner", 0.08, 0.04, 500, ticker="MYRG"),
        _row("non_hard_stop_loser", 0.12, 0.05, -100, ticker="CRWD"),
    ]
    s = summarize_outcome_cohorts(rows)
    assert s["bucket_counts"]["hard_stop_loser"] == 1
    assert s["bucket_counts"]["winner"] == 1
    assert s["cohorts"]["hard_stop_loser"]["avg_stop_distance_pct"] == pytest.approx(0.18)
    assert s["cohorts"]["winner"]["avg_stop_distance_pct"] == pytest.approx(0.08)
    assert s["cohorts"]["hard_stop_loser"]["total_realized_pnl"] == pytest.approx(-350)


def test_feature_split_diagnostics_stop_distance():
    rows = [
        _row("hard_stop_loser", 0.18, 0.08, -350, ticker="ASTS"),
        _row("winner", 0.08, 0.04, 500, ticker="MYRG"),
    ]
    diags = feature_split_diagnostics(rows)
    match = next(
        d for d in diags
        if d["feature"] == "stop_distance_pct" and d["operator"] == ">=" and d["threshold"] == 0.15
    )
    assert match["hard_stop_capture_rate"] == pytest.approx(1.0)
    assert match["winner_collision_rate"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Task 5: admission rule verdict
# ---------------------------------------------------------------------------


def test_admission_verdict_weak_when_collision_too_high():
    # split captures hard-stop PnL but collides with >=25% of winners
    diags = [
        {"feature": "stop_distance_pct", "operator": ">=", "threshold": 0.15,
         "hard_stop_pnl_capture_rate": 0.70, "winner_collision_rate": 0.25},
    ]
    tier1 = [{"outcome_bucket": "hard_stop_loser"} for _ in range(5)]
    v = admission_rule_verdict(tier1, diags)
    assert v["verdict"] == "WEAK_DIAGNOSTIC_PATTERN"
    assert v["tier1_hard_stop_sample"] == 5


def test_admission_verdict_candidate_when_clean_and_sampled():
    diags = [
        {"feature": "stop_distance_pct", "operator": ">=", "threshold": 0.20,
         "hard_stop_pnl_capture_rate": 0.80, "winner_collision_rate": 0.10},
    ]
    tier1 = [{"outcome_bucket": "hard_stop_loser"} for _ in range(6)]
    v = admission_rule_verdict(tier1, diags)
    assert v["verdict"] == "REPLAY_ONLY_RULE_CANDIDATE"
    assert v["best_split"]["threshold"] == 0.20


def test_admission_verdict_no_separable_when_no_pnl_capture():
    diags = [
        {"feature": "score", "operator": "<", "threshold": 60,
         "hard_stop_pnl_capture_rate": 0.0, "winner_collision_rate": 0.25},
    ]
    v = admission_rule_verdict([], diags)
    assert v["verdict"] == "NO_SEPARABLE_COHORT"


# ---------------------------------------------------------------------------
# Task 3: CLI artifact builder
# ---------------------------------------------------------------------------


def test_cli_builds_artifacts(tmp_path: Path):
    report = {**_report(), "trades": [_buy(), _sell()]}
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    out_dir = tmp_path / "hard_stop_out"

    subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_hard_stop_cohort_entry_attribution.py"),
            "--report",
            f"tier1_live_profile_baseline={report_path}",
            "--output-dir",
            str(out_dir),
        ],
        check=True,
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": __import__("os").environ["PATH"]},
    )

    assert (out_dir / "hard_stop_cohort_entry_attribution.json").exists()
    assert (out_dir / "hard_stop_cohort_entry_attribution.csv").exists()
    assert (out_dir / "hard_stop_cohort_entry_attribution.md").exists()
    payload = json.loads((out_dir / "hard_stop_cohort_entry_attribution.json").read_text())
    assert payload["summary"]["bucket_counts"]["hard_stop_loser"] == 1


def test_cli_rejects_malformed_report_arg(tmp_path: Path):
    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_hard_stop_cohort_entry_attribution.py"),
            "--report",
            "no_equals_sign",
            "--output-dir",
            str(tmp_path / "out"),
        ],
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": __import__("os").environ["PATH"]},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
