from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "phase12e_percent_sizing_replay",
    _SCRIPTS / "phase12e_percent_sizing_replay.py",
)
assert _SPEC and _SPEC.loader
phase12e = importlib.util.module_from_spec(_SPEC)
sys.modules["phase12e_percent_sizing_replay"] = phase12e
_SPEC.loader.exec_module(phase12e)


def _row(
    date: str,
    ticker: str,
    score: float,
    f3: float,
    mae: float,
    *,
    volatility_bucket: str = "medium",
    market_cap_bucket: str = "large_cap",
    add_allowed: bool = False,
) -> dict:
    return {
        "date": date,
        "ticker": ticker,
        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
        "short_horizon_score": score,
        "final_rank": 1,
        "forward_1d": f3 / 3,
        "forward_3d": f3,
        "mae": mae,
        "mfe": max(f3, 0.025),
        "stop_hit": mae <= -0.04,
        "volatility_bucket": volatility_bucket,
        "market_cap_bucket": market_cap_bucket,
        "sector": "Small Cap" if market_cap_bucket == "small_cap" else "Software",
        "small_trade_upgrade_state": "ADD_ALLOWED" if add_allowed else "ADD_NOT_ALLOWED",
    }


def _sample_rows() -> list[dict]:
    rows: list[dict] = []
    for day, a, b, c in [
        ("2026-01-02", 0.060, 0.030, 0.010),
        ("2026-01-05", 0.030, -0.010, -0.020),
        ("2026-01-08", 0.050, 0.020, 0.005),
        ("2026-01-13", -0.040, -0.020, -0.030),
        ("2026-02-03", 0.055, 0.015, 0.000),
        ("2026-02-06", 0.035, -0.005, -0.015),
    ]:
        rows.extend(
            [
                _row(day, "AAA", 90, a, -0.015, add_allowed=True),
                _row(day, "BBB", 80, b, -0.025),
                _row(day, "CCC", 70, c, -0.080, volatility_bucket="very_high", market_cap_bucket="small_cap"),
            ]
        )
    return rows


def test_phase12e_compares_percent_risk_budget_models() -> None:
    report = phase12e.build_phase12e_percent_sizing_replay(_sample_rows(), min_periods=1)

    models = report["percent_model_comparison"]
    assert set(models) >= {
        "top3_1pct",
        "top3_2pct",
        "top3_3pct",
        "top3_5pct",
        "top3_15pct",
        "top3_20pct",
        "top3_25pct",
    }
    assert models["top3_2pct"]["CAGR"] > models["top3_1pct"]["CAGR"]
    assert models["top3_5pct"]["max_drawdown"] < models["top3_1pct"]["max_drawdown"]
    assert models["top3_15pct"]["base_position_pct"] == 0.15
    assert models["top3_15pct"]["peak_capital_used"] > models["top3_5pct"]["peak_capital_used"]
    assert models["top3_20pct"]["base_position_pct"] == 0.20
    assert models["top3_20pct"]["peak_capital_used"] > models["top3_15pct"]["peak_capital_used"]
    assert models["top3_25pct"]["base_position_pct"] == 0.25
    assert models["top3_25pct"]["peak_capital_used"] > models["top3_20pct"]["peak_capital_used"]
    assert phase12e._capital_constraint(1.0) == "cash_account_feasible"
    assert phase12e._capital_constraint(1.000001) == "requires_leverage_or_margin"
    assert models["top3_2pct"]["peak_capital_used"] <= 0.12
    assert report["guardrails"]["momentum_rs_flow_modified"] is False
    assert report["guardrails"]["risk_protocol_modified"] is False


def test_phase12e_applies_risky_bucket_multiplier_and_add_budget_separately() -> None:
    report = phase12e.build_phase12e_percent_sizing_replay(_sample_rows(), min_periods=1)

    trades = report["trade_ledgers"]["top3_2pct"]
    normal_add = next(row for row in trades if row["ticker"] == "AAA")
    risky = next(row for row in trades if row["ticker"] == "CCC")

    assert normal_add["initial_position_pct"] == 0.02
    assert normal_add["add_position_pct"] == 0.02
    assert normal_add["total_position_pct"] == 0.04
    assert normal_add["add_allowed"] is True
    assert normal_add["same_day_add_allowed"] is False
    assert normal_add["add_semantics"] == "followthrough_only_not_entry_time_size_permission"

    assert risky["risk_bucket"] == "very_high_volatility_small_cap"
    assert risky["initial_position_pct"] == 0.005
    assert risky["add_position_pct"] == 0.0
    assert risky["total_position_pct"] == 0.005


def test_phase12e_filters_requested_date_window_and_reports_effective_window() -> None:
    report = phase12e.build_phase12e_percent_sizing_replay(
        _sample_rows(),
        start_date="2026-01-08",
        end_date="2026-02-03",
        min_periods=1,
    )

    assert report["requested_window"] == {"start_date": "2026-01-08", "end_date": "2026-02-03"}
    assert report["effective_window"] == {"start_date": "2026-01-08", "end_date": "2026-02-03"}
    assert report["period_count"] == 1
    assert all(
        "2026-01-08" <= trade["entry_date"] <= "2026-02-03"
        for trades in report["trade_ledgers"].values()
        for trade in trades
    )


def test_phase12e_writes_required_outputs(tmp_path) -> None:
    report = phase12e.write_phase12e_percent_sizing_outputs(
        _sample_rows(),
        out_dir=tmp_path,
        min_periods=1,
    )

    for name in [
        "phase12e_percent_sizing_report.json",
        "phase12e_percent_sizing_summary.md",
        "phase12e_percent_model_comparison.csv",
        "phase12e_percent_equity_curve.csv",
        "phase12e_percent_monthly_returns.csv",
        "phase12e_percent_trade_ledger.csv",
    ]:
        assert (tmp_path / name).exists()
    written = json.loads((tmp_path / "phase12e_percent_sizing_report.json").read_text())
    assert written["final_verdict"] == report["final_verdict"]
    with (tmp_path / "phase12e_percent_model_comparison.csv").open() as fh:
        rows = list(csv.DictReader(fh))
    assert {row["model"] for row in rows} >= {
        "top3_1pct",
        "top3_2pct",
        "top3_3pct",
        "top3_5pct",
        "top3_15pct",
        "top3_20pct",
        "top3_25pct",
    }
