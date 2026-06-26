import json, io
from datetime import date
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from reporting import format_metrics_table, write_performance_summary


def test_format_metrics_table_returns_string():
    metrics = {
        "strategy": "test",
        "annualized_return_pct": 80.5,
        "max_drawdown_pct": -15.2,
        "sharpe_like": 0.55,
        "calmar": 4.2,
        "exposure_ratio": 0.65,
        "passes_all": True,
    }
    result = format_metrics_table([metrics])
    assert "test" in result
    assert "80.5" in result
    assert "PASS" in result


def test_write_performance_summary_valid_json(tmp_path):
    metrics_list = [{
        "strategy": "s1",
        "annualized_return_pct": 90.0,
        "fingerprint_hash": "abc123",
    }]
    out = tmp_path / "summary.json"
    write_performance_summary(metrics_list, out)
    data = json.loads(out.read_text())
    assert data["strategies"][0]["strategy"] == "s1"
