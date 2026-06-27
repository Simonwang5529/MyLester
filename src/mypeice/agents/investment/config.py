"""Investment agent configuration — single source of truth for tunable parameters.

RiskProfile controls how aggressively the agent deploys capital each month.
The three named levels map to concrete position-sizing constraints so the
dashboard and simulator always read from one place.

Aggressiveness scale:
  conservative  — preserve capital, slow deployment, tight stops
  moderate      — balanced, 10% monthly max, 10% per position
  aggressive    — max growth mode, 20% monthly, 20% per position (your current setting)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from mypeice.agents.investment.alpha_backtest import SimConfig

# ── Legacy weight config (kept for backward compatibility) ─────────────────────

DEFAULT_TARGET_WEIGHTS = {
    "QQQ":   0.40,
    "NVDA":  0.25,
    "MSFT":  0.20,
    "GOOGL": 0.15,
}

CORE_ANCHOR_WEIGHTS = {
    "QQQ":  0.35,
    "NVDA": 0.20,
    "MSFT": 0.15,
}

DYNAMIC_MAIN_WEIGHT = 0.15
DYNAMIC_MAIN_SLOTS = 1
DYNAMIC_SLEEVE_WEIGHT = 0.15
DYNAMIC_SLEEVE_SLOTS = 3

# ── Risk profile ───────────────────────────────────────────────────────────────

AggressivenessLevel = Literal["conservative", "moderate", "aggressive"]


@dataclass(frozen=True)
class RiskProfile:
    """All position-sizing and deployment constraints for one aggressiveness level.

    Attributes:
        level               : human-readable name
        monthly_deploy_pct  : max fraction of total portfolio to deploy in one month
                              (e.g. 0.20 = never spend more than 20% of equity in one month)
        max_position_pct    : single-position hard cap as fraction of total equity
        gem_allocation_pct  : max fraction of total equity in alpha-lab / gems combined
        stop_loss_pct       : per-trade stop-loss threshold (None = no stop)
        regime_filter_pct   : block new entries when QQQ trailing 20d return < this
                              (None = no regime filter)
        slippage_bps        : assumed round-trip slippage cost in basis points
        label               : short display label for dashboard
    """
    level:               AggressivenessLevel
    monthly_deploy_pct:  float         # 0.0 – 1.0
    max_position_pct:    float         # 0.0 – 1.0
    gem_allocation_pct:  float         # 0.0 – 1.0  (alpha-lab total cap)
    stop_loss_pct:       float | None  # e.g. 0.15 → exit at -15%
    regime_filter_pct:   float | None  # e.g. -0.05 → skip when QQQ -5% trailing
    slippage_bps:        int           # round-trip cost proxy
    label:               str           # display string


# ── Three named presets ────────────────────────────────────────────────────────

RISK_PROFILES: dict[AggressivenessLevel, RiskProfile] = {
    "conservative": RiskProfile(
        level              = "conservative",
        monthly_deploy_pct = 0.05,    # deploy at most 5% of equity per month
        max_position_pct   = 0.10,    # no single position > 10%
        gem_allocation_pct = 0.05,    # alpha lab capped at 5% of total
        stop_loss_pct      = 0.10,    # hard stop at -10%
        regime_filter_pct  = -0.03,   # pause when QQQ down >3% trailing 20d
        slippage_bps       = 30,
        label              = "Conservative (5% / mo)",
    ),
    "moderate": RiskProfile(
        level              = "moderate",
        monthly_deploy_pct = 0.10,    # up to 10% per month
        max_position_pct   = 0.10,    # 10% per position
        gem_allocation_pct = 0.10,    # alpha lab up to 10%
        stop_loss_pct      = 0.15,    # stop at -15%
        regime_filter_pct  = -0.05,   # pause when QQQ down >5%
        slippage_bps       = 20,
        label              = "Moderate (10% / mo)",
    ),
    "aggressive": RiskProfile(
        level              = "aggressive",
        monthly_deploy_pct = 0.20,    # up to 20% per month — your current max
        max_position_pct   = 0.20,    # 20% per position ($1K hard cap at $5K)
        gem_allocation_pct = 0.15,    # alpha lab up to 15%
        stop_loss_pct      = 0.20,    # wider stop — room for volatility
        regime_filter_pct  = -0.08,   # only pause in severe drawdowns
        slippage_bps       = 10,
        label              = "Aggressive (20% / mo)",
    ),
}

# ── Active profile (change this line to switch globally) ──────────────────────

ACTIVE_RISK_LEVEL: AggressivenessLevel = "aggressive"


def get_risk_profile(level: AggressivenessLevel | None = None) -> RiskProfile:
    """Return the RiskProfile for the given level, defaulting to ACTIVE_RISK_LEVEL."""
    return RISK_PROFILES[level or ACTIVE_RISK_LEVEL]


def risk_profile_to_sim_config(profile: RiskProfile) -> SimConfig:
    """Convert a RiskProfile into an alpha_backtest.SimConfig for portfolio simulation."""
    from mypeice.agents.investment.alpha_backtest import SimConfig
    return SimConfig(
        max_position_pct   = profile.max_position_pct,
        stop_loss_pct      = profile.stop_loss_pct,
        regime_filter_pct  = profile.regime_filter_pct,
        slippage_bps       = profile.slippage_bps,
        use_tier_costs     = True,
        label              = profile.level,
    )


def risk_profile_summary(profile: RiskProfile | None = None) -> dict:
    """Return a dashboard-ready summary dict for the active risk profile."""
    p = profile or get_risk_profile()
    return {
        "level":               p.level,
        "label":               p.label,
        "monthly_deploy_pct":  p.monthly_deploy_pct,
        "monthly_deploy_label": f"{p.monthly_deploy_pct:.0%} / month max",
        "max_position_pct":    p.max_position_pct,
        "max_position_label":  f"{p.max_position_pct:.0%} per position",
        "gem_allocation_pct":  p.gem_allocation_pct,
        "gem_allocation_label": f"{p.gem_allocation_pct:.0%} alpha-lab cap",
        "stop_loss_pct":       p.stop_loss_pct,
        "stop_loss_label":     f"{p.stop_loss_pct:.0%} stop-loss" if p.stop_loss_pct else "no stop",
        "regime_filter_label": (
            f"pause when QQQ < {p.regime_filter_pct:.0%}" if p.regime_filter_pct is not None
            else "no regime filter"
        ),
    }


# ── Alpha-lab phase ────────────────────────────────────────────────────────────

# Default max loss per trade as a fraction of total account equity
ACCOUNT_RISK_PCT: float = 0.0075  # 0.75% of account per trade


@dataclass(frozen=True)
class AlphaLabPhase:
    """Tracks which phase of the alpha-lab budget the portfolio is in.

    The alpha-lab budget is structured in three phases, each allowing progressively
    higher allocation to small-cap gem research. Advancement between phases is gated
    by closing a minimum number of trades and elapsed calendar days.

    Attributes:
        phase                  : phase number (1, 2, or 3)
        gem_allocation_pct     : budget cap as fraction of total equity for this phase
        label                  : human-readable label (e.g. "Phase 1 (5%)")
        closed_trades_required : minimum number of closed trades to qualify for next phase
        calendar_days_required : minimum calendar days to qualify for next phase
    """
    phase:                   int
    gem_allocation_pct:      float
    label:                   str
    closed_trades_required:  int
    calendar_days_required:  int


# ── Three alpha-lab phase presets ──────────────────────────────────────────────

ALPHA_LAB_PHASES: dict[int, AlphaLabPhase] = {
    1: AlphaLabPhase(
        phase=1,
        gem_allocation_pct=0.05,
        label="Phase 1 (5%)",
        closed_trades_required=10,
        calendar_days_required=60,
    ),
    2: AlphaLabPhase(
        phase=2,
        gem_allocation_pct=0.10,
        label="Phase 2 (10%)",
        closed_trades_required=10,
        calendar_days_required=60,
    ),
    3: AlphaLabPhase(
        phase=3,
        gem_allocation_pct=0.15,
        label="Phase 3 (15%)",
        closed_trades_required=10,
        calendar_days_required=60,
    ),
}

# ── Active phase (change this line to advance the alpha-lab experiment) ────────

ACTIVE_ALPHA_LAB_PHASE: int = 1


def get_alpha_lab_phase(phase: int | None = None) -> AlphaLabPhase:
    """Return the AlphaLabPhase for the given phase number, defaulting to ACTIVE_ALPHA_LAB_PHASE."""
    return ALPHA_LAB_PHASES[phase or ACTIVE_ALPHA_LAB_PHASE]
