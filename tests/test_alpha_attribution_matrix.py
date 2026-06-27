from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

_SPEC = importlib.util.spec_from_file_location(
    "alpha_attribution_framework",
    _SRC / "mypeice" / "agents" / "investment" / "alpha_attribution_framework.py",
)
assert _SPEC and _SPEC.loader
alpha = importlib.util.module_from_spec(_SPEC)
sys.modules["alpha_attribution_framework"] = alpha
_SPEC.loader.exec_module(alpha)


def _row(
    *,
    day: str,
    ticker: str,
    final_score: float,
    news_score: float,
    flow_score: float,
    technical_score: float,
    future_return: float,
    alpha_value: float,
) -> dict[str, object]:
    return {
        "date": day,
        "ticker": ticker,
        "final_ranking_score": final_score,
        "score": final_score,
        "thesis_score": news_score,
        "thesis_confidence": news_score / 100.0,
        "news_count": 5 if news_score >= 90 else 1,
        "capital_flow": {
            "score": flow_score,
            "relative_strength_score": flow_score,
            "volume_score": flow_score,
            "theme_rotation_score": flow_score,
            "event_reaction_score": news_score,
        },
        "active_factor_values": {
            "capital_flow_score": flow_score,
            "relative_strength": flow_score,
            "sector_flow": flow_score,
            "industry_flow": flow_score,
            "momentum": flow_score,
        },
        "entry_state_machine": {"entry_score": technical_score},
        "confidence_decomposition": {"entry_quality": technical_score / 20.0},
        "price_features": {
            "return_21d": technical_score / 400.0,
            "volume_ratio_20d": technical_score / 100.0,
        },
        "ranking_components": {
            "event_layer": {"value": news_score},
            "market_structure_layer": {"value": technical_score},
        },
        "rotation_alignment_score": technical_score,
        "quality_adjusted_score": technical_score / 20.0,
        "extension_score": technical_score / 10.0,
        "event_gate": {"allowed": True, "gate": "probe_allowed"},
        "future_return": future_return,
        "future_20d_alpha": alpha_value,
        "benchmark_return": future_return - alpha_value,
    }


def _matrix_rows() -> list[dict[str, object]]:
    return [
        _row(day="2026-01-01", ticker="A1", final_score=90, news_score=95, flow_score=35, technical_score=40, future_return=0.10, alpha_value=0.04),
        _row(day="2026-01-01", ticker="B1", final_score=80, news_score=35, flow_score=95, technical_score=40, future_return=0.03, alpha_value=0.01),
        _row(day="2026-01-01", ticker="C1", final_score=70, news_score=35, flow_score=35, technical_score=95, future_return=-0.01, alpha_value=-0.02),
        _row(day="2026-01-02", ticker="A2", final_score=88, news_score=94, flow_score=35, technical_score=40, future_return=0.09, alpha_value=0.03),
        _row(day="2026-01-02", ticker="B2", final_score=78, news_score=35, flow_score=94, technical_score=40, future_return=0.02, alpha_value=0.0),
        _row(day="2026-01-02", ticker="C2", final_score=68, news_score=35, flow_score=35, technical_score=94, future_return=0.00, alpha_value=-0.01),
    ]


def test_build_module_attribution_matrix_returns_expected_variants_and_losses() -> None:
    report = alpha.build_module_attribution_matrix(_matrix_rows(), top_n=1, random_seed=7)

    assert [row["variant"] for row in report["matrix_rows"]] == list(alpha.MODULE_ATTRIBUTION_VARIANTS)
    assert report["answers"]["who_is_making_money"] == "normal"
    assert report["matrix_rows"][0]["TradeCount"] == 2
    assert report["matrix_rows"][0]["ExcessReturnVsQQQ"] is not None
    assert report["answers"]["removal_loss_vs_normal"]["no_flow"]["excess_loss"] is not None
    assert report["answers"]["independent_of_qqq"]["normal"] is True
    assert report["ranking_table"][0]["variant"] == "normal"
    assert report["ranking_table"][0]["rank_by_excess"] == 1
    assert report["ranking_table"][0]["ExcessReturnVsQQQ"] >= report["ranking_table"][1]["ExcessReturnVsQQQ"]


def test_write_module_attribution_outputs_creates_csv_and_summary(tmp_path) -> None:
    report = alpha.build_module_attribution_matrix(_matrix_rows(), top_n=1, random_seed=7)
    paths = alpha.write_module_attribution_outputs(report, out_dir=tmp_path)

    assert paths["matrix_csv"].exists()
    assert paths["ranking_csv"].exists()
    assert paths["summary_md"].exists()
    assert paths["matrix_json"].exists()

    with paths["matrix_csv"].open() as fh:
        rows = list(csv.DictReader(fh))
    assert rows
    assert rows[0]["variant"] == "normal"
    assert "ExcessReturnVsQQQ" in rows[0]
    assert "Who is making money" in paths["summary_md"].read_text()
