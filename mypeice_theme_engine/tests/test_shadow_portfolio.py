import json
from datetime import date
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from risk_engine import DailyRiskDecision
from shadow_portfolio import generate_shadow_log, generate_strategy_fingerprint


def _decision(d: date, exposure: float = 0.8) -> DailyRiskDecision:
    return DailyRiskDecision(
        date=d.isoformat(),
        target_exposure=exposure,
        risk_state="REDUCED",
        trigger_reason="vol_target:30%",
        active_controls=["vol_target"],
        basket_drawdown_pct=-3.5,
        realized_volatility_pct=42.0,
        reentry_days_remaining=0,
    )


def test_shadow_log_row_count():
    tickers = ["A", "B", "C"]
    dates = [date(2024, 1, d) for d in range(1, 4)]
    decisions = [_decision(d) for d in dates]
    rows = generate_shadow_log("strat_test", "basket_test", tickers, decisions, dates)
    # One row per ticker per date
    assert len(rows) == len(tickers) * len(dates)


def test_shadow_log_target_weight():
    tickers = ["A", "B", "C", "D"]  # 4 tickers, exposure 0.8
    dates = [date(2024, 1, 1)]
    decisions = [_decision(dates[0], exposure=0.8)]
    rows = generate_shadow_log("s", "b", tickers, decisions, dates)
    # target_weight = 0.8 / 4 = 0.2 per ticker
    for row in rows:
        assert abs(row["target_weight"] - 0.2) < 1e-9


def test_shadow_log_non_rebalance_day_has_zero_target_weight():
    tickers = ["A", "B"]
    dates = [date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2)]
    decisions = [_decision(d, exposure=0.6) for d in dates]
    rows = generate_shadow_log("s", "b", tickers, decisions, dates)
    non_rebalance = [row for row in rows if row["date"] == "2024-02-02"]
    assert non_rebalance
    for row in non_rebalance:
        assert row["rebalance_flag"] is False
        assert row["target_weight"] == 0.0


def test_shadow_log_required_columns():
    tickers = ["A"]
    dates = [date(2024, 1, 1)]
    rows = generate_shadow_log("s", "b", tickers, [_decision(dates[0])], dates)
    required_cols = {
        "date", "strategy_name", "basket_name", "target_exposure",
        "cash_weight", "ticker", "target_weight", "current_risk_state",
        "trigger_reason", "rebalance_flag",
    }
    assert required_cols.issubset(set(rows[0].keys()))


def test_fingerprint_structure():
    rules = {
        "vol_target": 0.30, "vol_window": 20,
        "trend_filter": "basket_gt_20ma", "on_fail_exposure": 0.50,
        "dd_reduce_threshold": -0.12, "dd_exit_threshold": -0.20,
        "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.00,
        "dd_reentry_days": 10, "dd_reentry_exposure": 1.00,
    }
    fp = generate_strategy_fingerprint(
        strategy_id="hybrid__full_v2_aggressive",
        phase="phase5_1_frozen",
        basket="et_plus_energy",
        rules=rules,
        rebalance_freq="monthly",
    )
    assert fp["strategy_id"] == "hybrid__full_v2_aggressive"
    assert fp["phase"] == "phase5_1_frozen"
    assert fp["vol_target"] == 30
    assert fp["dd_exit_threshold"] == 20
    assert "fingerprint_hash" in fp


def test_fingerprint_is_stable():
    rules = {"vol_target": 0.20, "vol_window": 40}
    fp1 = generate_strategy_fingerprint("s", "p", "b", rules, "monthly")
    fp2 = generate_strategy_fingerprint("s", "p", "b", rules, "monthly")
    assert fp1["fingerprint_hash"] == fp2["fingerprint_hash"]


def test_fingerprint_changes_with_params():
    rules_a = {"vol_target": 0.20}
    rules_b = {"vol_target": 0.30}
    fp_a = generate_strategy_fingerprint("s", "p", "b", rules_a, "monthly")
    fp_b = generate_strategy_fingerprint("s", "p", "b", rules_b, "monthly")
    assert fp_a["fingerprint_hash"] != fp_b["fingerprint_hash"]
