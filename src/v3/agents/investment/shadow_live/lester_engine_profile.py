from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .execution_gate import PortfolioExecutionGate
from .paper_execution_simulator import ShadowLiveConfig

LESTER_ENGINE_PROFILE_VERSION = "lester_engine_v2026_07_05_cap4_single20_gross75"
LESTER_ENGINE_PROFILE_LABEL = "Lester Engine cap4/single20/gross75/vwap-only/tstop21"
LESTER_ENGINE_BUYDAY_ENTRY_ENGINE = "vwap_only"
LESTER_ENGINE_TIME_STOP_DAYS = 21
LESTER_V1_BASELINE_PROFILE_ID = "lester_v1_baseline_cap3_single20_gross45"
LESTER_V1_CONSERVATIVE_PROFILE_ID = "lester_v1_main_cap4_single15_gross60"
LESTER_V1_MAIN_PROFILE_ID = "lester_v1_main_cap4_single20_gross75"
LESTER_V1_CHALLENGER_PROFILE_ID = "lester_v1_challenger_cap4_single20_gross75"


@dataclass(frozen=True)
class LesterCapitalProfile:
    profile_id: str
    profile_role: str
    max_positions: int
    single_name_cap_pct: float
    max_gross_exposure_pct: float
    max_new_buys_per_day: int = 1
    min_cash_buffer_pct: float = 0.0
    allow_negative_cash: bool = False
    broker_order_routed: bool = False
    lane: str = "lester_v1"
    execution_mode: str = "paper_shadow_only"
    paper_only: bool = True
    never_promote_automatically: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "profile_role": self.profile_role,
            "max_positions": self.max_positions,
            "single_name_cap_pct": self.single_name_cap_pct,
            "max_gross_exposure_pct": self.max_gross_exposure_pct,
            "max_new_buys_per_day": self.max_new_buys_per_day,
            "min_cash_buffer_pct": self.min_cash_buffer_pct,
            "allow_negative_cash": self.allow_negative_cash,
            "broker_order_routed": self.broker_order_routed,
            "lane": self.lane,
            "execution_mode": self.execution_mode,
            "paper_only": self.paper_only,
            "never_promote_automatically": self.never_promote_automatically,
        }


LESTER_V1_BASELINE_CAPITAL_PROFILE = LesterCapitalProfile(
    profile_id=LESTER_V1_BASELINE_PROFILE_ID,
    profile_role="baseline",
    max_positions=3,
    single_name_cap_pct=0.20,
    max_gross_exposure_pct=0.45,
)
LESTER_V1_CONSERVATIVE_CAPITAL_PROFILE = LesterCapitalProfile(
    profile_id=LESTER_V1_CONSERVATIVE_PROFILE_ID,
    profile_role="conservative",
    max_positions=4,
    single_name_cap_pct=0.15,
    max_gross_exposure_pct=0.60,
)
LESTER_V1_MAIN_CAPITAL_PROFILE = LesterCapitalProfile(
    profile_id=LESTER_V1_MAIN_PROFILE_ID,
    profile_role="main",
    max_positions=4,
    single_name_cap_pct=0.20,
    max_gross_exposure_pct=0.75,
)
LESTER_V1_CHALLENGER_CAPITAL_PROFILE = LesterCapitalProfile(
    profile_id=LESTER_V1_CHALLENGER_PROFILE_ID,
    profile_role="challenger",
    max_positions=4,
    single_name_cap_pct=0.20,
    max_gross_exposure_pct=0.75,
    never_promote_automatically=True,
)

LESTER_V1_CAPITAL_PROFILES = {
    profile.profile_id: profile
    for profile in (
        LESTER_V1_BASELINE_CAPITAL_PROFILE,
        LESTER_V1_CONSERVATIVE_CAPITAL_PROFILE,
        LESTER_V1_MAIN_CAPITAL_PROFILE,
        LESTER_V1_CHALLENGER_CAPITAL_PROFILE,
    )
}


