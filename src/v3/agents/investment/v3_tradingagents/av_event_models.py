"""Schemas, enums, and time-discipline rules for the AV event selector (v1.1).

Spec: docs/superpowers/specs/2026-07-27-v3-av-event-selector-design.md §2, §7, §10.
Pure data + pure functions; no I/O here.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

AV_SELECTOR_POLICY = "v3_av_event_selector_v1_1"

FAMILY_REVISION = "revision_shock"
FAMILY_EARNINGS = "earnings_event"
FAMILY_NEWS = "news_shock"
FAMILIES = (FAMILY_REVISION, FAMILY_EARNINGS, FAMILY_NEWS)

# §8.3 — data-quality reasons must be typed, never a generic "missing_data".
DQ_NOT_COVERED = "not_covered_by_vendor"
DQ_ENDPOINT_ERROR = "endpoint_error"
DQ_RATE_LIMITED = "rate_limited"
DQ_STALE_CACHE = "stale_cache"
DQ_INSUFFICIENT_HISTORY = "insufficient_history"
DQ_INVALID_PAYLOAD = "invalid_payload"

PRECISION_TIMESTAMP = "timestamp"
PRECISION_DATE_ONLY = "date_only"

OBSERVATION_BLOCK_REASON = "av_selector_observation_window"


def sha256_short(text: str, n: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def next_trading_day(after: str, calendar: list[str]) -> str | None:
    """First calendar entry strictly after `after` (ISO dates, sorted input not required)."""
    later = sorted(d for d in calendar if d > after)
    return later[0] if later else None


def lane_eligible_date(
    *,
    information_available_at: str,
    availability_precision: str,
    selector_date: str,
    selector_cutoff_at: str,
    calendar: list[str],
) -> str | None:
    """§2.1 availability rule, fail-closed.

    Timestamped info published at or before the cutoff enters today's lane;
    anything else (later publication, or date-only precision) waits for the
    next trading session. date-only info dated before today is already public
    by today's cutoff, so it is eligible today.
    """
    if availability_precision == PRECISION_DATE_ONLY:
        info_date = information_available_at[:10]
        if info_date < selector_date:
            return selector_date
        return next_trading_day(selector_date, calendar)
    if information_available_at <= selector_cutoff_at:
        return selector_date
    return next_trading_day(selector_date, calendar)


def earnings_lane_eligible(
    *,
    reported_date: str,
    report_time: str,
    selector_date: str,
    calendar: list[str],
) -> str | None:
    """§5.2 — BMO same day; AMC/during-market/unknown next trading day (fail-closed)."""
    normalized = (report_time or "").strip().lower().replace("_", "-")
    if normalized in {"pre-market", "bmo", "before-market-open"}:
        on_or_after = sorted(d for d in calendar if d >= reported_date)
        return on_or_after[0] if on_or_after else None
    return next_trading_day(reported_date, calendar)


@dataclass
class AvEvent:
    """One eligible information event (spec §10 per-event record)."""

    ticker: str
    primary_family: str
    trigger_families: list[str]
    event_occurred_at: str
    information_available_at: str
    lane_eligible_at: str | None
    event_cluster_anchor: str
    raw_features: dict[str, Any] = field(default_factory=dict)
    time_series_scores: dict[str, Any] = field(default_factory=dict)
    cross_section_scores: dict[str, Any] = field(default_factory=dict)
    family_intensity_percentile: float = 0.0
    rank_within_family: int = 0
    selected: bool = False
    selection_probability: float = 0.0
    selection_reason: str = ""
    data_quality: dict[str, Any] = field(default_factory=dict)
    lineage: dict[str, Any] = field(default_factory=dict)

    @property
    def event_cluster_id(self) -> str:
        return sha256_short(
            f"{self.ticker}|{self.primary_family}|{self.event_cluster_anchor}"
        )

    @property
    def event_id(self) -> str:
        return sha256_short(
            f"{self.ticker}|{self.primary_family}|{self.event_occurred_at}|"
            f"{self.event_cluster_anchor}|{sorted(self.raw_features.items())!r}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "event_id": self.event_id,
            "event_cluster_id": self.event_cluster_id,
            "trigger_families": list(self.trigger_families),
            "primary_family": self.primary_family,
            "event_occurred_at": self.event_occurred_at,
            "information_available_at": self.information_available_at,
            "lane_eligible_at": self.lane_eligible_at,
            "raw_features": self.raw_features,
            "time_series_scores": self.time_series_scores,
            "cross_section_scores": self.cross_section_scores,
            "family_intensity_percentile": round(self.family_intensity_percentile, 6),
            "rank_within_family": self.rank_within_family,
            "selected": self.selected,
            "selection_probability": self.selection_probability,
            "selection_reason": self.selection_reason,
            "data_quality": self.data_quality,
            "lineage": self.lineage,
        }


@dataclass
class Rejection:
    """A ticker/event dropped by a hard gate, with a typed reason (§8)."""

    ticker: str
    family: str
    reason: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "family": self.family,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class AvSelectorConfig:
    """Thresholds and budgets. §15: calibrate on arrival rates only, never returns."""

    # time
    cutoff_hour_utc: int = 20  # ~16:00 ET
    # universe / market-data gates
    min_price: float = 5.0
    min_dollar_volume: float = 2_000_000.0
    # T1
    min_analysts: int = 3
    snapshot_gap_max_days: int = 8
    revision_z_min: float = 3.0
    revision_pct_min: float = 0.99
    revision_materiality: float = 0.002  # |delta| / price floor
    revision_history_min: int = 120
    # A consensus average that jumps this much (×baseline) while the vendor
    # records ZERO analysts revising in 7d is a sample-composition artifact,
    # not a revision (IONQ/SHAZ/EWTX, 208-transcript audit 2026-08-24) —
    # each one consumed a full committee run on a phantom event.
    revision_artifact_jump_min: float = 1.0
    scale_floor: float = 0.10  # |EPS| below this → relative pct invalid
    # T2
    earnings_max_age_td: int = 3
    sue_xs_pct_min: float = 0.90
    day0_return_xs_pct_min: float = 0.95
    day0_volume_z_min: float = 3.0
    # T3
    news_min_clusters: int = 3
    news_weighted_floor: float = 3.0
    news_volume_z_min: float = 3.0
    news_pct_min: float = 0.99
    news_history_min: int = 60
    sentiment_shock_z_min: float = 3.0
    min_relevance_mass: float = 1.5
    # budgets (§9)
    max_total_evaluations: int = 10
    min_new_event_slots: int = 6
    max_holding_only_slots: int = 4
    min_family_slots: int = 1
    exploration_slots: int = 1
    exploration_stratum: tuple[float, float] = (0.25, 0.75)
    cooldown_trading_days: int = 5

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def utc_now_iso() -> str:
    from datetime import timezone

    return datetime.now(timezone.utc).isoformat()


def is_iso_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True
