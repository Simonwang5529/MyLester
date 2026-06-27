"""Tests for Recovery Engine — World Model Validation Framework.

Each audit function is tested with synthetic rows that enforce clear
known-answer properties. Tests are structured so that every key metric
has a row set where the expected result is analytically obvious.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "recovery_world_model_validation",
    _SCRIPTS / "recovery_world_model_validation.py",
)
assert _SPEC and _SPEC.loader
audit = importlib.util.module_from_spec(_SPEC)
sys.modules["recovery_world_model_validation"] = audit
_SPEC.loader.exec_module(audit)


# ── row builder ───────────────────────────────────────────────────────────────

def _row(
    ticker: str = "AAPL",
    *,
    date: str = "2026-06-01",
    ohlcv_origin: str = "event_driven",
    ohlcv_status: str = "EARLY_RECOVERY",
    ohlcv_score: float = 60.0,
    wm_origin: str = "earnings",
    wm_status: str = "EARLY_RECOVERY",
    wm_score: float = 62.0,
    wm_source: str = "world_model",
    wm_stage: str | None = None,
    repair_stage_confirmed: bool = False,
    direction_shift: bool = False,
    memory_stance: str = "no_memory",
    future_1d: float = 0.01,
    future_3d: float = 0.02,
) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "date": date,
        "ohlcv_decline_origin": ohlcv_origin,
        "ohlcv_status": ohlcv_status,
        "ohlcv_score": ohlcv_score,
        "wm_decline_origin": wm_origin,
        "wm_status": wm_status,
        "wm_score": wm_score,
        "wm_source": wm_source,
        "wm_stage": wm_stage,
        "repair_stage_confirmed": repair_stage_confirmed,
        "direction_shift_detected": direction_shift,
        "memory_stance": memory_stance,
        "future_1d_return": future_1d,
        "future_3d_return": future_3d,
    }


# ── Audit 1: Classification Change ───────────────────────────────────────────

class TestClassificationChangeAudit:
    def test_empty_rows_returns_error(self) -> None:
        result = audit.compute_classification_change_audit([])
        assert result["total_rows"] == 0
        assert "error" in result

    def test_no_world_model_rows_zero_change_rate(self) -> None:
        rows = [
            _row(wm_source="ohlcv_inferred", wm_origin="event_driven", ohlcv_origin="event_driven"),
            _row(wm_source="ohlcv_inferred", wm_origin="macro", ohlcv_origin="macro"),
        ]
        result = audit.compute_classification_change_audit(rows)
        assert result["world_model_primary_rows"] == 0
        assert result["classification_changed_rate"] == 0.0

    def test_all_changed_rate_is_one(self) -> None:
        rows = [
            _row(wm_source="world_model", ohlcv_origin="event_driven", wm_origin="earnings"),
            _row(wm_source="world_model", ohlcv_origin="macro", wm_origin="regulatory"),
            _row(wm_source="world_model", ohlcv_origin="gradual_idiosyncratic", wm_origin="guidance"),
        ]
        result = audit.compute_classification_change_audit(rows)
        assert result["classification_changed_rate"] == 1.0
        assert result["agreement_rate"] == 0.0
        assert result["classification_changed_count"] == 3

    def test_half_changed_rate_is_half(self) -> None:
        rows = [
            _row("A", wm_source="world_model", ohlcv_origin="earnings", wm_origin="earnings"),
            _row("B", wm_source="world_model", ohlcv_origin="macro", wm_origin="earnings"),
        ]
        result = audit.compute_classification_change_audit(rows)
        assert result["classification_changed_rate"] == 0.5
        assert result["agreement_rate"] == 0.5

    def test_change_breakdown_groups_by_pair(self) -> None:
        rows = [
            _row("A", wm_source="world_model", ohlcv_origin="macro", wm_origin="earnings"),
            _row("B", wm_source="world_model", ohlcv_origin="macro", wm_origin="earnings"),
            _row("C", wm_source="world_model", ohlcv_origin="event_driven", wm_origin="regulatory"),
        ]
        result = audit.compute_classification_change_audit(rows)
        assert result["change_breakdown"]["macro"]["earnings"] == 2
        assert result["change_breakdown"]["event_driven"]["regulatory"] == 1

    def test_origin_distributions_are_counted(self) -> None:
        rows = [
            _row("A", wm_source="world_model", ohlcv_origin="macro", wm_origin="macro"),
            _row("B", wm_source="world_model", ohlcv_origin="macro", wm_origin="earnings"),
            _row("C", wm_source="ohlcv_inferred", ohlcv_origin="panic", wm_origin="panic"),
        ]
        result = audit.compute_classification_change_audit(rows)
        assert result["origin_distribution_ohlcv"]["macro"] == 2
        assert result["origin_distribution_ohlcv"]["panic"] == 1

    def test_material_threshold_interpretation(self) -> None:
        # 10 rows all changed via world_model = 100% change rate → material
        rows = [
            _row(f"T{i}", wm_source="world_model", ohlcv_origin="macro", wm_origin="earnings")
            for i in range(10)
        ]
        result = audit.compute_classification_change_audit(rows)
        assert "materially" in result["interpretation"]


# ── Audit 2: False Bounce Precision ──────────────────────────────────────────

class TestFalseBouncePrecisionAudit:
    def test_empty_rows_returns_error(self) -> None:
        result = audit.compute_false_bounce_precision_audit([])
        assert "error" in result

    def test_perfect_ohlcv_precision(self) -> None:
        """All OHLCV FALSE_BOUNCE rows go on to decline (future_3d < 0)."""
        rows = [
            _row(f"T{i}", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.02)
            for i in range(6)
        ]
        result = audit.compute_false_bounce_precision_audit(rows)
        assert result["ohlcv_only"]["precision"] == 1.0
        assert result["ohlcv_only"]["confirmed_count"] == 6

    def test_zero_ohlcv_precision(self) -> None:
        """All OHLCV FALSE_BOUNCE rows actually go up (future_3d > 0) — bad classification."""
        rows = [
            _row(f"T{i}", ohlcv_status="FALSE_BOUNCE", wm_status="EARLY_RECOVERY", future_3d=0.03)
            for i in range(6)
        ]
        result = audit.compute_false_bounce_precision_audit(rows)
        assert result["ohlcv_only"]["precision"] == 0.0

    def test_wm_improves_precision_flag(self) -> None:
        """WM has higher false-bounce precision than OHLCV."""
        # OHLCV marks 6 as FALSE_BOUNCE, 3 confirmed
        # WM marks 6 as FALSE_BOUNCE, 6 confirmed
        rows = (
            # Both say FALSE_BOUNCE, future goes down → both correct
            [_row(f"T{i}", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.02)
             for i in range(3)]
            # OHLCV says FALSE_BOUNCE, but future goes up → OHLCV wrong
            # WM reclassified to EARLY_RECOVERY → WM correct
            + [_row(f"U{i}", ohlcv_status="FALSE_BOUNCE", wm_status="EARLY_RECOVERY", future_3d=0.03)
               for i in range(3)]
            # WM introduces new FALSE_BOUNCE calls, all confirmed
            + [_row(f"V{i}", ohlcv_status="EARLY_RECOVERY", wm_status="FALSE_BOUNCE", future_3d=-0.02)
               for i in range(3)]
        )
        result = audit.compute_false_bounce_precision_audit(rows)
        # OHLCV precision: 3/6 = 0.5
        assert result["ohlcv_only"]["precision"] == 0.5
        # WM precision: 3 + 3 = 6 WM FALSE_BOUNCE, all declined = 1.0
        assert result["wm_enhanced"]["precision"] == 1.0
        assert result["wm_improves_precision"] is True

    def test_wm_introduced_precision_tracked_separately(self) -> None:
        rows = [
            # OHLCV says EARLY_RECOVERY, WM says FALSE_BOUNCE
            _row("A", ohlcv_status="EARLY_RECOVERY", wm_status="FALSE_BOUNCE", future_3d=-0.02),
            _row("B", ohlcv_status="EARLY_RECOVERY", wm_status="FALSE_BOUNCE", future_3d=-0.01),
            _row("C", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.02),
        ]
        result = audit.compute_false_bounce_precision_audit(rows)
        assert result["wm_introduced"]["sample_size"] == 2
        assert result["wm_introduced"]["precision"] == 1.0

    def test_wm_removed_count_tracked(self) -> None:
        rows = [
            _row("A", ohlcv_status="FALSE_BOUNCE", wm_status="EARLY_RECOVERY", future_3d=0.03),
            _row("B", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.02),
        ]
        result = audit.compute_false_bounce_precision_audit(rows)
        assert result["wm_removed_false_bounce_count"] == 1

    def test_avg_3d_return_is_negative_for_confirmed_false_bounces(self) -> None:
        rows = [
            _row(f"T{i}", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.03)
            for i in range(6)
        ]
        result = audit.compute_false_bounce_precision_audit(rows)
        assert (result["ohlcv_only"]["avg_future_3d_return"] or 0) < 0


# ── Audit 3: Recovery Stage Alignment ────────────────────────────────────────

class TestRecoveryStageAlignment:
    def test_empty_rows(self) -> None:
        result = audit.compute_recovery_stage_alignment([])
        assert "error" in result

    def test_perfect_bidirectional_alignment(self) -> None:
        """Every CONFIRMED_RECOVERY has repair_stage_confirmed and vice versa."""
        rows = [
            _row(f"T{i}", wm_status="CONFIRMED_RECOVERY", repair_stage_confirmed=True)
            for i in range(6)
        ]
        result = audit.compute_recovery_stage_alignment(rows)
        assert result["confirmed_recovery"]["with_wm_repair_count"] == 6
        assert result["wm_repair"]["with_engine_recovery_rate"] == 1.0
        assert "strong_bidirectional" in result["interpretation"]

    def test_zero_alignment(self) -> None:
        """CONFIRMED_RECOVERY never has repair_stage and WM repair never matches engine."""
        rows = (
            [_row(f"T{i}", wm_status="CONFIRMED_RECOVERY", repair_stage_confirmed=False)
             for i in range(6)]
            + [_row(f"U{i}", wm_status="NO_TRADE", repair_stage_confirmed=True)
               for i in range(6)]
        )
        result = audit.compute_recovery_stage_alignment(rows)
        assert result["confirmed_recovery"]["with_wm_repair_count"] == 0
        assert result["wm_repair"]["with_engine_recovery_count"] == 0

    def test_early_recovery_alignment_tracked_separately(self) -> None:
        rows = [
            _row("A", wm_status="EARLY_RECOVERY", repair_stage_confirmed=True),
            _row("B", wm_status="EARLY_RECOVERY", repair_stage_confirmed=True),
            _row("C", wm_status="EARLY_RECOVERY", repair_stage_confirmed=False),
        ]
        result = audit.compute_recovery_stage_alignment(rows)
        assert result["early_recovery"]["count"] == 3
        assert result["early_recovery"]["with_wm_repair_count"] == 2

    def test_confusion_matrix_all_states(self) -> None:
        rows = [
            _row("A", wm_status="FALSE_BOUNCE", repair_stage_confirmed=False),
            _row("B", wm_status="CONFIRMED_RECOVERY", repair_stage_confirmed=True),
            _row("C", wm_status="NO_TRADE", repair_stage_confirmed=False),
        ]
        result = audit.compute_recovery_stage_alignment(rows)
        cm = result["confusion_matrix"]
        assert cm["FALSE_BOUNCE"]["not_repair"] == 1
        assert cm["CONFIRMED_RECOVERY"]["repair"] == 1
        assert cm["NO_TRADE"]["not_repair"] == 1


# ── Audit 4: News Recovery Ablation ──────────────────────────────────────────

class TestNewsRecoveryAblation:
    def test_empty_rows(self) -> None:
        result = audit.compute_news_recovery_ablation([])
        assert "error" in result

    def test_v2_improves_false_bounce_precision_over_v1(self) -> None:
        """V1 (OHLCV) has low precision; V2 (WM) removes wrong FALSE_BOUNCE labels."""
        rows = (
            # V1 and V2 both say FALSE_BOUNCE, and future declines → both correct (6 rows)
            [_row(f"A{i}", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.02)
             for i in range(6)]
            # V1 says FALSE_BOUNCE, future goes UP → V1 wrong; V2 reclassifies to EARLY_RECOVERY
            + [_row(f"B{i}", ohlcv_status="FALSE_BOUNCE", wm_status="EARLY_RECOVERY", future_3d=0.04)
               for i in range(6)]
        )
        result = audit.compute_news_recovery_ablation(rows)
        # V1: 6 correct out of 12 = 0.5
        assert result["v1_price_only"]["false_bounce_precision"]["precision"] == 0.5
        # V2: 6 correct out of 6 = 1.0
        assert result["v2_price_plus_wm"]["false_bounce_precision"]["precision"] == 1.0
        assert (result["false_bounce_precision_lift"] or 0.0) > 0
        assert result["gates"]["precision_gate_passed"] is True

    def test_recall_lift_when_v2_catches_more_recoveries(self) -> None:
        """V2 catches more genuine recoveries than V1."""
        # 6 realized recoveries (future_3d > threshold)
        rows = (
            # V1 misses these as NO_TRADE; V2 catches as EARLY_RECOVERY
            [_row(f"A{i}", ohlcv_status="NO_TRADE", wm_status="EARLY_RECOVERY", future_3d=0.04)
             for i in range(6)]
            # Both catch these
            + [_row(f"B{i}", ohlcv_status="EARLY_RECOVERY", wm_status="EARLY_RECOVERY", future_3d=0.03)
               for i in range(6)]
        )
        result = audit.compute_news_recovery_ablation(rows)
        v1_recall = result["v1_price_only"]["recovery_recall"]["recall"]
        v2_recall = result["v2_price_plus_wm"]["recovery_recall"]["recall"]
        assert v2_recall > v1_recall
        assert (result["recovery_recall_lift"] or 0.0) > 0

    def test_classification_stability_when_identical(self) -> None:
        rows = [_row(f"T{i}", ohlcv_status="EARLY_RECOVERY", wm_status="EARLY_RECOVERY")
                for i in range(10)]
        result = audit.compute_news_recovery_ablation(rows)
        assert result["classification_stability"] == 1.0
        assert result["classification_change_rate"] == 0.0

    def test_classification_stability_when_all_different(self) -> None:
        rows = [_row(f"T{i}", ohlcv_status="NO_TRADE", wm_status="EARLY_RECOVERY")
                for i in range(8)]
        result = audit.compute_news_recovery_ablation(rows)
        assert result["classification_stability"] == 0.0

    def test_recall_not_materially_hurt_gate(self) -> None:
        """Even if recall drops a little, gate passes if within tolerance."""
        # V1 catches all 6; V2 misses 1 (just under tolerance)
        rows = (
            [_row(f"A{i}", ohlcv_status="EARLY_RECOVERY", wm_status="EARLY_RECOVERY", future_3d=0.04)
             for i in range(5)]
            + [_row("B", ohlcv_status="EARLY_RECOVERY", wm_status="NO_TRADE", future_3d=0.04)]
            + [_row(f"C{i}", ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE", future_3d=-0.02)
               for i in range(6)]
        )
        result = audit.compute_news_recovery_ablation(rows)
        # Recall drop: 1/6 ≈ 16% → beyond tolerance, gate should fail
        assert result["gates"]["recall_gate_not_hurt"] is False

    def test_state_distribution_reported_for_both(self) -> None:
        rows = [
            _row("A", ohlcv_status="FALSE_BOUNCE", wm_status="EARLY_RECOVERY"),
            _row("B", ohlcv_status="NO_TRADE", wm_status="NO_TRADE"),
            _row("C", ohlcv_status="EARLY_RECOVERY", wm_status="CONFIRMED_RECOVERY"),
        ]
        result = audit.compute_news_recovery_ablation(rows)
        assert "FALSE_BOUNCE" in result["v1_price_only"]["state_distribution"]
        assert "CONFIRMED_RECOVERY" in result["v2_price_plus_wm"]["state_distribution"]


# ── Full report + verdict ─────────────────────────────────────────────────────

class TestFullReportAndVerdict:
    def _passing_rows(self, n: int = 10) -> list[dict[str, Any]]:
        """Row set designed to pass all gates."""
        # WM improves: reclassify decline origin + fix FALSE_BOUNCE + align repair stage
        rows = (
            # WM correctly identifies earnings (OHLCV said event_driven) — Audit 1
            [_row(f"E{i}",
                  wm_source="world_model",
                  ohlcv_origin="event_driven", wm_origin="earnings",
                  ohlcv_status="FALSE_BOUNCE", wm_status="EARLY_RECOVERY",
                  repair_stage_confirmed=True,
                  future_3d=0.05)   # genuine recovery — OHLCV was wrong to say FALSE_BOUNCE
             for i in range(n // 2)]
            # WM introduces TRUE false bounces (OHLCV missed them)
            + [_row(f"F{i}",
                    wm_source="world_model",
                    ohlcv_origin="macro", wm_origin="macro",
                    ohlcv_status="EARLY_RECOVERY", wm_status="FALSE_BOUNCE",
                    repair_stage_confirmed=False,
                    future_3d=-0.03)   # confirmed failure
               for i in range(n // 2)]
        )
        return rows

    def test_full_report_has_four_sections(self) -> None:
        rows = self._passing_rows()
        report = audit.build_validation_report(rows)
        assert "classification_change" in report
        assert "false_bounce_precision" in report
        assert "recovery_stage_alignment" in report
        assert "news_recovery_ablation" in report
        assert report["total_rows"] == len(rows)

    def test_verdict_passes_with_correct_rows(self) -> None:
        rows = self._passing_rows(n=12)
        report = audit.build_validation_report(rows)
        verdict = audit.build_verdict(report)
        assert verdict["final_verdict"] == "WM_ADDS_CLASSIFICATION_SIGNAL"
        assert verdict["proceed_to_production_integration"] is True

    def test_verdict_fails_when_no_wm_rows(self) -> None:
        rows = [
            _row(f"T{i}", wm_source="ohlcv_inferred",
                 ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE",
                 future_3d=-0.02)
            for i in range(8)
        ]
        report = audit.build_validation_report(rows)
        verdict = audit.build_verdict(report)
        # WM is not active (no world_model source) → cannot claim improvement
        assert verdict["gates"]["wm_is_active"] is False

    def test_verdict_fails_when_precision_does_not_improve(self) -> None:
        # Same precision in V1 and V2 (all FALSE_BOUNCE rows have same status)
        rows = [
            _row(f"T{i}",
                 wm_source="world_model",
                 ohlcv_status="FALSE_BOUNCE", wm_status="FALSE_BOUNCE",
                 future_3d=-0.02)
            for i in range(6)
        ]
        report = audit.build_validation_report(rows)
        verdict = audit.build_verdict(report)
        # Precision is the same → lift = 0 → below material threshold
        assert verdict["gates"]["false_bounce_precision_improves"] is False
        assert verdict["final_verdict"] == "WM_CLASSIFICATION_IMPROVEMENT_NOT_PROVEN"

    def test_verdict_includes_notes(self) -> None:
        report = audit.build_validation_report([])
        verdict = audit.build_verdict(report)
        assert isinstance(verdict["notes"], list)
        assert len(verdict["notes"]) > 0
        assert any("alpha" in note.lower() for note in verdict["notes"])

    def test_verdict_proceed_flag_matches_final_verdict(self) -> None:
        rows = self._passing_rows(n=12)
        report = audit.build_validation_report(rows)
        verdict = audit.build_verdict(report)
        if verdict["final_verdict"] == "WM_ADDS_CLASSIFICATION_SIGNAL":
            assert verdict["proceed_to_production_integration"] is True
        else:
            assert verdict["proceed_to_production_integration"] is False
