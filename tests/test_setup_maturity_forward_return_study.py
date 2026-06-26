from __future__ import annotations

import csv
import importlib.util
from datetime import date, timedelta
from pathlib import Path


def _load_module():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "run_setup_maturity_forward_return_study.py"
    spec = importlib.util.spec_from_file_location("run_setup_maturity_forward_return_study", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_collapse_label_episodes_keeps_first_label_change_only() -> None:
    module = _load_module()
    rows = [
        {"ticker": "AAA", "as_of": "2025-01-01", "stage": "STAGE_2_ADVANCE", "setup_label": "EARLY"},
        {"ticker": "AAA", "as_of": "2025-01-08", "stage": "STAGE_2_ADVANCE", "setup_label": "EARLY"},
        {"ticker": "AAA", "as_of": "2025-01-15", "stage": "STAGE_2_ADVANCE", "setup_label": "SETUP_READY"},
        {"ticker": "BBB", "as_of": "2025-01-01", "stage": "STAGE_4_DECLINE", "setup_label": "NOT_SCORED"},
    ]

    collapsed = module.collapse_label_episodes(rows)

    assert [(row["ticker"], row["as_of"], row["setup_label"]) for row in collapsed] == [
        ("AAA", "2025-01-01", "EARLY"),
        ("BBB", "2025-01-01", "NOT_SCORED"),
        ("AAA", "2025-01-15", "SETUP_READY"),
    ]


def test_forward_return_study_writes_aggregate_payload(tmp_path: Path) -> None:
    module = _load_module()
    prices = tmp_path / "prices.csv"
    tickers = ["QQQ", "AAA"]
    with prices.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["ticker", "date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for ticker in tickers:
            start = date(2025, 1, 1)
            for idx in range(360):
                close = 100 + idx * (0.05 if ticker == "QQQ" else 0.08)
                writer.writerow(
                    {
                        "ticker": ticker,
                        "date": (start + timedelta(days=idx)).isoformat(),
                        "open": close,
                        "high": close * 1.01,
                        "low": close * 0.99,
                        "close": close,
                        "volume": 1_000_000,
                    }
                )

    payload = module.run_study(
        prices_path=prices,
        benchmark="QQQ",
        sample_step_days=5,
        min_as_of="2025-01-01",
        sampling_mode="weekly",
        horizons=(5,),
    )

    assert payload["artifact_name"] == "setup_maturity_forward_return_study"
    assert payload["benchmark"] == "QQQ"
    assert payload["ticker_count"] == 1
    assert "by_setup_label" in payload
    assert "samples" in payload
