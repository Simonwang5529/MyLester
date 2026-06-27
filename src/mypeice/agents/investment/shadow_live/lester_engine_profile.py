from __future__ import annotations

from typing import Any

from .execution_gate import PortfolioExecutionGate
from .paper_execution_simulator import ShadowLiveConfig

LESTER_ENGINE_PROFILE_VERSION = "lester_engine_v2026_06_17_cap3_vwap_ts21"
LESTER_ENGINE_PROFILE_LABEL = "Lester Engine cap3/vwap-only/tstop21"
LESTER_ENGINE_BUYDAY_ENTRY_ENGINE = "vwap_only"
LESTER_ENGINE_TIME_STOP_DAYS = 21
LESTER_ENGINE_ROLE_LABELS = {
    "rotation": "Rotation",
    "hold_primary_defensive": "Hold Primary Defensive",
}


def lester_shadow_live_config() -> ShadowLiveConfig:
    return ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        core_position_cap_pct=0.20,
        initial_position_pct=0.20,
        extended_position_cap_pct=0.15,
        extended_alpha_initial_position_pct=0.15,
        initial_probe_rank_mode="first_cluster",
        allow_extended_raw_signal_shadow_probe=False,
    )


def lester_execution_gate() -> PortfolioExecutionGate:
    return PortfolioExecutionGate(
        max_new_buys_per_day=1,
        max_concurrent_positions=3,
        max_gross_exposure_pct=0.45,
        min_cash_buffer_pct=0.0,
    )


def lester_engine_role_label(engine_role: str | None) -> str:
    return LESTER_ENGINE_ROLE_LABELS.get(str(engine_role or "rotation"), "Rotation")


def lester_engine_profile_payload(config: ShadowLiveConfig | None = None) -> dict[str, Any]:
    cfg = config or lester_shadow_live_config()
    gate = lester_execution_gate()
    return {
        "profile_version": LESTER_ENGINE_PROFILE_VERSION,
        "profile_label": LESTER_ENGINE_PROFILE_LABEL,
        "source": "same-engine_30m_replay_2026-05-01_to_2026-06-16",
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
        "engine_role": cfg.engine_role,
        "engine_role_label": lester_engine_role_label(cfg.engine_role),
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
            "cap6": "risk_on_aggressive_profile_only",
            "cap4": "not_default_fixed_slot",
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
