from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .paper_execution_simulator import ShadowLiveConfig, ShadowPositionLedger
from .schwab_market_data import MarketDataQuote


@dataclass(frozen=True)
class PortfolioExecutionGate:
    max_new_buys_per_day: int | None = None
    max_concurrent_positions: int | None = None
    max_gross_exposure_pct: float | None = None
    min_cash_buffer_pct: float = 0.0


DEFAULT_PORTFOLIO_EXECUTION_GATE = PortfolioExecutionGate(
    max_new_buys_per_day=2,
    max_concurrent_positions=6,
    max_gross_exposure_pct=0.90,
)


@dataclass
class ExecutionGateState:
    daily_new_buys: dict[str, int] | None = None
    blocked_counts: Counter | None = None
    blocked_rows: list[dict[str, Any]] | None = None

    def __post_init__(self) -> None:
        if self.daily_new_buys is None:
            self.daily_new_buys = {}
        if self.blocked_counts is None:
            self.blocked_counts = Counter()
        if self.blocked_rows is None:
            self.blocked_rows = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_new_buys": dict(self.daily_new_buys or {}),
            "blocked_counts": dict(self.blocked_counts or {}),
            "blocked_rows": self.blocked_rows or [],
        }


def apply_portfolio_execution_gate(
    rows: list[dict[str, Any]],
    *,
    quotes: dict[str, MarketDataQuote],
    ledger: ShadowPositionLedger,
    config: ShadowLiveConfig,
    gate: PortfolioExecutionGate | None,
    gate_state: ExecutionGateState,
    run_timestamp: datetime,
    priority_field: str = "rank",
    priority_higher_is_better: bool = False,
    enable_slot_replacement: bool = False,
    slot_replacement_threshold: float = 0.5,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if gate is None:
        return rows, []
    allowed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    day = run_timestamp.date().isoformat()
    pending_new_buys = 0
    pending_replaced_tickers: set[str] = set()
    reserved_buy_notional = 0.0
    for row in sorted(
        rows,
        key=lambda item: _priority_sort_key(
            item,
            priority_field=priority_field,
            priority_higher_is_better=priority_higher_is_better,
        ),
    ):
        if row.get("blocked_reason"):
            allowed.append(row)
            continue
        if not _is_new_buy_candidate(row, ledger):
            allowed.append(row)
            continue

        reason = _execution_gate_block_reason(
            row,
            quotes=quotes,
            ledger=ledger,
            config=config,
            gate=gate,
            gate_state=gate_state,
            day=day,
            pending_new_buys=pending_new_buys,
            reserved_buy_notional=reserved_buy_notional,
            enforce_max_concurrent=False,
        )
        if reason is not None:
            clean = dict(row)
            clean["execution_gate_block_reason"] = reason
            blocked.append(clean)
            continue

        replacement_ticker = None
        if enable_slot_replacement and gate.max_concurrent_positions is not None:
            open_count = max(0, len(ledger.open_positions) - len(pending_replaced_tickers))
            if open_count + pending_new_buys >= int(gate.max_concurrent_positions):
                replacement_ticker = _select_replacement_ticker(
                    row,
                    quotes=quotes,
                    ledger=ledger,
                    config=config,
                    gate=gate,
                    day=day,
                    reserved_buy_notional=reserved_buy_notional,
                    slot_replacement_threshold=slot_replacement_threshold,
                    priority_field=priority_field,
                    priority_higher_is_better=priority_higher_is_better,
                    pending_replaced_tickers=pending_replaced_tickers,
                )
                if replacement_ticker is None:
                    clean = dict(row)
                    clean["execution_gate_block_reason"] = "max_concurrent_positions_replacement_guard"
                    blocked.append(clean)
                    continue

        if replacement_ticker is None:
            reason = _execution_gate_block_reason(
                row,
                quotes=quotes,
                ledger=ledger,
                config=config,
                gate=gate,
                gate_state=gate_state,
                day=day,
                pending_new_buys=pending_new_buys,
                reserved_buy_notional=reserved_buy_notional,
                enforce_max_concurrent=True,
            )
            if reason is not None:
                clean = dict(row)
                clean["execution_gate_block_reason"] = reason
                blocked.append(clean)
                continue

        clean = dict(row)
        if replacement_ticker is not None:
            replacement_score, candidate_score = _position_and_candidate_score(
                ledger.open_positions.get(replacement_ticker, {}),
                row,
                priority_field=priority_field,
                priority_higher_is_better=priority_higher_is_better,
            )
            clean["execution_gate_replaced_ticker"] = replacement_ticker
            clean["execution_gate_block_reason"] = "max_concurrent_positions"
            clean["execution_gate_replacement_score"] = replacement_score
            clean["execution_gate_candidate_score"] = candidate_score
            clean["execution_gate_slot_replacement_margin"] = round(
                float(candidate_score) - float(replacement_score),
                6,
            )
            pending_replaced_tickers.add(replacement_ticker)

        allowed.append(clean)
        gate_state.daily_new_buys[day] = gate_state.daily_new_buys.get(day, 0) + 1  # type: ignore[union-attr]
        projected = _projected_exposure_after_buy(
            clean,
            quotes=quotes,
            ledger=ledger,
            config=config,
            reserved_buy_notional=reserved_buy_notional,
            replacement_ticker=replacement_ticker,
        )
        if projected is not None:
            reserved_buy_notional += float(projected["buy_notional"])
        pending_new_buys += 1
    return allowed, blocked


def record_execution_gate_blocks(blocked: list[dict[str, Any]], gate_state: ExecutionGateState) -> None:
    for row in blocked:
        reason = str(row.get("execution_gate_block_reason") or "unknown")
        gate_state.blocked_counts[reason] += 1  # type: ignore[union-attr]
        gate_state.blocked_rows.append(  # type: ignore[union-attr]
            {
                "ticker": row.get("ticker"),
                "rank": row.get("rank"),
                "reason": reason,
            }
        )


def _execution_gate_block_reason(
    row: dict[str, Any],
    *,
    quotes: dict[str, MarketDataQuote],
    ledger: ShadowPositionLedger,
    config: ShadowLiveConfig,
    gate: PortfolioExecutionGate,
    gate_state: ExecutionGateState,
    day: str,
    pending_new_buys: int = 0,
    reserved_buy_notional: float = 0.0,
    enforce_max_concurrent: bool = True,
) -> str | None:
    if not _is_new_buy_candidate(row, ledger):
        return None
    if gate.max_new_buys_per_day is not None and (gate_state.daily_new_buys or {}).get(day, 0) >= int(gate.max_new_buys_per_day):
        return "daily_new_buy_cap"
    if enforce_max_concurrent and gate.max_concurrent_positions is not None and len(ledger.open_positions) + pending_new_buys >= int(gate.max_concurrent_positions):
        return "max_concurrent_positions"
    if gate.max_gross_exposure_pct is not None or gate.min_cash_buffer_pct:
        projected = _projected_exposure_after_buy(
            row,
            quotes=quotes,
            ledger=ledger,
            config=config,
            reserved_buy_notional=reserved_buy_notional,
        )
        if projected is not None:
            max_exposure = gate.max_gross_exposure_pct
            if max_exposure is not None and projected["gross_exposure_pct"] > float(max_exposure):
                return "max_gross_exposure"
            min_cash = float(config.paper_account_notional) * float(gate.min_cash_buffer_pct)
            if projected["cash_after"] < min_cash:
                return "cash_buffer"
    return None


def _is_new_buy_candidate(row: dict[str, Any], ledger: ShadowPositionLedger) -> bool:
    ticker = str(row.get("ticker") or "").upper()
    return bool(
        ticker
        and ticker not in ledger.open_positions
        and str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"
    )


def _position_and_candidate_score(
    position: dict[str, Any],
    candidate: dict[str, Any],
    *,
    priority_field: str,
    priority_higher_is_better: bool,
) -> tuple[float, float]:
    if position is None:
        position_score = -1e18
    else:
        position_score = _priority_score(position, priority_field=priority_field, priority_higher_is_better=priority_higher_is_better)
    candidate_score = _priority_score(
        candidate,
        priority_field=priority_field,
        priority_higher_is_better=priority_higher_is_better,
    )
    return position_score, candidate_score


def _select_replacement_ticker(
    row: dict[str, Any],
    *,
    quotes: dict[str, MarketDataQuote],
    ledger: ShadowPositionLedger,
    config: ShadowLiveConfig,
    gate: PortfolioExecutionGate,
    day: str,
    reserved_buy_notional: float,
    slot_replacement_threshold: float,
    priority_field: str,
    priority_higher_is_better: bool,
    pending_replaced_tickers: set[str],
) -> str | None:
    if not ledger.open_positions:
        return None
    candidate_score = _priority_score(row, priority_field=priority_field, priority_higher_is_better=priority_higher_is_better)
    worst_ticker: str | None = None
    worst_score = 0.0
    found = False
    for ticker, position in ledger.open_positions.items():
        normalized_ticker = str(ticker or "").upper()
        if normalized_ticker in pending_replaced_tickers:
            continue
        score = _priority_score(
            position,
            priority_field=priority_field,
            priority_higher_is_better=priority_higher_is_better,
        )
        if not found or _is_worse_score(score, worst_score, priority_higher_is_better=priority_higher_is_better):
            found = True
            worst_ticker = normalized_ticker
            worst_score = score
    if not found or worst_ticker is None:
        return None
    threshold = float(slot_replacement_threshold)
    if not _is_replacement_gain_enough(
        candidate_score=candidate_score,
        incumbent_score=worst_score,
        threshold=threshold,
        priority_higher_is_better=priority_higher_is_better,
    ):
        return None
    projected = _projected_exposure_after_buy(
        row,
        quotes=quotes,
        ledger=ledger,
        config=config,
        reserved_buy_notional=reserved_buy_notional,
        replacement_ticker=worst_ticker,
    )
    if projected is None:
        return None
    max_exposure = gate.max_gross_exposure_pct
    if max_exposure is not None and projected["gross_exposure_pct"] > float(max_exposure):
        return None
    min_cash = float(config.paper_account_notional) * float(gate.min_cash_buffer_pct)
    if projected["cash_after"] < min_cash:
        return None
    return worst_ticker


def _is_worse_score(score: float, incumbent_score: float, *, priority_higher_is_better: bool) -> bool:
    if priority_higher_is_better:
        return score < incumbent_score
    return score > incumbent_score


def _is_replacement_gain_enough(
    *,
    candidate_score: float,
    incumbent_score: float,
    threshold: float,
    priority_higher_is_better: bool,
) -> bool:
    if priority_higher_is_better:
        return candidate_score > incumbent_score + threshold
    return candidate_score < incumbent_score - threshold


def _priority_score(
    row: dict[str, Any],
    *,
    priority_field: str,
    priority_higher_is_better: bool,
) -> float:
    if priority_field:
        value = row.get(priority_field)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    if row.get("entry_priority_score") is not None:
        try:
            return float(row.get("entry_priority_score"))
        except (TypeError, ValueError):
            pass
    if row.get("score") is not None:
        try:
            return float(row.get("score"))
        except (TypeError, ValueError):
            pass
    try:
        rank = float(row.get("rank") or row.get("rank_overall") or 999999)
    except (TypeError, ValueError):
        rank = 999999.0
    score = -rank
    if not priority_higher_is_better:
        return score
    return score


def _priority_sort_key(row: dict[str, Any], *, priority_field: str, priority_higher_is_better: bool) -> tuple[float, int, str]:
    score = _priority_score(row, priority_field=priority_field, priority_higher_is_better=priority_higher_is_better)
    primary = -score if priority_higher_is_better else score
    secondary_raw = row.get("rank") if row.get("rank") is not None else row.get("rank_overall")
    try:
        secondary = int(secondary_raw if secondary_raw is not None else 999999)
    except (TypeError, ValueError):
        secondary = 999999
    return (primary, secondary, str(row.get("ticker") or "").upper())


def _projected_exposure_after_buy(
    row: dict[str, Any],
    *,
    quotes: dict[str, MarketDataQuote],
    ledger: ShadowPositionLedger,
    config: ShadowLiveConfig,
    reserved_buy_notional: float = 0.0,
    replacement_ticker: str | None = None,
) -> dict[str, float] | None:
    ticker = str(row.get("ticker") or "").upper()
    quote = quotes.get(ticker)
    if quote is None or quote.ask is None:
        return None
    target_notional = float(config.paper_account_notional) * _candidate_position_pct(row, config)
    slippage_bps = float(getattr(config, "slippage_bps", 10.0) or 10.0)
    fill = float(quote.ask) * (1 + slippage_bps / 10000.0)
    quantity = int(target_notional // fill)
    if quantity <= 0:
        return None
    buy_notional = quantity * fill
    current_exposure = sum(
        float(pos.get("quantity") or 0.0) * float(pos.get("current_mark") or pos.get("entry_price") or 0.0)
        for pos in ledger.open_positions.values()
    )
    if replacement_ticker:
        replacement = ledger.open_positions.get(str(replacement_ticker).upper())
        if replacement is not None:
            current_exposure -= float(replacement.get("quantity") or 0.0) * float(
                replacement.get("current_mark") or replacement.get("entry_price") or 0.0,
            )
    gross_exposure = current_exposure + reserved_buy_notional + buy_notional
    account = float(config.paper_account_notional)
    cash_after = account - gross_exposure
    return {
        "buy_notional": buy_notional,
        "gross_exposure": gross_exposure,
        "gross_exposure_pct": gross_exposure / account if account else 0.0,
        "cash_after": cash_after,
    }


def _candidate_position_pct(row: dict[str, Any], config: ShadowLiveConfig) -> float:
    # Mirror _deployment_initial_position_pct in paper_execution_simulator — always
    # use config values so gate projection matches actual simulator sizing.
    # Row-level initial_position_pct is the artifact's original sizing and must not
    # override a user-supplied --core-position-pct / --extended-position-pct.
    deployment = str(row.get("deployment_class") or "").upper()
    if deployment == "EXTENDED_ALPHA_QUALIFIED":
        return max(0.0, min(float(config.extended_position_cap_pct), float(config.extended_alpha_initial_position_pct)))
    return max(0.0, min(float(config.core_position_cap_pct), float(config.initial_position_pct)))
