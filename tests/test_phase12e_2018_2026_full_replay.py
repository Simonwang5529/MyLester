from __future__ import annotations

import csv
import importlib.util
import sys
from datetime import date
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "phase12e_2018_2026_full_replay",
    _SCRIPTS / "phase12e_2018_2026_full_replay.py",
)
assert _SPEC and _SPEC.loader
phase12e_full = importlib.util.module_from_spec(_SPEC)
sys.modules["phase12e_2018_2026_full_replay"] = phase12e_full
_SPEC.loader.exec_module(phase12e_full)

_REPLAY_SPEC = importlib.util.spec_from_file_location(
    "run_production_workflow_replay",
    _SCRIPTS / "run_production_workflow_replay.py",
)
assert _REPLAY_SPEC and _REPLAY_SPEC.loader
replay = importlib.util.module_from_spec(_REPLAY_SPEC)
sys.modules["run_production_workflow_replay"] = replay
_REPLAY_SPEC.loader.exec_module(replay)


def _write_prices(path: Path) -> None:
    rows = []
    for ticker, start_price in {"QQQ": 100.0, "AAA": 10.0}.items():
        price = start_price
        for idx in range(16):
            price *= 1.01
            rows.append(
                {
                    "ticker": ticker,
                    "date": date(2018, 1, 2 + idx).isoformat(),
                    "open": round(price * 0.99, 4),
                    "high": round(price * 1.01, 4),
                    "low": round(price * 0.98, 4),
                    "close": round(price, 4),
                    "volume": 1_000_000,
                }
            )
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["ticker", "date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        writer.writerows(rows)


def test_historical_csv_price_provider_serves_point_ranges(tmp_path: Path) -> None:
    csv_path = tmp_path / "prices.csv"
    _write_prices(csv_path)

    provider = phase12e_full.HistoricalCsvPriceProvider(csv_path)

    aaa = provider.get_price_range("AAA", "2018-01-03", "2018-01-05")
    assert [row["date"] for row in aaa] == ["2018-01-03", "2018-01-04", "2018-01-05"]
    assert aaa[0]["ticker"] == "AAA"
    assert provider.get_current_price("AAA")["ticker"] == "AAA"
    provider.set_as_of(date(2018, 1, 10))
    assert provider.get_current_price("AAA")["as_of"] == "2018-01-10"


def test_run_replay_accepts_audit_price_provider_override(tmp_path: Path) -> None:
    csv_path = tmp_path / "prices.csv"
    _write_prices(csv_path)
    provider = phase12e_full.HistoricalCsvPriceProvider(csv_path)

    report = replay.run_replay(
        start_date=date(2018, 1, 4),
        end_date=date(2018, 1, 12),
        universe=("AAA",),
        benchmark="QQQ",
        rebalance_days=5,
        initial_cash=10_000.0,
        max_position_pct=0.02,
        news_window_days=0,
        min_dollar_volume=0.0,
        fetch_news=False,
        price_service_override=provider,
        enable_experience_read=False,
        enable_experience_write=False,
    )

    assert report["config"]["start_date"] == "2018-01-04"
    assert report["config"]["end_date"] == "2018-01-12"
    assert "AAA" in report["config"]["universe"]
    assert "AAA" not in report["coverage"]["price_fetch_errors"]
    assert "QQQ" not in report["coverage"]["price_fetch_errors"]
    assert isinstance(report["deployments"], list)
