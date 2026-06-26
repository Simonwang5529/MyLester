"""Tests for investment configuration — risk profiles and alpha-lab phases."""
import pytest
from mypeice.agents.investment.config import (
    ACCOUNT_RISK_PCT,
    ACTIVE_ALPHA_LAB_PHASE,
    ALPHA_LAB_PHASES,
    AlphaLabPhase,
    get_alpha_lab_phase,
)


def test_account_risk_pct():
    """Verify default account risk percentage is 0.75% (0.0075)."""
    assert ACCOUNT_RISK_PCT == 0.0075


def test_alpha_lab_phase_1():
    """Verify Phase 1 allocation is 5%."""
    phase = get_alpha_lab_phase(1)
    assert phase.phase == 1
    assert phase.gem_allocation_pct == 0.05
    assert phase.label == "Phase 1 (5%)"
    assert phase.closed_trades_required == 10
    assert phase.calendar_days_required == 60


def test_alpha_lab_phase_2():
    """Verify Phase 2 allocation is 10%."""
    phase = get_alpha_lab_phase(2)
    assert phase.phase == 2
    assert phase.gem_allocation_pct == 0.10
    assert phase.label == "Phase 2 (10%)"
    assert phase.closed_trades_required == 10
    assert phase.calendar_days_required == 60


def test_alpha_lab_phase_3():
    """Verify Phase 3 allocation is 15%."""
    phase = get_alpha_lab_phase(3)
    assert phase.phase == 3
    assert phase.gem_allocation_pct == 0.15
    assert phase.label == "Phase 3 (15%)"
    assert phase.closed_trades_required == 10
    assert phase.calendar_days_required == 60


def test_get_alpha_lab_phase_default():
    """Verify get_alpha_lab_phase() defaults to ACTIVE_ALPHA_LAB_PHASE."""
    phase = get_alpha_lab_phase()
    expected = get_alpha_lab_phase(ACTIVE_ALPHA_LAB_PHASE)
    assert phase == expected
    assert phase.phase == ACTIVE_ALPHA_LAB_PHASE


def test_alpha_lab_phases_dict():
    """Verify ALPHA_LAB_PHASES dict contains all three phases."""
    assert len(ALPHA_LAB_PHASES) == 3
    assert all(isinstance(p, AlphaLabPhase) for p in ALPHA_LAB_PHASES.values())
    assert set(ALPHA_LAB_PHASES.keys()) == {1, 2, 3}


def test_alpha_lab_phase_frozen():
    """Verify AlphaLabPhase instances are immutable."""
    phase = get_alpha_lab_phase(1)
    with pytest.raises(Exception):  # dataclass(frozen=True) raises FrozenInstanceError
        phase.gem_allocation_pct = 0.20