def get_lester_capital_profile(profile_id: str | None = None) -> LesterCapitalProfile:
    resolved = profile_id or LESTER_V1_MAIN_PROFILE_ID
    try:
        return LESTER_V1_CAPITAL_PROFILES[resolved]
    except KeyError as exc:
        raise ValueError(f"unknown Lester v1 capital profile: {resolved}") from exc


def lester_shadow_live_config(profile_id: str | None = None) -> ShadowLiveConfig:
    profile = get_lester_capital_profile(profile_id)
    return ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        core_position_cap_pct=profile.single_name_cap_pct,
        initial_position_pct=profile.single_name_cap_pct,
        extended_position_cap_pct=profile.single_name_cap_pct,
        extended_alpha_initial_position_pct=profile.single_name_cap_pct,
        initial_probe_rank_mode="first_cluster",
        allow_extended_raw_signal_shadow_probe=False,
    )


def lester_execution_gate(profile_id: str | None = None) -> PortfolioExecutionGate:
    profile = get_lester_capital_profile(profile_id)
    return PortfolioExecutionGate(
        max_new_buys_per_day=profile.max_new_buys_per_day,
        max_concurrent_positions=profile.max_positions,
        max_gross_exposure_pct=profile.max_gross_exposure_pct,
        min_cash_buffer_pct=profile.min_cash_buffer_pct,
    )


def lester_engine_profile_payload(profile_id: str | None = None) -> dict[str, Any]:
    profile = get_lester_capital_profile(profile_id)
    cfg = lester_shadow_live_config(profile.profile_id)
    gate = lester_execution_gate(profile.profile_id)
    return {
        "profile_version": LESTER_ENGINE_PROFILE_VERSION,
        "profile_label": LESTER_ENGINE_PROFILE_LABEL,
        "capital_profile": profile.to_dict(),
        "capital_profile_id": profile.profile_id,
        "profile_id": profile.profile_id,
        "profile_role": profile.profile_role,
        "source": "same-pipeline_frontier_ytd_replay_2026-01-02_to_2026-06-22",
        "observation_window": {
            "trade_start_count": 10,
            "trade_starts": [
                "2026-05-01",
                "2026-05-04",
                "2026-05-05",
                "2026-05-06",
                "2026-05-07",
                "2026-05-08",
                "2026-05-11",
                "2026-05-12",
                "2026-05-13",
                "2026-05-14",
            ],
            "replay_end": "2026-06-16",
        },
        "cadence": cfg.cadence,
        "observation_cadence_minutes": cfg.timestamp_bucket_minutes,
        "trade_judgment_cadence_minutes": cfg.trade_judgment_bucket_minutes,
        "buyday_entry_engine": LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
        "entry_window_mode": "per_ticker_3d",
        "time_stop_days": LESTER_ENGINE_TIME_STOP_DAYS,
        "initial_position_pct": cfg.initial_position_pct,
        "core_position_cap_pct": cfg.core_position_cap_pct,
        "extended_position_pct": cfg.extended_alpha_initial_position_pct,
        "max_new_buys_per_day": gate.max_new_buys_per_day,
        "max_concurrent_positions": gate.max_concurrent_positions,
        "max_gross_exposure_pct": gate.max_gross_exposure_pct,
        "min_cash_buffer_pct": gate.min_cash_buffer_pct,
        "promotion_policy": {
            "baseline_profile": LESTER_V1_BASELINE_PROFILE_ID,
            "conservative_profile": LESTER_V1_CONSERVATIVE_PROFILE_ID,
            "main_paper_profile": LESTER_V1_MAIN_PROFILE_ID,
            "challenger_profile": LESTER_V1_CHALLENGER_PROFILE_ID,
            "challenger_auto_promotion": "forbidden",
            "single_position_25pct": "rejected_by_ts21_replay",
            "single_position_30pct": "rejected_by_tail_risk",
        },
        "validation_summary": {
            "mean_return_pct": 10.67,
            "median_return_pct": 11.01,
            "worst_return_pct": -0.41,
            "best_return_pct": 17.42,
            "worst_drawdown_pct": -10.39,
            "mean_position_profit_factor": 3.147,
            "max_gross_observed_pct": 55.3,
        },
    }
