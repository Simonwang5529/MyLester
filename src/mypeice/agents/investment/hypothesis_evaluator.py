from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker

HORIZONS = (5, 10)


class HypothesisEvaluator:
    """Daily rule-based evaluator for active hypotheses."""

    def __init__(
        self,
        tracker: HypothesisTracker,
        price_service: Any,
        *,
        benchmark: str = "QQQ",
    ) -> None:
        self.tracker = tracker
        self.price_service = price_service
        self.benchmark = benchmark.upper()

    def run_daily_evaluation(self, *, as_of: str) -> dict[str, Any]:
        evaluated = 0
        skipped = 0
        errors: list[dict[str, Any]] = []

        for horizon in HORIZONS:
            eligible = self.tracker.get_unevaluated_hypotheses(
                horizon_days=horizon, before_date=as_of
            )
            for hyp in eligible:
                try:
                    result = self.evaluate_hypothesis(
                        hyp["id"], as_of=as_of, horizon_days=horizon
                    )
                    if result["result"] != "pending":
                        evaluated += 1
                    else:
                        skipped += 1
                except Exception as exc:
                    errors.append({"hypothesis_id": hyp["id"], "error": str(exc)})
                    skipped += 1

        return {
            "as_of": as_of,
            "evaluated": evaluated,
            "skipped": skipped,
            "errors": errors,
        }

    def evaluate_hypothesis(
        self,
        hyp_id: str,
        *,
        as_of: str,
        horizon_days: int | None = None,
    ) -> dict[str, Any]:
        hyp = self.tracker.get_hypothesis(hyp_id)
        if hyp is None:
            return {"hypothesis_id": hyp_id, "result": "pending", "error": "not_found"}

        window = horizon_days or hyp["expected_window_days"]
        signal_day = date.fromisoformat(str(hyp["as_of"])[:10])
        eval_day = date.fromisoformat(as_of[:10])

        tickers = hyp.get("affected_tickers") or []
        price_evidence: dict[str, float] = {}
        for ticker in tickers:
            ret = _return_over_window(self.price_service, ticker, signal_day, eval_day)
            if ret is not None:
                price_evidence[ticker] = ret

        benchmark_ret = _return_over_window(
            self.price_service, self.benchmark, signal_day, eval_day
        )

        result = _classify_result(
            hyp["expected_direction"],
            tickers,
            price_evidence,
            benchmark_ret,
        )
        conclusion = _build_conclusion(hyp, price_evidence, benchmark_ret, result)

        outcome_id = self.tracker.save_hypothesis_outcome(
            hypothesis_id=hyp_id,
            evaluated_at=as_of,
            horizon_days=window,
            result=result,
            price_evidence=price_evidence,
            rs_evidence={},
            invalidator_triggered=(result == "invalidated"),
            conclusion=conclusion,
        )

        if result in ("confirmed", "invalidated"):
            self.tracker.update_hypothesis_status(hyp_id, status=result)

        return {
            "hypothesis_id": hyp_id,
            "outcome_id": outcome_id,
            "result": result,
            "price_evidence": price_evidence,
            "benchmark_return": benchmark_ret,
            "conclusion": conclusion,
        }


# ── helpers ───────────────────────────────────────────────────────────────────

def _return_over_window(
    price_service: Any,
    ticker: str,
    signal_day: date,
    eval_day: date,
) -> float | None:
    end = eval_day + timedelta(days=2)
    try:
        rows = price_service.get_price_range(
            ticker, signal_day.isoformat(), end.isoformat()
        )
    except Exception:
        return None
    if not rows:
        return None
    closes = [float(r["close"]) for r in rows if r.get("close")]
    if len(closes) < 2:
        return None
    return round((closes[-1] - closes[0]) / closes[0] * 100, 3)


def _classify_result(
    expected_direction: str,
    tickers: list[str],
    price_evidence: dict[str, float],
    benchmark_ret: float | None,
) -> str:
    if not price_evidence:
        return "pending"

    bm = benchmark_ret or 0.0

    # Pairwise comparison: first ticker vs second ticker
    if len(tickers) >= 2 and tickers[0] in price_evidence and tickers[1] in price_evidence:
        leader_ret = price_evidence[tickers[0]]
        laggard_ret = price_evidence[tickers[1]]
        spread = leader_ret - laggard_ret

        if expected_direction == "outperform":
            if spread > 2.0:
                return "confirmed"
            if spread < -2.0:
                return "invalidated"
            return "pending"

        if expected_direction == "underperform":
            if spread < -2.0:
                return "confirmed"
            if spread > 2.0:
                return "invalidated"
            return "pending"

    # Single-ticker or partial data: compare against benchmark
    rets = [price_evidence[t] for t in tickers if t in price_evidence]
    if not rets:
        return "pending"
    avg_ret = sum(rets) / len(rets)

    if expected_direction == "outperform":
        if avg_ret > bm + 1.0:
            return "confirmed"
        if avg_ret < bm - 2.0:
            return "invalidated"
        return "pending"

    if expected_direction == "underperform":
        if avg_ret < bm - 1.0:
            return "confirmed"
        if avg_ret > bm + 2.0:
            return "invalidated"
        return "pending"

    return "pending"


def _build_conclusion(
    hyp: dict[str, Any],
    price_evidence: dict[str, float],
    benchmark_ret: float | None,
    result: str,
) -> str:
    tickers = hyp.get("affected_tickers", [])
    bm = f"QQQ {benchmark_ret:+.1f}%" if benchmark_ret is not None else "QQQ N/A"
    parts = [f"Result: {result}. {bm}."]
    for ticker in tickers[:4]:
        ret = price_evidence.get(ticker)
        if ret is not None:
            parts.append(f"{ticker} {ret:+.1f}%.")
    return " ".join(parts)
