"""v3-AV execution capital profile — selector-spec §14 rung 2 (shadow_positions).

Design: docs/superpowers/specs/2026-07-28-v3-av-entry-sizing-exit-design.md §4

Same capacity discipline as the Lester V1 main profile (cap1 / concurrent4 /
single20) with gross tightened 0.75 → 0.70. The V1 dataclass and gate types are
reused rather than re-declared so the two lanes stay directly comparable; only
the values and the lane label differ.

Note the deliberate consequence recorded in spec §4.2 (and unchanged by the
2026-08-22 capacity raise to 8): n x 20% > 70%, so `max_positions` is nominal
for full-size entries — the gross cap binds first. The raise exists for the
PEAD drift book, whose STARTER entries are quarters (5% each), so eight of
them fit inside the same gross cap.
"""

from __future__ import annotations

from v3.agents.investment.shadow_live.execution_gate import PortfolioExecutionGate
from v3.agents.investment.shadow_live.lester_engine_profile import LesterCapitalProfile
from v3.agents.investment.shadow_live.paper_execution_simulator import ShadowLiveConfig

from .lane import V3_LANE_NAME

V3_AV_PROFILE_ID = "v3_av_cap8_concurrent8_single20_gross70"

# spec §5.1 leg A — disaster brake, not a stock-picking tool. At a 20% position
# this caps one trade's loss at 3% of notional. Deliberately wide: event-driven
# post-event volatility is large, and a tight stop is scratched out by normal
# noise. Hard-stop losers were measured to be indistinguishable ex ante
# (WEAK_DIAGNOSTIC), so this is priced as insurance.
V3_AV_HARD_STOP_PCT = 0.15

V3_AV_CAPITAL_PROFILE = LesterCapitalProfile(
    profile_id=V3_AV_PROFILE_ID,
    profile_role="v3_av_shadow_positions",
    max_positions=8,
    single_name_cap_pct=0.20,
    max_gross_exposure_pct=0.70,
    # 2026-08-26 user decision: the one-buy-per-day ramp is removed — set to
    # max_positions so it never binds; concurrency/exposure caps carry the
    # risk limits. (The June "1→2 is robustly negative" verdict was measured
    # on the old 74-pool engine, a different lane; it is not evidence here.)
    max_new_buys_per_day=8,
    lane=V3_LANE_NAME,
)


def v3_av_shadow_live_config(notional: float) -> ShadowLiveConfig:
    profile = V3_AV_CAPITAL_PROFILE
    return ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        paper_account_notional=float(notional),
        core_position_cap_pct=profile.single_name_cap_pct,
        initial_position_pct=profile.single_name_cap_pct,
        extended_position_cap_pct=profile.single_name_cap_pct,
        extended_alpha_initial_position_pct=profile.single_name_cap_pct,
        initial_probe_rank_mode="first_cluster",
        allow_extended_raw_signal_shadow_probe=False,
        # spec §4.3: the QQQ 200dma market-level pause is portable; the
        # short-term thresholds were calibrated on the 74-name pool and are not.
        risk_off_pause_enabled=True,
        short_term_risk_off_enabled=False,
    )


def v3_av_execution_gate() -> PortfolioExecutionGate:
    profile = V3_AV_CAPITAL_PROFILE
    return PortfolioExecutionGate(
        max_new_buys_per_day=profile.max_new_buys_per_day,
        max_concurrent_positions=profile.max_positions,
        max_gross_exposure_pct=profile.max_gross_exposure_pct,
        min_cash_buffer_pct=profile.min_cash_buffer_pct,
    )
