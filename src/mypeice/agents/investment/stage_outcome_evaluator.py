# src/mypeice/agents/investment/stage_outcome_evaluator.py
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.world_model_store import WorldModelStore

_CONFIRM_PATHS: set[tuple[str, str]] = {
    ("anticipation", "anticipation"),
    ("anticipation", "confirmation"),
    ("anticipation", "extension"),
    ("confirmation", "confirmation"),
    ("confirmation", "extension"),
    ("extension", "extension"),
    ("repair", "repair"),
    ("neutral", "neutral"),
    ("exhaustion", "exhaustion"),
}

_INVALIDATED_DESTINATIONS = {"repair", "exhaustion"}


def _score_outcome(stage_then: str, stage_now: str) -> str:
    if stage_now in _INVALIDATED_DESTINATIONS and stage_then not in _INVALIDATED_DESTINATIONS:
        return "invalidated"
    if (stage_then, stage_now) in _CONFIRM_PATHS:
        return "confirmed"
    return "drifted"


class StageOutcomeEvaluator:
    """Re-evaluates yesterday's world-model analyses against today's data.

    For each unscored analysis from as_of_yesterday:
      1. Fetch today's price to compute delta_price_pct
      2. Re-run WorldModel.build_ticker_state with today's probes
      3. Compare stage_then vs stage_now → outcome
      4. Persist to stage_outcomes
    """

    def __init__(
        self,
        wm_store: WorldModelStore,
        price_service: Any,
        world_model: Any,
    ) -> None:
        self.wm_store = wm_store
        self._price_service = price_service
        self._world_model = world_model

    def evaluate_yesterday(
        self,
        as_of_yesterday: str,
        evaluated_at: str,
    ) -> list[dict[str, Any]]:
        unscored = self.wm_store.get_unscored_analyses(before_date=evaluated_at)
        targets = [r for r in unscored if r["as_of"] == as_of_yesterday]
        results: list[dict[str, Any]] = []

        for row in targets:
            ticker = row["ticker"]
            analysis_id = row["id"]
            stage_then = row["stage"]
            decision = row.get("decision", "")
            event_ids = row.get("interpreted_event_ids", [])

            stage_now = self._compute_stage_now(ticker, evaluated_at)
            if stage_now is None:
                # World model unavailable — leave analysis unscored for retry
                continue

            delta_price_pct = self._compute_delta(
                ticker=ticker,
                prev_close=_probe_close(row.get("probes", {})),
            )
            outcome = _score_outcome(stage_then, stage_now)
            event_judgment_correct = _eval_event_judgment(
                event_ids, delta_price_pct, self.wm_store, as_of_yesterday
            )
            pnl_if_acted = _eval_pnl(decision, delta_price_pct)
            notes = f"stage: {stage_then}→{stage_now}, Δprice: {delta_price_pct:+.2f}%"

            self.wm_store.save_outcome(
                analysis_id=analysis_id,
                evaluated_at=evaluated_at,
                stage_then=stage_then,
                stage_now=stage_now,
                outcome=outcome,
                delta_price_pct=delta_price_pct,
                notes=notes,
                event_judgment_correct=event_judgment_correct,
                pnl_if_acted=pnl_if_acted,
                invalidator_triggered=None,
            )
            results.append({
                "analysis_id": analysis_id,
                "ticker": ticker,
                "stage_then": stage_then,
                "stage_now": stage_now,
                "outcome": outcome,
                "delta_price_pct": delta_price_pct,
                "event_judgment_correct": event_judgment_correct,
                "pnl_if_acted": pnl_if_acted,
            })

        return results

    def _compute_delta(self, ticker: str, prev_close: float) -> float:
        try:
            price_data = self._price_service.get_current_price(ticker)
            current = float(price_data.get("price") or 0)
            if prev_close > 0 and current > 0:
                return round((current - prev_close) / prev_close * 100, 3)
        except Exception:
            pass
        return 0.0

    def _compute_stage_now(self, ticker: str, as_of: str) -> str | None:
        try:
            state = self._world_model.build_ticker_state(ticker, {}, as_of=as_of)
            return state.stage.value
        except Exception:
            return None


def _probe_close(probes: dict[str, Any]) -> float:
    price_probe = probes.get("price_probe", {})
    return float(price_probe.get("close") or price_probe.get("last_close") or 0.0)


def _eval_event_judgment(
    event_ids: list[str],
    delta_price_pct: float,
    wm_store: Any,
    as_of: str,
) -> bool | None:
    """Check if majority of linked events' direction was correct.

    Returns True if directional consensus matched price move,
    False if not, None if no events were linked or tied.
    """
    if not event_ids:
        return None
    try:
        with wm_store.store.connect() as conn:
            placeholders = ",".join("?" * len(event_ids))
            rows = conn.execute(
                f"SELECT direction FROM interpreted_events WHERE id IN ({placeholders})",
                event_ids,
            ).fetchall()
        directions = [r[0] for r in rows]
        if not directions:
            return None
        bullish_count = sum(1 for d in directions if d == "bullish")
        bearish_count = sum(1 for d in directions if d == "bearish")
        if bullish_count > bearish_count:
            return delta_price_pct > 0
        if bearish_count > bullish_count:
            return delta_price_pct < 0
        return None  # tied
    except Exception:
        return None


def _eval_pnl(decision: str, delta_price_pct: float) -> float | None:
    """Hypothetical P&L if the decision had been acted on.

    ADD/ADD_SMALL → long → pnl = delta_price_pct
    HOLD/HOLD_WATCH → existing position → delta_price_pct
    TRIM/DO_NOT_CHASE/etc → no new position → None
    """
    if not decision:
        return None
    dec = decision.lower()
    if dec in ("add", "add_small"):
        return round(delta_price_pct, 3)
    if dec in ("hold", "hold_watch"):
        return round(delta_price_pct, 3)
    return None
