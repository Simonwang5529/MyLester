"""Deterministic exit engine for already-open active-profit positions.

The engine deliberately separates reproducible price/path rules from semantic
thesis checks. Price thresholds should stay deterministic; LLM/world-model
inputs belong upstream as structured post-entry event flags.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol


class ThesisInvalidationProvider(Protocol):
    """Optional semantic layer backed by persisted world-model events or an LLM."""

    def invalidation_for(self, position: "ExitPosition", events: list[dict[str, Any]]) -> dict[str, Any] | None:
        ...


@dataclass(frozen=True)
class ExitEngineConfig:
    active_profit_stop_pct: float = 0.08
    high_vol_stop_pct: float = 0.12
    # Tier-1 early protection: fires at a lower return threshold, but only after the position
    # has been held for at least early_profit_trim_min_days. This avoids cutting momentum
    # positions on day-1/2 pops that often continue; it targets stalled positions that
    # have drifted to a decent return without reaching the main trim level.
    early_profit_trim_return: float = 0.08
    early_profit_trim_size_pct: float = 0.25
    # Set to a large value to effectively disable early_protection.
    early_profit_trim_min_days: int = 9999
    # Tier-2 main profit protection.
    profit_trim_return: float = 0.12
    profit_trim_size_pct: float = 0.50
    # Stop floor after main trim — raises stop to breakeven (0%) after profit_protection fires.
    # Keeping this at 0.0 (breakeven) avoids premature hard_stops when the position temporarily
    # dips between 0% and a higher floor value. A +3% floor was tested and caused -5pp mean return.
    profit_stop_return_floor: float = 0.00
    profit_stop_floor: str = "breakeven"
    trailing_activation_return: float = 0.10
    trailing_giveback_pct: float = 0.10
    # Post-trim giveback matches regular giveback — momentum positions should not be
    # trimmed early; tighter trailing after trim hurts re-entry quality.
    post_trim_trailing_giveback_pct: float = 0.10
    # Master switch for every holding-day path (time_stop_days, the event-type
    # overrides, and position.max_holding_days). Off for the v3-AV lane, where
    # the clock-based exit is confirmed to leak: positions sold on time_stop
    # returned +38.7% excess over the following 20 days. A large time_stop_days
    # cannot express this because market_chatter uses min(time_stop_days, 5).
    time_stop_enabled: bool = True
    time_stop_days: int = 21
    time_stop_min_return: float = 0.03
    time_stop_trim_size_pct: float = 0.50
    # Challenger knob, default off. When set, positions at or above this return skip the
    # time-stop trim entirely: at >=0.10 they are already under an active trailing stop,
    # so the daily 50% re-trim cannot grind a running winner down to zero.
    time_stop_exempt_min_return: float | None = None
    market_chatter_fast_trim_return: float = 0.08
    market_chatter_fast_trim_days: int = 3
    market_failure_sell_return: float = -0.05
    market_failure_trim_return: float = -0.03
    market_failure_trim_alpha: float = -0.02
    official_event_time_stop_days: int = 20
    earnings_time_stop_days: int = 20
    high_vol_event_types: tuple[str, ...] = ("small_cap_breakout", "market_chatter")
    winner_floor_enabled: bool = False
    winner_floor_profile_name: str = "winner_floor_guard_v2_floor2pct"
    winner_floor_activation_return: float = 0.12
    winner_floor_return: float = 0.02
    winner_floor_size_pct: float = 0.50
    # ATR proxy trailing challenger (observation-only; does not change decisions).
    atr_proxy_enabled: bool = False
    atr_proxy_k: float = 2.5
    atr_proxy_min_giveback_pct: float = 0.06
    atr_proxy_max_giveback_pct: float = 0.18
    atr_proxy_min_points: int = 20
    atr_proxy_window: int = 14
    atr_proxy_activation_return: float = 0.10
    # Profit-protection conditioned challenger (observation-only; does not change decisions).
    # Tests whether the original profit_protection trim fires too early when a position is
    # still at/near new highs. Conditions the trim on peak-to-current return-space giveback.
    profit_protection_conditioned_enabled: bool = False
    profit_protection_conditioned_profile_name: str = "pp_runner_confirmed_defer_v1"
    profit_protection_conditioned_giveback_pct: float = 0.03
    profit_protection_conditioned_activation_return: float = 0.12

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "ExitEngineConfig":
        if not raw:
            return cls()
        allowed = {field.name for field in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        clean = {key: value for key, value in raw.items() if key in allowed}
        if "high_vol_event_types" in clean and isinstance(clean["high_vol_event_types"], list):
            clean["high_vol_event_types"] = tuple(str(v) for v in clean["high_vol_event_types"])
        return cls(**clean)


@dataclass(frozen=True)
class ExitPosition:
    ticker: str
    entry_date: date
    entry_price: float
    shares: float = 0.0
    entry_reason: str = ""
    event_type: str = "unknown"
    news_quality: str = "unknown"
    entry_state: str = "unknown"
    exit_plan: dict[str, Any] = field(default_factory=dict)
    position_role: str = "active_profit"
    max_holding_days: int | None = None


@dataclass(frozen=True)
class ExitDecision:
    ticker: str
    decision: str
    size_pct: float
    trigger: str
    reason: str
    new_stop: float | None
    evidence: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "decision": self.decision,
            "size_pct": round(self.size_pct, 4),
            "trigger": self.trigger,
            "reason": self.reason,
            "new_stop": round(self.new_stop, 4) if self.new_stop is not None else None,
            "evidence": self.evidence,
        }


class ExitEngine:
    """Evaluate hold/trim/sell decisions for open positions."""

    def __init__(
        self,
        config: ExitEngineConfig | None = None,
        *,
        thesis_provider: ThesisInvalidationProvider | None = None,
    ) -> None:
        self.config = config or ExitEngineConfig()
        self.thesis_provider = thesis_provider

    def evaluate(
        self,
        position: ExitPosition,
        *,
        price_path: list[dict[str, Any]],
        benchmark_path: list[dict[str, Any]] | None = None,
        events: list[dict[str, Any]] | None = None,
        existing_stop: float | None = None,
        early_protection_taken: bool = False,
        profit_protection_taken: bool = False,
    ) -> ExitDecision:
        path = _clean_price_path(price_path)
        if not path:
            return self._decision(position, "hold", 0.0, "no_price_data", "No price path available.", None, {})

        current_row = path[-1]
        current_price = float(current_row["close"])
        peak_price = max(float(row["close"]) for row in path)
        entry_price = float(position.entry_price)
        current_return = _return(entry_price, current_price)
        peak_return = _return(entry_price, peak_price)
        holding_days = _holding_days(path)
        stop = _initial_stop(position, self.config, existing_stop)
        evidence = {
            "entry_price": round(entry_price, 4),
            "current_price": round(current_price, 4),
            "peak_price": round(peak_price, 4),
            "current_return": round(current_return, 6),
            "peak_return": round(peak_return, 6),
            "holding_days": holding_days,
            "event_type": position.event_type,
            "news_quality": position.news_quality,
            "position_role": position.position_role,
            "initial_stop": round(stop, 4),
            "max_favorable_excursion": round(max(0.0, peak_return), 6),
            "max_adverse_excursion": round(_max_adverse_return(path, entry_price), 6),
        }
        if self.config.winner_floor_enabled:
            _annotate_winner_floor_observation(evidence, self.config, current_return, peak_return)
        if self.config.atr_proxy_enabled:
            _annotate_atr_proxy_observation(
                evidence, self.config, position, path, current_price, peak_price, peak_return
            )
        if self.config.profit_protection_conditioned_enabled:
            _annotate_profit_protection_conditioned_observation(
                evidence,
                self.config,
                position,
                current_row,
                current_return,
                peak_return,
                profit_protection_taken,
            )

        if current_price <= stop:
            return self._decision(
                position, "sell", 1.0, "hard_stop",
                f"Current price {current_price:.2f} is at or below stop {stop:.2f}.",
                stop, evidence,
            )

        thesis = self._thesis_invalidation(position, events or [])
        if thesis:
            severity = str(thesis.get("severity") or "sell").lower()
            size = 1.0 if severity == "sell" else 0.5
            decision = "sell" if size >= 1.0 else "trim"
            evidence["thesis_event"] = thesis
            return self._decision(
                position, decision, size, "thesis_invalidation",
                str(thesis.get("reason") or "Post-entry event invalidates the entry thesis."),
                stop, evidence,
            )

        market_decision = self._market_failure(position, benchmark_path or [], current_return, evidence, stop)
        if market_decision is not None:
            return market_decision

        if (
            position.event_type == "market_chatter"
            and holding_days <= self.config.market_chatter_fast_trim_days
            and current_return >= self.config.market_chatter_fast_trim_return
        ):
            return self._decision(
                position, "trim", 0.5, "event_exhaustion",
                "Market-chatter position spiked quickly; protect gains before the catalyst decays.",
                max(stop, entry_price), evidence,
            )

        # Tier-1: early protection — trim only AFTER the position has held for at least
        # early_protection_min_days. Fires at a lower return threshold to capture profits
        # from slow-moving positions that stall before reaching the main trim level.
        # Skipped on day-1/2 pops to preserve exposure on momentum continuation.
        early_min_days = self.config.early_profit_trim_min_days
        if (
            current_return >= self.config.early_profit_trim_return
            and not early_protection_taken
            and holding_days >= early_min_days
        ):
            return self._decision(
                position, "trim", self.config.early_profit_trim_size_pct, "early_protection",
                f"Position is up {current_return * 100:.1f}% after {holding_days}d; early trim to lock stalled gains.",
                max(stop, entry_price), evidence,
            )

        # Tier-2: main profit protection — trims a larger slice at a higher threshold.
        # After tier-1 the remaining position is smaller so a 40% trim here locks ~55%
        # of the original notional before the trailing takes over.
        if current_return >= self.config.profit_trim_return and not profit_protection_taken:
            # Raise stop above breakeven to guarantee a cushion on the residual.
            post_trim_floor = entry_price * (1.0 + self.config.profit_stop_return_floor)
            new_stop = max(stop, post_trim_floor) if self.config.profit_stop_floor == "breakeven" else stop
            return self._decision(
                position, "trim", self.config.profit_trim_size_pct, "profit_protection",
                f"Position is up {current_return * 100:.1f}%; main trim and raise stop to +{self.config.profit_stop_return_floor * 100:.0f}%.",
                new_stop, evidence,
            )

        # Trailing stop — giveback tightens automatically after any trim has fired,
        # rewarding winners that have already locked gains.
        any_trim_taken = early_protection_taken or profit_protection_taken
        giveback = (
            self.config.post_trim_trailing_giveback_pct if any_trim_taken
            else self.config.trailing_giveback_pct
        )
        trailing_stop = None
        if peak_return >= self.config.trailing_activation_return:
            trailing_stop = max(stop, peak_price * (1.0 - giveback))
            evidence["trailing_stop"] = round(trailing_stop, 4)
            evidence["trailing_giveback_applied"] = round(giveback, 4)
            if current_price <= trailing_stop:
                return self._decision(
                    position, "sell", 1.0, "trailing_stop",
                    f"Position activated trailing stop and gave back to {current_price:.2f}.",
                    trailing_stop, evidence,
                )

        if self.config.time_stop_enabled:
            max_days = _max_holding_days(position, self.config)
            if holding_days >= max_days:
                if current_return <= self.config.time_stop_min_return:
                    return self._decision(
                        position, "sell", 1.0, "time_stop",
                        f"Holding day {holding_days} reached max {max_days} without enough progress.",
                        trailing_stop or stop, evidence,
                    )
                exempt = self.config.time_stop_exempt_min_return
                if exempt is not None and current_return >= exempt:
                    evidence["time_stop_exempted"] = True
                    evidence["time_stop_exempt_min_return"] = round(exempt, 6)
                else:
                    return self._decision(
                        position, "trim", self.config.time_stop_trim_size_pct, "time_stop",
                        f"Holding day {holding_days} reached max {max_days}; keep only if trend remains valid.",
                        trailing_stop or max(stop, entry_price), evidence,
                    )
        else:
            evidence["time_stop_disabled"] = True

        return self._decision(position, "hold", 0.0, "no_exit", "No exit rule fired.", trailing_stop or stop, evidence)

    def _thesis_invalidation(self, position: ExitPosition, events: list[dict[str, Any]]) -> dict[str, Any] | None:
        for event in events:
            if bool(event.get("thesis_invalidated")):
                return {
                    "severity": event.get("severity") or "sell",
                    "reason": event.get("reason") or event.get("summary") or "Structured event invalidated thesis.",
                    "event_type": event.get("event_type"),
                    "news_quality": event.get("news_quality"),
                    "source": "structured_event",
                }
        if self.thesis_provider is None:
            return None
        return self.thesis_provider.invalidation_for(position, events)

    def _market_failure(
        self,
        position: ExitPosition,
        benchmark_path: list[dict[str, Any]],
        current_return: float,
        evidence: dict[str, Any],
        stop: float,
    ) -> ExitDecision | None:
        if position.position_role in ("core", "core_book"):
            return None
        bench = _clean_price_path(benchmark_path)
        if len(bench) < 2:
            return None
        window = bench[-6:] if len(bench) >= 6 else bench
        qqq_return = _return(float(window[0]["close"]), float(window[-1]["close"]))
        position_alpha = current_return - qqq_return
        evidence["benchmark_5d_return"] = round(qqq_return, 6)
        evidence["position_alpha"] = round(position_alpha, 6)
        if qqq_return < self.config.market_failure_sell_return:
            return self._decision(
                position, "sell", 1.0, "market_failure",
                (
                    f"Benchmark fell more than "
                    f"{abs(self.config.market_failure_sell_return) * 100:.1f}%; "
                    "exit high-beta active-profit exposure."
                ),
                stop, evidence,
            )
        if (
            qqq_return < self.config.market_failure_trim_return
            and position_alpha < self.config.market_failure_trim_alpha
        ):
            return self._decision(
                position, "trim", 0.5, "market_failure",
                "Benchmark weakened and position is underperforming; reduce risk.",
                stop, evidence,
            )
        return None

    @staticmethod
    def _decision(
        position: ExitPosition,
        decision: str,
        size_pct: float,
        trigger: str,
        reason: str,
        new_stop: float | None,
        evidence: dict[str, Any],
    ) -> ExitDecision:
        _finalize_winner_floor_observation(evidence, decision, trigger)
        _finalize_atr_proxy_observation(evidence, decision, trigger)
        _finalize_profit_protection_conditioned_observation(evidence, decision, trigger)
        return ExitDecision(
            ticker=position.ticker.upper(),
            decision=decision,
            size_pct=size_pct,
            trigger=trigger,
            reason=reason,
            new_stop=new_stop,
            evidence=evidence,
        )


def _initial_stop(position: ExitPosition, config: ExitEngineConfig, existing_stop: float | None) -> float:
    entry_price = float(position.entry_price)
    candidates = [
        _float_or_none(position.exit_plan.get("initial_stop")),
        _float_or_none(position.exit_plan.get("stop")),
        existing_stop,
    ]
    for value in candidates:
        if value is not None and value > 0:
            return float(value)
    fallback_pct = (
        config.high_vol_stop_pct
        if _is_high_vol(position, config)
        else config.active_profit_stop_pct
    )
    return entry_price * (1.0 - fallback_pct)


def _is_high_vol(position: ExitPosition, config: ExitEngineConfig) -> bool:
    if bool(position.exit_plan.get("high_volatility")):
        return True
    role = str(position.position_role or "").lower()
    event_type = str(position.event_type or "").lower()
    return "small" in role or event_type in config.high_vol_event_types


def _max_holding_days(position: ExitPosition, config: ExitEngineConfig) -> int:
    if position.max_holding_days is not None:
        return max(1, int(position.max_holding_days))
    if position.event_type == "market_chatter":
        return min(config.time_stop_days, 5)
    if position.event_type in ("official", "regulatory"):
        return config.official_event_time_stop_days
    if position.event_type == "earnings":
        return config.earnings_time_stop_days
    return config.time_stop_days


def _clean_price_path(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clean = [row for row in rows if row.get("close") is not None]
    return sorted(clean, key=lambda row: str(row.get("date") or ""))


def _holding_days(path: list[dict[str, Any]]) -> int:
    if len(path) <= 1:
        return 0
    # Collect unique calendar dates (handles intraday 30m replays where many bars share the same date[:10]).
    sorted_dates: list[date] = sorted(
        {d for row in path if (raw := str(row.get("date") or "")[:10]) and (d := _row_date({"date": raw})) is not None}
    )
    if len(sorted_dates) >= 2:
        # For paths with 3+ unique dates (typical intraday replay), count-minus-one approximates
        # trading days elapsed and avoids inflating the count across weekends.
        # For exactly 2 unique dates (e.g. live 2-bar path: entry + current quote), the calendar
        # difference between them is more accurate than returning 1.
        if len(sorted_dates) > 2:
            return len(sorted_dates) - 1
        return max(0, (sorted_dates[-1] - sorted_dates[0]).days)
    # Fallback: calendar difference between first and last bar.
    first = _row_date(path[0])
    last = _row_date(path[-1])
    if first is None or last is None:
        return len(path) - 1
    return max(0, (last - first).days)


def _row_date(row: dict[str, Any]) -> date | None:
    raw = str(row.get("date") or "")[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _return(start: float, end: float) -> float:
    return (end - start) / start if start else 0.0


def _annotate_winner_floor_observation(
    evidence: dict[str, Any],
    config: ExitEngineConfig,
    current_return: float,
    peak_return: float,
) -> None:
    activated = peak_return >= config.winner_floor_activation_return
    triggered = activated and current_return <= config.winner_floor_return
    evidence["winner_floor_activated"] = activated
    evidence["winner_floor_triggered"] = triggered
    evidence["winner_floor_profile"] = config.winner_floor_profile_name
    evidence["winner_floor_activation_return"] = round(config.winner_floor_activation_return, 6)
    evidence["winner_floor_return"] = round(config.winner_floor_return, 6)
    evidence["winner_floor_size_pct"] = round(config.winner_floor_size_pct, 4)
    evidence["winner_floor_fill_semantics"] = "current_snapshot_bid_or_mark"
    if triggered:
        evidence["exit_if_winner_floor"] = {
            "decision": "trim" if config.winner_floor_size_pct < 1.0 else "sell",
            "trigger": "winner_floor_guard",
            "size_pct": round(config.winner_floor_size_pct, 4),
        }


def _finalize_winner_floor_observation(evidence: dict[str, Any], decision: str, trigger: str) -> None:
    if "winner_floor_triggered" not in evidence:
        return
    original = "hold" if decision == "hold" or trigger == "no_exit" else decision
    evidence["exit_if_original"] = original
    challenger = evidence.get("exit_if_winner_floor")
    evidence["divergence"] = bool(challenger and challenger.get("decision") != original)


def _annotate_atr_proxy_observation(
    evidence: dict[str, Any],
    config: ExitEngineConfig,
    position: ExitPosition,
    path: list[dict[str, Any]],
    current_price: float,
    peak_price: float,
    peak_return: float,
) -> None:
    """Observation-only ATR-proxy trailing challenger.

    Computes a volatility-scaled alternative trailing stop from the position's own
    mark-path close sequence. Never changes the live decision/trigger/new_stop.
    """
    # Always-emitted parameters when enabled.
    evidence["atr_proxy_enabled"] = True
    evidence["atr_proxy_k"] = round(config.atr_proxy_k, 6)
    evidence["atr_proxy_window"] = config.atr_proxy_window
    evidence["atr_proxy_activation_return"] = round(config.atr_proxy_activation_return, 6)

    # B-phase seam: prefer a true daily-OHLC ATR(14) if a provider has supplied one.
    true_atr = _float_or_none(position.exit_plan.get("atr_14d"))
    if true_atr is None and path:
        true_atr = _float_or_none(path[-1].get("atr_14d"))

    if true_atr is not None and true_atr > 0:
        source_quality = "daily_ohlc_true"
        range_pct = true_atr / current_price if current_price else 0.0
    else:
        source_quality = "mark_path_proxy"
        closes = [float(row["close"]) for row in path]
        intervals = [
            abs(closes[i] / closes[i - 1] - 1)
            for i in range(1, len(closes))
            if closes[i - 1]
        ]
        if len(intervals) < config.atr_proxy_min_points:
            evidence["atr_proxy_source_quality"] = "insufficient"
            return
        window = intervals[-config.atr_proxy_window:]
        range_pct = sum(window) / len(window) if window else 0.0

    evidence["atr_proxy_source_quality"] = source_quality
    giveback = min(
        max(config.atr_proxy_k * range_pct, config.atr_proxy_min_giveback_pct),
        config.atr_proxy_max_giveback_pct,
    )
    atr_proxy_stop = peak_price * (1.0 - giveback)
    # Activation matches the existing trailing rule: only meaningful once the position
    # has reached the activation return. Before activation the challenger holds.
    activated = peak_return >= config.atr_proxy_activation_return
    exit_if = "sell" if activated and current_price <= atr_proxy_stop else "hold"
    evidence["atr_proxy_range_pct"] = round(range_pct, 6)
    evidence["atr_proxy_giveback_pct"] = round(giveback, 6)
    evidence["atr_proxy_stop"] = round(atr_proxy_stop, 4)
    evidence["atr_proxy_active"] = activated
    evidence["exit_if_atr_proxy"] = exit_if


def _finalize_atr_proxy_observation(evidence: dict[str, Any], decision: str, trigger: str) -> None:
    challenger = evidence.get("exit_if_atr_proxy")
    if challenger is None:
        return
    # Only an *activated* challenger holds an actionable verdict. Before activation the
    # challenger's "hold" is a default (peak never reached activation_return), not an
    # opinion — comparing it against a real exit (e.g. hard_stop on a position that only
    # reached +6%) inflates the divergence count with un-activated noise. Abstain instead.
    if not evidence.get("atr_proxy_active", False):
        return
    exit_if_original = "hold" if decision == "hold" or trigger == "no_exit" else decision
    evidence["atr_proxy_divergence"] = challenger != exit_if_original


def _annotate_profit_protection_conditioned_observation(
    evidence: dict[str, Any],
    config: ExitEngineConfig,
    position: ExitPosition,
    current_row: dict[str, Any],
    current_return: float,
    peak_return: float,
    profit_protection_taken: bool,
) -> None:
    """Observation-only profit-protection conditioned challenger.

    Tests whether the original ``profit_protection`` trim fires too early when a position
    is still at/near new highs. Conditions the trim on the peak-to-current return-space
    giveback (``peak_return - current_return``), not on the profit threshold. Never changes
    the live decision/trigger/new_stop.
    """
    # Always-emitted parameters when enabled.
    evidence["pp_conditioned_enabled"] = True
    profile = str(config.profit_protection_conditioned_profile_name or "pp_runner_confirmed_defer_v1")
    evidence["pp_conditioned_profile"] = profile
    evidence["pp_conditioned_giveback_pct"] = round(
        config.profit_protection_conditioned_giveback_pct, 6
    )
    evidence["pp_conditioned_activation_return"] = round(
        config.profit_protection_conditioned_activation_return, 6
    )
    # Active only where the original profit_protection rule would be eligible to fire.
    active = (
        current_return >= config.profit_protection_conditioned_activation_return
        and not profit_protection_taken
    )
    evidence["pp_conditioned_active"] = active
    if not active:
        return
    # Return-space giveback: difference of returns, NOT a price-space drop.
    return_giveback_pct = peak_return - current_return
    near_high = return_giveback_pct < config.profit_protection_conditioned_giveback_pct
    evidence["pp_conditioned_return_giveback_pct"] = round(return_giveback_pct, 6)
    if profile == "hold_gate_conditioned_pp_defer_v0":
        hold_gate = _pp_hold_gate_confirmation(
            position=position,
            current_row=current_row,
            current_return=current_return,
            near_high=near_high,
            return_giveback_pct=return_giveback_pct,
            config=config,
            profit_protection_taken=profit_protection_taken,
        )
        exit_if = (
            "defer_trim"
            if hold_gate["hold_gate_action"] in {"STRONG_HOLD", "HOLD_EXTENDED"}
            else "trim"
        )
        evidence.update(hold_gate)
        evidence["pp_runner_confirmed"] = exit_if == "defer_trim"
        evidence["pp_runner_confirmation_source"] = hold_gate["hold_gate_source"]
        evidence["pp_runner_confirmation_reasons"] = hold_gate["hold_gate_reasons"]
        evidence["exit_if_pp_conditioned"] = exit_if
        return

    runner_confirmed, runner_source, runner_reasons = _pp_runner_confirmation(
        position=position,
        current_row=current_row,
        current_return=current_return,
        near_high=near_high,
        profit_protection_taken=profit_protection_taken,
    )
    exit_if = "defer_trim" if runner_confirmed else "trim"
    evidence["pp_runner_confirmed"] = runner_confirmed
    evidence["pp_runner_confirmation_source"] = runner_source
    evidence["pp_runner_confirmation_reasons"] = runner_reasons
    evidence["exit_if_pp_conditioned"] = exit_if


def _pp_runner_confirmation(
    *,
    position: ExitPosition,
    current_row: dict[str, Any],
    current_return: float,
    near_high: bool,
    profit_protection_taken: bool,
) -> tuple[bool, str, list[str]]:
    reasons = ["above_activation"]
    if near_high:
        reasons.append("near_high")
    if not profit_protection_taken:
        reasons.append("first_profit_protection")

    explicit = _explicit_runner_confirmation(position, current_row)
    if explicit is not None:
        confirmed, source = explicit
        if not confirmed:
            if not near_high:
                reasons.append("giveback_exceeds_gate")
            reasons.append("explicit_runner_not_confirmed")
            return False, source, reasons
        if near_high:
            return True, source, reasons
        reasons.append("giveback_exceeds_gate")
        return False, source, reasons

    if near_high:
        return True, "return_path_proxy", reasons
    reasons.append("giveback_exceeds_gate")
    return False, "return_path_proxy", reasons


def _pp_hold_gate_confirmation(
    *,
    position: ExitPosition,
    current_row: dict[str, Any],
    current_return: float,
    near_high: bool,
    return_giveback_pct: float,
    config: ExitEngineConfig,
    profit_protection_taken: bool,
) -> dict[str, Any]:
    """Observation-only HoldGate for first profit-protection trims.

    This is deliberately a lower-threshold hold question, not a reversed BuyGate:
    an extended winner can be unsuitable for a new buy while still worth holding.
    """
    reasons = ["above_activation"]
    if near_high:
        reasons.append("near_high")
    if not profit_protection_taken:
        reasons.append("first_profit_protection")

    explicit = _explicit_runner_confirmation(position, current_row)
    explicit_confirmed: bool | None = None
    source = "hold_gate_return_path_proxy"
    if explicit is not None:
        explicit_confirmed, explicit_source = explicit
        source = f"hold_gate:{explicit_source}"
        if explicit_confirmed:
            reasons.append("explicit_runner_confirmed")
        else:
            reasons.append("explicit_runner_not_confirmed")

    extended_winner_return = config.profit_protection_conditioned_activation_return + 0.08
    extended_winner = current_return >= extended_winner_return
    moderate_giveback = return_giveback_pct <= config.profit_protection_conditioned_giveback_pct * 2.0
    if extended_winner:
        reasons.append("extended_winner_not_new_buy")
    if moderate_giveback and not near_high:
        reasons.append("moderate_giveback")
    if not near_high and not moderate_giveback:
        reasons.append("giveback_exceeds_hold_gate")

    if near_high and explicit_confirmed is not False:
        action = "STRONG_HOLD"
        no_buy_reason = "BUY_OR_HOLD_CONFIRMED"
    elif extended_winner and moderate_giveback and explicit_confirmed is not False:
        action = "HOLD_EXTENDED"
        no_buy_reason = "NO_BUY_EXTENDED"
    elif explicit_confirmed is False and not near_high:
        action = "WEAK_TREND"
        no_buy_reason = "NO_BUY_WEAK_TREND"
    elif not moderate_giveback:
        action = "WEAK_TREND"
        no_buy_reason = "NO_BUY_WEAK_TREND"
    else:
        action = "NEUTRAL"
        no_buy_reason = "NO_BUY_BAD_RISK_REWARD"

    return {
        "hold_gate_profile": "hold_gate_conditioned_pp_defer_v0",
        "hold_gate_source": source,
        "hold_gate_action": action,
        "hold_gate_reasons": reasons,
        "hold_gate_no_buy_reason": no_buy_reason,
        "hold_gate_extended_winner_return": round(extended_winner_return, 6),
        "hold_gate_extended_winner": extended_winner,
        "hold_gate_moderate_giveback": moderate_giveback,
        "hold_gate_observation_only": True,
    }


def _explicit_runner_confirmation(
    position: ExitPosition,
    current_row: dict[str, Any],
) -> tuple[bool, str] | None:
    candidates = [
        ("exit_plan.runner_confirmed", position.exit_plan.get("runner_confirmed")),
        ("exit_plan.buyday_entry_confirmed", position.exit_plan.get("buyday_entry_confirmed")),
        ("exit_plan.orb_vwap_confirmed", position.exit_plan.get("orb_vwap_confirmed")),
        ("current_row.runner_confirmed", current_row.get("runner_confirmed")),
        ("current_row.buyday_entry_confirmed", current_row.get("buyday_entry_confirmed")),
        ("current_row.orb_vwap_confirmed", current_row.get("orb_vwap_confirmed")),
    ]
    for source, value in candidates:
        parsed = _bool_or_none(value)
        if parsed is not None:
            return parsed, source
    return None


def _finalize_profit_protection_conditioned_observation(
    evidence: dict[str, Any], decision: str, trigger: str
) -> None:
    challenger = evidence.get("exit_if_pp_conditioned")
    if challenger is None:
        return
    # Only an *active* challenger holds an actionable verdict; the un-active case abstains
    # (exit_if_pp_conditioned is not emitted, so we never reach here). Divergence counts only
    # when the original rule actually trimmed via profit_protection here and the challenger
    # would have deferred.
    evidence["pp_conditioned_divergence"] = (
        decision == "trim" and trigger == "profit_protection" and challenger == "defer_trim"
    )


def _max_adverse_return(path: list[dict[str, Any]], entry: float) -> float:
    if not path or entry <= 0:
        return 0.0
    low = min(float(row.get("low") or row["close"]) for row in path)
    return min(0.0, (low - entry) / entry)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool_or_none(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "confirmed", "strong"}:
            return True
        if normalized in {"0", "false", "no", "n", "blocked", "waiting", "weak"}:
            return False
    return None
