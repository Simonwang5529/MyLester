from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "flow_intelligence_v1_audit",
    _SCRIPTS / "flow_intelligence_v1_audit.py",
)
assert _SPEC and _SPEC.loader
fie_audit = importlib.util.module_from_spec(_SPEC)
sys.modules["flow_intelligence_v1_audit"] = fie_audit
_SPEC.loader.exec_module(fie_audit)


class FakeFieEngine:
    def analyze_many(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        return {
            "as_of": as_of or "2026-06-01",
            "phase": "phase1_1min_flow",
            "data_frequency_min": 1,
            "opportunities": [
                {
                    "ticker": tickers[0],
                    "score": 82.0,
                    "status": "ENTRY_ALLOWED",
                    "flow": {
                        "flow_score": 84.0,
                        "flow_status": "ACCUMULATION",
                        "relative_volume": 1.8,
                        "distance_from_vwap_pct": 0.01,
                        "rs_spy": 0.015,
                        "rs_qqq": 0.012,
                        "rs_sector": 0.006,
                        "volume_acceleration": {"status": "accelerating_participation", "slope_5m": 1200},
                        "data_frequency_min": 1,
                        "refresh_interval_seconds": 60,
                    },
                    "relative_strength": {"relative_strength_score": 72.0, "rs_1d": 1.2, "rs_5d": 3.4},
                    "structure": {"vwap": 100.4, "price_vs_vwap_pct": 0.01},
                    "sector_rotation": {"sector_strength": 68.0, "sector_name": "AI Growth"},
                    "phase1_intraday": {"frequency_min": 1, "sector_etf": "XLK", "latest_bar_time": "2026-06-01T14:00:00Z"},
                    "risk": {"risk_level": "LOW", "reasons": ["no_major_chase_or_distribution_flag"]},
                }
            ],
        }


class FakePriceProvider:
    def __init__(self) -> None:
        self.rows = {
            "AAA": _prices("AAA", [100, 103, 105, 108, 109, 112]),
            "SPY": _prices("SPY", [100, 101, 101, 102, 102, 103]),
            "QQQ": _prices("QQQ", [100, 100.5, 101, 101.5, 102, 102.5]),
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        return self.rows.get(ticker.upper(), [])


def _prices(ticker: str, closes: list[float]) -> list[dict[str, Any]]:
    return [
        {"ticker": ticker, "date": f"2026-06-{idx + 1:02d}", "close": close}
        for idx, close in enumerate(closes)
    ]


def test_collect_fie_v1_signals_writes_actual_engine_fields(tmp_path: Path) -> None:
    ledger = tmp_path / "fie.jsonl"

    result = fie_audit.collect_fie_v1_signals(
        engine=FakeFieEngine(),
        tickers=["AAA"],
        ledger_path=ledger,
        as_of="2026-06-01",
        now=datetime(2026, 6, 1, 14, 0, tzinfo=timezone.utc),
    )

    rows = fie_audit._load_jsonl(ledger)
    assert result["count"] == 1
    assert rows[0]["engine"] == "flow_intelligence_v1"
    assert rows[0]["run_phase"] == "phase1_1min_flow"
    assert rows[0]["ticker"] == "AAA"
    assert rows[0]["flow_score"] == 82.0
    assert rows[0]["status"] == "ENTRY_ALLOWED"
    assert rows[0]["rvol"] == 1.8
    assert rows[0]["vwap_distance"] == 0.01
    assert rows[0]["sector_strength"] == 68.0
    assert rows[0]["frequency_min"] == 1
    assert rows[0]["bar_count"] is None
    assert rows[0]["raw_flow_score"] == 84.0
    assert rows[0]["raw_structure_score"] is None
    assert rows[0]["raw_relative_strength_score"] == 72.0
    assert rows[0]["raw_sector_score"] == 68.0
    assert rows[0]["raw_catalyst_score"] is None
    assert rows[0]["risk_gate_decision"] is None


def test_evaluate_ledger_computes_entry_allowed_alpha_and_portfolio(tmp_path: Path) -> None:
    ledger = tmp_path / "fie.jsonl"
    fie_audit.collect_fie_v1_signals(
        engine=FakeFieEngine(),
        tickers=["AAA"],
        ledger_path=ledger,
        as_of="2026-06-01",
        now=datetime(2026, 6, 1, 14, 0, tzinfo=timezone.utc),
    )

    report = fie_audit.evaluate_ledger(
        ledger_path=ledger,
        price_provider=FakePriceProvider(),
        out_json=tmp_path / "report.json",
        out_md=tmp_path / "summary.md",
        bucket_csv=tmp_path / "buckets.csv",
        portfolio_csv=tmp_path / "portfolio.csv",
        failure_csv=tmp_path / "failures.csv",
        today=date(2026, 6, 10),
    )

    assert report["data_boundary"]["historical_capital_flow_scores_used"] is False
    assert report["coverage"]["complete_5d_labels"] == 1
    assert report["entry_allowed_event_study"]["event_count"] == 1
    assert report["entry_allowed_event_study"]["t_plus_1_return"]["mean"] == 0.03
    assert report["entry_allowed_event_study"]["t_plus_5_alpha_vs_qqq"]["mean"] == 0.095
    assert report["topn_portfolio_summary"]["top1_5d"]["mean_alpha_vs_qqq"] == 0.095
    assert report["verdict"]["final_verdict"] == "FIE_V1_AUDIT_IN_PROGRESS_INSUFFICIENT_MATURE_LABELS"


def test_failure_taxonomy_identifies_expected_categories() -> None:
    row = {
        "flow_score": 90,
        "future_5d_alpha_vs_qqq": -0.05,
        "vwap_distance": 0.05,
        "rvol": 0.5,
        "sector_strength_intraday": -0.02,
        "volume_acceleration_status": "exhaustion",
        "risk_reasons": "extended_vs_vwap",
    }

    failures, summary = fie_audit.failure_analysis([row])

    assert summary["failure_count"] == 1
    assert "extended/chase_setup" in failures[0]["failure_reasons"]
    assert "earnings_gap_exhaustion" in failures[0]["failure_reasons"]
    assert "sector_deterioration" in failures[0]["failure_reasons"]
    assert "low_liquidity" in failures[0]["failure_reasons"]
