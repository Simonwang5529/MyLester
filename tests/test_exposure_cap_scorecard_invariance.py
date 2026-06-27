from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
_PANEL = _ROOT / "runtime" / "core_extended_split_2024_2026" / "core_universe_2024_2026_daily_prices.csv"


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


replay = _load("run_production_workflow_replay", "run_production_workflow_replay.py")
p12e = _load("phase12e_2018_2026_full_replay", "phase12e_2018_2026_full_replay.py")


@pytest.mark.skipif(not _PANEL.exists(), reason="local OHLCV panel not available")
def test_exposure_cap_does_not_change_scorecard_rows() -> None:
    """Leakage-audit invariant: max_total_exposure_pct is a portfolio-level
    constraint and must never feed back into the signal/scorecard layer.

    The historical exposure_cap_integrity FAIL came from variants generated
    with live price fetches (input drift), not from cap feedback. This pins
    the invariant under deterministic CSV prices.
    """

    def run(cap: float) -> dict[str, Any]:
        provider = p12e.HistoricalCsvPriceProvider(_PANEL)
        return replay.run_replay(
            start_date=date(2024, 2, 1),
            end_date=date(2024, 3, 28),
            universe=("NVDA", "AMD", "PLTR", "TSLA", "COIN"),
            benchmark="QQQ",
            rebalance_days=1,
            initial_cash=100_000.0,
            max_position_pct=0.02,
            news_window_days=0,
            min_dollar_volume=0.0,
            fetch_news=False,
            ranking_mode="NEXTGEN",
            policy=replay.ReplayPolicy(
                max_total_exposure_pct=cap,
                enable_experience_read=False,
                enable_experience_write=False,
            ),
            price_service_override=provider,
        )

    low_cap = run(0.2)
    full_cap = run(1.0)

    low_rows = low_cap["scorecard_rows"]
    full_rows = full_cap["scorecard_rows"]
    assert len(low_rows) > 0
    assert len(low_rows) == len(full_rows)
    for left, right in zip(low_rows, full_rows):
        assert json.dumps(left, sort_keys=True, default=str) == json.dumps(
            right, sort_keys=True, default=str
        )
    # The cap must still bind at the portfolio layer: deployments may differ.
    assert low_cap["config"]["policy"]["max_total_exposure_pct"] == 0.2
    assert full_cap["config"]["policy"]["max_total_exposure_pct"] == 1.0
