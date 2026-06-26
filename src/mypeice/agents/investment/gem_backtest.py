"""Walk-forward backtest for hidden-gem discovery.

Scoring uses only price/volume data available before each decision date —
no analyst targets, no news sentiment, no look-ahead leakage.

Risk controls (all optional, all backward-compatible defaults):
    stop_loss_pct        — exit if intra-period drawdown from entry exceeds threshold
    position_sizing      — "equal" (default) or "inverse_volatility"
    max_position_weight  — hard cap on any single position (0.0–1.0)
    max_consecutive_picks — prevent one ticker dominating successive periods
    transaction_cost_bps — round-trip cost in basis points (entry + exit)
    slippage_bps         — additional slippage per round-trip

Risk metrics added to output:
    max_drawdown_pct, worst_period_return_pct,
    annualized_volatility_pct, sharpe_ratio, calmar_ratio, total_turnover_pct

Scenario comparison:
    run_scenarios() — runs baseline + stop-loss + vol-sizing + combined

Reference:
    Jegadeesh & Titman 1993: momentum in 3-12 month windows is significant.
    Moskowitz/Ooi/Pedersen 2012: time-series momentum persists 1-12 months.
    Lo & Remorov 2017: stop-loss reduces left tail but tight stops hurt returns
        via noise triggers and costs; parameterise rather than hard-code.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol

from mypeice.agents.investment.discovery import SEED_UNIVERSE
from mypeice.agents.investment.exit_engine import ExitEngine, ExitEngineConfig, ExitPosition
from mypeice.agents.investment.prices import _normalize_ticker


class HistoricalPriceProvider(Protocol):
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


DEFAULT_EXCLUDED_TICKERS = frozenset({"QQQ", "SOXX", "ARKK"})
DEFAULT_GEM_UNIVERSE: tuple[str, ...] = tuple(
    ticker for ticker in SEED_UNIVERSE if ticker not in DEFAULT_EXCLUDED_TICKERS
)

# Scenario presets for run_scenarios()
_SCENARIOS: list[dict[str, Any]] = [
    {
        "name": "baseline",
        "label": "Baseline (equal-weight, no stop, no costs)",
        "stop_loss_pct": None,
        "position_sizing": "equal",
        "max_position_weight": 1.0,
        "max_consecutive_picks": None,
        "transaction_cost_bps": 0,
        "slippage_bps": 0,
    },
    {
        "name": "stop_loss_15",
        "label": "Stop-loss 15%",
        "stop_loss_pct": 0.15,
        "position_sizing": "equal",
        "max_position_weight": 1.0,
        "max_consecutive_picks": None,
        "transaction_cost_bps": 0,
        "slippage_bps": 0,
    },
    {
        "name": "vol_sizing",
        "label": "Inverse-volatility sizing",
        "stop_loss_pct": None,
        "position_sizing": "inverse_volatility",
        "max_position_weight": 0.50,
        "max_consecutive_picks": None,
        "transaction_cost_bps": 0,
        "slippage_bps": 0,
    },
    {
        "name": "full_controls",
        "label": "Stop-loss 15% + vol-sizing + max-consecutive 4 + 10bps costs",
        "stop_loss_pct": 0.15,
        "position_sizing": "inverse_volatility",
        "max_position_weight": 0.50,
        "max_consecutive_picks": 4,
        "transaction_cost_bps": 5,
        "slippage_bps": 5,
    },
]


class GemBacktestService:
    """Walk-forward backtest for hidden-gem discovery with optional risk controls."""

    def __init__(self, *, price_provider: HistoricalPriceProvider) -> None:
        self.price_provider = price_provider

    # ── Live candidate scoring ─────────────────────────────────────────────────

    def get_current_candidates(
        self,
        *,
        universe: list[str] | tuple[str, ...] | None = None,
        top_n: int = 5,
        lookback_days: int = 126,
        min_history_points: int = 45,
        excluded_tickers: set[str] | None = None,
    ) -> dict[str, Any]:
        """Score the universe as-of today and return the top momentum candidates.

        This is the live equivalent of `latest_train_candidates` from the backtest.
        Uses only price/volume data — no news, no analyst targets — exactly the
        same signal the backtest validated.

        Args:
            universe: tickers to score (default: DEFAULT_GEM_UNIVERSE).
            top_n: number of top candidates to return.
            lookback_days: how many days of price history to fetch for scoring.
            min_history_points: minimum trading days required to score a ticker.
            excluded_tickers: optional set of tickers to skip (e.g. already held).

        Returns:
            {
                as_of, top_n, universe_size, scored_count,
                candidates: [{ticker, score, features}, ...],
                skipped_tickers, fetch_errors,
            }
        """
        today = datetime.now(timezone.utc).date()
        symbols = _clean_universe(universe or DEFAULT_GEM_UNIVERSE)
        excluded = excluded_tickers or set()

        warmup_start = today - timedelta(days=lookback_days + 10)
        price_history, fetch_errors = self._load_price_history(symbols, warmup_start, today)

        scored: list[dict[str, Any]] = []
        skipped: list[str] = []
        for sym in symbols:
            if sym in excluded:
                skipped.append(sym)
                continue
            rows = price_history.get(sym, [])
            result = _score_as_of(rows, today, min_history_points)
            if result is not None:
                scored.append(result)
            else:
                skipped.append(sym)

        scored.sort(key=lambda r: r["score"], reverse=True)
        candidates = scored[:top_n]

        # Strip internal field used only for vol-sizing
        for c in candidates:
            c.pop("volatility_63d", None)

        return {
            "as_of": today.isoformat(),
            "top_n": top_n,
            "universe_size": len(symbols),
            "scored_count": len(scored),
            "candidates": candidates,
            "skipped_tickers": skipped,
            "fetch_errors": fetch_errors,
            "note": (
                "Score uses price/volume momentum only (same signal as backtest). "
                "Backtest-validated config: full_controls "
                "(stop 15%, inverse-vol sizing, max_consecutive 4)."
            ),
        }

    # ── Public API ─────────────────────────────────────────────────────────────

    def run_walk_forward(
        self,
        *,
        universe: list[str] | tuple[str, ...] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        lookback_days: int = 126,
        hold_days: int = 30,
        rebalance_days: int = 30,
        top_k: int = 3,
        budget: float = 10000.0,
        benchmark: str = "QQQ",
        min_history_points: int = 45,
        # ── Risk controls ──────────────────────────────────────────────────────
        stop_loss_pct: float | None = None,
        position_sizing: str = "equal",
        max_position_weight: float = 1.0,
        max_consecutive_picks: int | None = None,
        transaction_cost_bps: float = 0.0,
        slippage_bps: float = 0.0,
        exit_engine_enabled: bool = False,
        exit_engine_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a walk-forward backtest.

        New parameters (all optional — defaults reproduce the original behaviour):
            stop_loss_pct: exit when intra-period loss from entry exceeds this fraction.
                           None = no stop-loss. Typical: 0.10–0.20.
            position_sizing: "equal" (1/n each) or "inverse_volatility" (weight by 1/vol).
            max_position_weight: hard cap on any single position weight. Default 1.0 (no cap).
            max_consecutive_picks: if a ticker has been in the portfolio this many consecutive
                                   periods, exclude it next period. None = no limit.
            transaction_cost_bps: one-way transaction cost in basis points (applied twice).
            slippage_bps: one-way slippage in basis points (applied twice).
            exit_engine_enabled: simulate daily exit decisions instead of fixed-window exits.
            exit_engine_config: optional threshold overrides for ExitEngineConfig.
        """
        end = _parse_or_default_end(end_date)
        start = _parse_or_default_start(start_date, end)
        if start >= end:
            raise ValueError("start_date must be before end_date.")
        if lookback_days < 30:
            raise ValueError("lookback_days must be at least 30.")
        if hold_days < 1 or rebalance_days < 1:
            raise ValueError("hold_days and rebalance_days must be positive.")
        if top_k < 1:
            raise ValueError("top_k must be at least 1.")
        if not 0.0 < max_position_weight <= 1.0:
            raise ValueError("max_position_weight must be in (0, 1].")
        if position_sizing not in ("equal", "inverse_volatility"):
            raise ValueError("position_sizing must be 'equal' or 'inverse_volatility'.")

        symbols = _clean_universe(universe or DEFAULT_GEM_UNIVERSE)
        bench = _normalize_ticker(benchmark)
        fetch_symbols = [*symbols, bench] if bench not in symbols else symbols

        warmup_start = start - timedelta(days=lookback_days + 10)
        price_history, fetch_errors = self._load_price_history(fetch_symbols, warmup_start, end)
        benchmark_rows = price_history.get(bench, [])

        periods: list[dict[str, Any]] = []
        capital = max(0.0, float(budget))
        capital_curve: list[float] = [capital]
        skipped_periods = 0
        consecutive_counts: dict[str, int] = {}  # ticker → consecutive period count
        total_trades = 0
        total_cost_paid = 0.0
        total_turnover_pct = 0.0

        decision_date = start
        while decision_date + timedelta(days=hold_days) <= end:
            period = self._run_period(
                symbols=symbols,
                price_history=price_history,
                benchmark_rows=benchmark_rows,
                decision_date=decision_date,
                hold_days=hold_days,
                top_k=top_k,
                min_history_points=min_history_points,
                stop_loss_pct=stop_loss_pct,
                position_sizing=position_sizing,
                max_position_weight=max_position_weight,
                max_consecutive_picks=max_consecutive_picks,
                consecutive_counts=consecutive_counts,
                transaction_cost_bps=transaction_cost_bps,
                slippage_bps=slippage_bps,
                exit_engine_enabled=exit_engine_enabled,
                exit_engine_config=exit_engine_config,
            )
            if period is None:
                skipped_periods += 1
            else:
                period["starting_capital"] = round(capital, 2)
                period_cost_paid = capital * float(period.get("cost_drag", 0.0))
                period["total_cost_paid"] = round(period_cost_paid, 2)
                capital *= 1 + period["portfolio_return_net"]
                period["ending_capital"] = round(capital, 2)
                capital_curve.append(capital)
                periods.append(period)
                # Update consecutive counters
                selected = {p["ticker"] for p in period["picks"]}
                for sym in list(consecutive_counts.keys()):
                    if sym not in selected:
                        consecutive_counts.pop(sym)
                for sym in selected:
                    consecutive_counts[sym] = consecutive_counts.get(sym, 0) + 1
                total_trades += len(period["picks"])
                total_cost_paid += period_cost_paid
                total_turnover_pct += float(period.get("turnover_pct", 0.0))
            decision_date += timedelta(days=rebalance_days)

        if not periods:
            return {
                "agent": "gem_backtest",
                "status": "insufficient_data",
                "reason": "No rebalance periods had enough historical price data.",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "universe_size": len(symbols),
                "fetch_errors": fetch_errors,
            }

        benchmark_total_return = _window_return(benchmark_rows, start, end)
        total_return = (capital - budget) / budget if budget else 0.0
        period_returns_net = [float(p["portfolio_return_net"]) for p in periods]
        period_alphas = [float(p["alpha_vs_benchmark"]) for p in periods]
        all_picks = [pick for period in periods for pick in period["picks"]]
        wins = [p for p in all_picks if p["return_pct_net"] > 0]
        benchmark_beats = [p for p in all_picks if p["alpha_vs_benchmark_pct"] > 0]

        # ── Risk metrics ───────────────────────────────────────────────────────
        max_dd = _max_drawdown_from_curve(capital_curve)
        n_periods = len(periods)
        periods_per_year = 365 / max(1, hold_days)
        ann_vol = _annualized_vol(period_returns_net, periods_per_year)
        ann_return = (1 + total_return) ** (periods_per_year / n_periods) - 1 if n_periods else 0.0
        sharpe = (ann_return / ann_vol) if ann_vol > 0 else 0.0
        calmar = (ann_return / abs(max_dd)) if max_dd < 0 else float("inf")
        worst_period = min(period_returns_net) if period_returns_net else 0.0

        stops_fired = sum(1 for p in all_picks if p.get("stop_fired", False))
        exit_trigger_counts = Counter(str(p.get("exit_trigger") or "fixed_window") for p in all_picks)

        return {
            "agent": "gem_backtest",
            "status": "completed",
            "method": (
                "Walk-forward train/test: score with prior price/volume data only, "
                "buy top candidates, hold through the test window, compare with QQQ."
            ),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            # Parameters
            "lookback_days": lookback_days,
            "hold_days": hold_days,
            "rebalance_days": rebalance_days,
            "top_k": top_k,
            "budget": round(budget, 2),
            "stop_loss_pct": stop_loss_pct,
            "position_sizing": position_sizing,
            "max_position_weight": max_position_weight,
            "max_consecutive_picks": max_consecutive_picks,
            "transaction_cost_bps": transaction_cost_bps,
            "slippage_bps": slippage_bps,
            "exit_engine_enabled": exit_engine_enabled,
            "exit_engine_config": exit_engine_config or {},
            # Returns
            "final_value": round(capital, 2),
            "total_return_pct": round(total_return * 100, 2),
            "benchmark": bench,
            "benchmark_return_pct": _round_pct(benchmark_total_return),
            "alpha_vs_benchmark_pct": _round_pct(total_return - benchmark_total_return),
            "periods_tested": len(periods),
            "skipped_periods": skipped_periods,
            "universe_size": len(symbols),
            "hit_rate_pct": round(len(wins) / len(all_picks) * 100, 2) if all_picks else 0.0,
            "beat_benchmark_rate_pct": (
                round(len(benchmark_beats) / len(all_picks) * 100, 2) if all_picks else 0.0
            ),
            "average_period_return_pct": _round_pct(_mean(period_returns_net)),
            "average_period_alpha_pct": _round_pct(_mean(period_alphas)),
            # Risk metrics
            "max_drawdown_pct": round(max_dd * 100, 2),
            "worst_period_return_pct": round(worst_period * 100, 2),
            "annualized_volatility_pct": round(ann_vol * 100, 2),
            "sharpe_ratio": round(sharpe, 3),
            "calmar_ratio": round(calmar, 3) if calmar != float("inf") else None,
            "total_turnover_pct": round(total_turnover_pct, 2),
            "stops_fired": stops_fired,
            "exit_trigger_counts": dict(exit_trigger_counts),
            "total_cost_paid": round(total_cost_paid, 2),
            # Detail
            "top_ticker_stats": _ticker_stats(all_picks),
            "latest_train_candidates": periods[-1]["ranked_candidates"][: min(10, top_k * 3)],
            "periods": periods,
            "fetch_errors": fetch_errors,
            "warnings": _build_warnings(
                stop_loss_pct, transaction_cost_bps, slippage_bps, stops_fired
            ),
        }

    def run_scenarios(
        self,
        *,
        universe: list[str] | tuple[str, ...] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        lookback_days: int = 126,
        hold_days: int = 30,
        rebalance_days: int = 30,
        top_k: int = 3,
        budget: float = 10000.0,
        benchmark: str = "QQQ",
        min_history_points: int = 45,
    ) -> dict[str, Any]:
        """Run four preset scenarios and return a side-by-side comparison.

        Scenarios:
          baseline         — equal-weight, no stop, no costs
          stop_loss_15     — stop-loss at 15%, else baseline
          vol_sizing       — inverse-volatility sizing + 50% position cap
          full_controls    — stop-loss 15% + vol-sizing + max_consecutive 4 + 10bps total cost

        Returns a dict with a "comparison" list (one row per scenario) and
        full per-scenario results under "results".
        """
        results: dict[str, dict[str, Any]] = {}
        for scenario in _SCENARIOS:
            params = {k: v for k, v in scenario.items() if k not in ("name", "label")}
            results[scenario["name"]] = self.run_walk_forward(
                universe=universe,
                start_date=start_date,
                end_date=end_date,
                lookback_days=lookback_days,
                hold_days=hold_days,
                rebalance_days=rebalance_days,
                top_k=top_k,
                budget=budget,
                benchmark=benchmark,
                min_history_points=min_history_points,
                stop_loss_pct=params["stop_loss_pct"],
                position_sizing=params["position_sizing"],
                max_position_weight=params["max_position_weight"],
                max_consecutive_picks=params["max_consecutive_picks"],
                transaction_cost_bps=params["transaction_cost_bps"],
                slippage_bps=params["slippage_bps"],
            )

        comparison = []
        for scenario in _SCENARIOS:
            r = results[scenario["name"]]
            if r["status"] == "insufficient_data":
                comparison.append({"scenario": scenario["name"], "label": scenario["label"],
                                   "status": "insufficient_data"})
                continue
            comparison.append({
                "scenario": scenario["name"],
                "label": scenario["label"],
                "total_return_pct": r["total_return_pct"],
                "benchmark_return_pct": r["benchmark_return_pct"],
                "alpha_vs_benchmark_pct": r["alpha_vs_benchmark_pct"],
                "max_drawdown_pct": r["max_drawdown_pct"],
                "worst_period_return_pct": r["worst_period_return_pct"],
                "sharpe_ratio": r["sharpe_ratio"],
                "calmar_ratio": r["calmar_ratio"],
                "hit_rate_pct": r["hit_rate_pct"],
                "beat_benchmark_rate_pct": r["beat_benchmark_rate_pct"],
                "stops_fired": r["stops_fired"],
                "total_cost_paid": r["total_cost_paid"],
                "final_value": r["final_value"],
            })

        return {
            "agent": "gem_backtest_scenarios",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "start_date": results["baseline"].get("start_date"),
            "end_date": results["baseline"].get("end_date"),
            "comparison": comparison,
            "results": results,
        }

    # ── Internal ───────────────────────────────────────────────────────────────

    def _load_price_history(
        self,
        symbols: list[str],
        start: date,
        end: date,
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
        histories: dict[str, list[dict[str, Any]]] = {}
        errors: dict[str, str] = {}
        for symbol in symbols:
            try:
                rows = self.price_provider.get_price_range(
                    symbol, start.isoformat(), end.isoformat()
                )
                histories[symbol] = sorted(
                    [row for row in rows if row.get("close")],
                    key=lambda row: str(row["date"]),
                )
            except Exception as exc:
                errors[symbol] = str(exc)
        return histories, errors

    def _run_period(
        self,
        *,
        symbols: list[str],
        price_history: dict[str, list[dict[str, Any]]],
        benchmark_rows: list[dict[str, Any]],
        decision_date: date,
        hold_days: int,
        top_k: int,
        min_history_points: int,
        stop_loss_pct: float | None,
        position_sizing: str,
        max_position_weight: float,
        max_consecutive_picks: int | None,
        consecutive_counts: dict[str, int],
        transaction_cost_bps: float,
        slippage_bps: float,
        exit_engine_enabled: bool = False,
        exit_engine_config: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        exit_date = decision_date + timedelta(days=hold_days)

        # Score candidates
        ranked: list[dict[str, Any]] = []
        for symbol in symbols:
            # Skip if max_consecutive_picks exceeded
            if (
                max_consecutive_picks is not None
                and consecutive_counts.get(symbol, 0) >= max_consecutive_picks
            ):
                continue
            rows = price_history.get(symbol, [])
            score = _score_as_of(rows, decision_date, min_history_points)
            if score is not None:
                ranked.append(score)

        ranked.sort(key=lambda row: row["score"], reverse=True)

        # Determine position weights
        candidates = ranked[:top_k]
        if not candidates:
            return None

        weights = _compute_weights(
            candidates, price_history, decision_date,
            method=position_sizing, max_weight=max_position_weight
        )

        # Round-trip cost fraction per position
        rt_cost = (transaction_cost_bps + slippage_bps) * 2 / 10000.0

        benchmark_return = _window_return(benchmark_rows, decision_date, exit_date)
        picks: list[dict[str, Any]] = []
        total_cost_paid = 0.0
        exit_engine = ExitEngine(ExitEngineConfig.from_dict(exit_engine_config)) if exit_engine_enabled else None

        for candidate, weight in zip(candidates, weights, strict=True):
            rows = price_history.get(candidate["ticker"], [])
            if exit_engine is not None:
                exit_result = _window_return_with_exit_engine(
                    rows=rows,
                    benchmark_rows=benchmark_rows,
                    decision_date=decision_date,
                    exit_date=exit_date,
                    exit_engine=exit_engine,
                    ticker=candidate["ticker"],
                    max_holding_days=hold_days,
                )
                raw_return = exit_result["return"]
                stop_fired = exit_result["exit_trigger"] == "hard_stop"
                exit_d = exit_result["exit_date"]
            else:
                raw_return, stop_fired, exit_d = _window_return_with_stop(
                    rows, decision_date, exit_date, stop_loss_pct
                )
                exit_result = _fixed_window_exit_result(
                    exit_trigger="hard_stop" if stop_fired else "fixed_window",
                    exit_decision="sell" if stop_fired else "time_exit",
                )
            if math.isnan(raw_return):
                continue
            cost = weight * rt_cost
            net_return = raw_return - rt_cost  # cost applied regardless of weight
            total_cost_paid += cost
            picks.append({
                "ticker": candidate["ticker"],
                "score": candidate["score"],
                "weight": round(weight, 4),
                "entry_date": _first_on_or_after(rows, decision_date)["date"],
                "exit_date": exit_d,
                "return_pct": _round_pct(raw_return),
                "return_pct_net": _round_pct(net_return),
                "benchmark_return_pct": _round_pct(benchmark_return),
                "alpha_vs_benchmark_pct": _round_pct(net_return - benchmark_return),
                "stop_fired": stop_fired,
                "exit_trigger": exit_result["exit_trigger"],
                "exit_decision": exit_result["exit_decision"],
                "holding_days": exit_result["holding_days"],
                "max_favorable_excursion": exit_result["max_favorable_excursion"],
                "max_adverse_excursion": exit_result["max_adverse_excursion"],
                "gave_back_pct": exit_result["gave_back_pct"],
                "entry_event_type": "price_momentum",
                "exit_event_type": exit_result["exit_event_type"],
                "profit_protection_hit": exit_result["profit_protection_hit"],
                "time_stop_hit": exit_result["time_stop_hit"],
                "thesis_invalidated": exit_result["thesis_invalidated"],
                "trim_then_final_exit": exit_result["trim_then_final_exit"],
                "exit_decision_evidence": exit_result["decision_evidence"],
                "features": candidate["features"],
            })

        if not picks:
            return None

        portfolio_return_net = sum(
            p["weight"] * p["return_pct_net"] / 100 for p in picks
        )
        portfolio_return_gross = sum(
            p["weight"] * p["return_pct"] / 100 for p in picks
        )
        invested_weight = sum(float(p["weight"]) for p in picks)
        return {
            "decision_date": decision_date.isoformat(),
            "test_exit_date": exit_date.isoformat(),
            "portfolio_return": round(portfolio_return_gross, 6),   # kept for compat
            "portfolio_return_net": round(portfolio_return_net, 6),
            "portfolio_return_pct": _round_pct(portfolio_return_gross),
            "portfolio_return_pct_net": _round_pct(portfolio_return_net),
            "benchmark_return": round(benchmark_return, 6),
            "benchmark_return_pct": _round_pct(benchmark_return),
            "alpha_vs_benchmark": round(portfolio_return_net - benchmark_return, 6),
            "alpha_vs_benchmark_pct": _round_pct(portfolio_return_net - benchmark_return),
            "cost_drag": round(total_cost_paid, 6),
            "cash_weight": round(max(0.0, 1.0 - invested_weight), 4),
            "turnover_pct": round(invested_weight * 200, 2),
            "picks": picks,
            "ranked_candidates": ranked[: min(20, len(ranked))],
        }


# ── Scoring (unchanged — tested separately) ───────────────────────────────────

def _score_as_of(
    rows: list[dict[str, Any]],
    decision_date: date,
    min_history_points: int,
) -> dict[str, Any] | None:
    history = [row for row in rows if _row_date(row) < decision_date]
    if len(history) < min_history_points:
        return None

    closes = [float(row["close"]) for row in history]
    volumes = [float(row.get("volume") or 0) for row in history]
    ticker = str(history[-1]["ticker"]).upper()
    ret_21 = _return_over(closes, 21)
    ret_63 = _return_over(closes, 63)
    ret_126 = _return_over(closes, 126)
    volatility_63 = _volatility(closes[-64:])
    drawdown_63 = _max_drawdown(closes[-63:])
    volume_trend = _volume_trend(volumes)
    high_252 = max(closes[-252:]) if len(closes) >= 2 else closes[-1]
    low_252 = min(closes[-252:]) if len(closes) >= 2 else closes[-1]
    current_price = closes[-1]
    price_vs_52w_high = (
        current_price / high_252 if high_252 > 0 else 1.0
    )
    range_position_252 = (
        (current_price - low_252) / (high_252 - low_252)
        if high_252 > low_252 else 1.0
    )
    trend_entry_score = _trend_entry_score(
        ret_21=ret_21,
        ret_63=ret_63,
        price_vs_52w_high=price_vs_52w_high,
        range_position_252=range_position_252,
        volume_trend=volume_trend,
        drawdown_63=drawdown_63,
    )
    late_stage_penalty = _late_stage_penalty(
        ret_21=ret_21,
        ret_63=ret_63,
        price_vs_52w_high=price_vs_52w_high,
    )

    score = 50.0
    score += ret_21 * 100 * 0.20
    score += ret_63 * 100 * 0.45
    score += ret_126 * 100 * 0.20
    score += max(-10.0, min(12.0, volume_trend * 10))
    score += trend_entry_score * 18.0
    score -= min(18.0, volatility_63 * 100 * 0.45)
    score -= min(18.0, abs(drawdown_63) * 100 * 0.35)
    score -= late_stage_penalty * 28.0

    return {
        "ticker": ticker,
        "score": round(max(0.0, min(100.0, score)), 2),
        "score_raw": round(score, 2),   # uncapped; >100 means very strong momentum
        "score_capped": score > 100.0,  # flag so dashboard can show ⚡
        "volatility_63d": volatility_63,   # exposed so vol-sizing can use it
        "features": {
            "momentum_21d_pct": _round_pct(ret_21),
            "momentum_63d_pct": _round_pct(ret_63),
            "momentum_126d_pct": _round_pct(ret_126),
            "volatility_63d_pct": _round_pct(volatility_63),
            "max_drawdown_63d_pct": _round_pct(drawdown_63),
            "volume_trend": round(volume_trend, 4),
            "price_vs_52w_high_pct": _round_pct(price_vs_52w_high - 1.0),
            "range_position_252d": round(range_position_252, 4),
            "trend_entry_score": round(trend_entry_score, 4),
            "late_stage_penalty": round(late_stage_penalty, 4),
        },
    }


def _trend_entry_score(
    *,
    ret_21: float,
    ret_63: float,
    price_vs_52w_high: float,
    range_position_252: float,
    volume_trend: float,
    drawdown_63: float,
) -> float:
    """Reward names still trending but not yet obviously late-stage.

    Best zone:
    - strong but not euphoric 1m / 3m momentum
    - trading ~85-97% of the 52w high
    - upper-half of yearly range
    - healthy volume expansion
    - no deep recent drawdown
    """
    momentum_21 = _band_score(ret_21, floor=0.06, sweet_low=0.10, sweet_high=0.24, ceiling=0.40)
    momentum_63 = _band_score(ret_63, floor=0.12, sweet_low=0.20, sweet_high=0.55, ceiling=1.10)
    high_distance = _band_score(
        price_vs_52w_high,
        floor=0.78,
        sweet_low=0.86,
        sweet_high=0.97,
        ceiling=1.01,
    )
    range_score = min(1.0, max(0.0, (range_position_252 - 0.45) / 0.40))
    volume_score = min(1.0, max(0.0, (volume_trend + 0.20) / 0.60))
    drawdown_score = min(1.0, max(0.0, 1.0 - (abs(drawdown_63) / 0.22)))
    return (
        0.24 * momentum_21
        + 0.24 * momentum_63
        + 0.22 * high_distance
        + 0.12 * range_score
        + 0.10 * volume_score
        + 0.08 * drawdown_score
    )


def _late_stage_penalty(
    *,
    ret_21: float,
    ret_63: float,
    price_vs_52w_high: float,
) -> float:
    """Penalise setups that look too extended for alpha-lab entry timing."""
    penalty = 0.0
    penalty += min(1.0, max(0.0, (ret_21 - 0.30) / 0.18))
    penalty += min(1.0, max(0.0, (ret_63 - 0.85) / 0.70))
    penalty += min(1.0, max(0.0, (price_vs_52w_high - 0.985) / 0.02))
    return min(1.0, penalty / 2.2)


def _band_score(
    value: float,
    *,
    floor: float,
    sweet_low: float,
    sweet_high: float,
    ceiling: float,
) -> float:
    if value <= floor or value >= ceiling:
        return 0.0
    if sweet_low <= value <= sweet_high:
        return 1.0
    if value < sweet_low:
        return (value - floor) / max(sweet_low - floor, 1e-9)
    return (ceiling - value) / max(ceiling - sweet_high, 1e-9)


# ── Position sizing ───────────────────────────────────────────────────────────

def _compute_weights(
    candidates: list[dict[str, Any]],
    price_history: dict[str, list[dict[str, Any]]],
    decision_date: date,
    method: str,
    max_weight: float,
) -> list[float]:
    """Return normalised position weights for the selected candidates."""
    n = len(candidates)
    if n == 0:
        return []

    if method == "equal":
        raw = [1.0 / n] * n
    else:  # inverse_volatility
        vols = []
        for c in candidates:
            vol = c.get("volatility_63d") or 0.0
            vols.append(vol if vol > 1e-6 else 1e-6)   # floor to avoid div/0
        inv_vols = [1.0 / v for v in vols]
        total = sum(inv_vols)
        raw = [iv / total for iv in inv_vols]

    # Apply max_position_weight cap iteratively
    weights = _cap_weights(raw, max_weight)
    return weights


def _cap_weights(raw: list[float], cap: float) -> list[float]:
    """Cap weights and redistribute excess when possible.

    If the cap is too low to deploy 100% across the selected names, the
    returned weights intentionally sum below 1.0. The remainder is treated as
    cash by the portfolio return calculation.
    """
    weights = list(raw)
    if cap * len(weights) < 1.0:
        return [min(w, cap) for w in weights]
    for _ in range(20):   # converge within a few iterations
        capped = [min(w, cap) for w in weights]
        excess = sum(raw) - sum(capped)
        if excess < 1e-9:
            return capped
        # Redistribute excess to uncapped positions proportionally
        uncapped_total = sum(w for w in capped if w < cap)
        if uncapped_total < 1e-9:
            break
        weights = [
            w + excess * (w / uncapped_total) if w < cap else cap
            for w in capped
        ]
    # Renormalise only when the requested cap can support full deployment.
    total = sum(weights)
    return [w / total for w in weights] if total > 0 else weights


# ── Stop-loss simulation ──────────────────────────────────────────────────────

def _window_return_with_stop(
    rows: list[dict[str, Any]],
    decision_date: date,
    exit_date: date,
    stop_loss_pct: float | None,
) -> tuple[float, bool, str]:
    """Return (return_fraction, stop_fired, actual_exit_date_str).

    If stop_loss_pct is None, behaves identically to the original _window_return.
    Stop is triggered when the intraperiod low, if available, or close drops below
    entry_price * (1 - stop_loss_pct) at any point during the hold window.
    """
    if not rows:
        return math.nan, False, exit_date.isoformat()

    entry_row = _first_on_or_after(rows, decision_date)
    entry_price = float(entry_row["close"])
    if entry_price <= 0:
        return math.nan, False, exit_date.isoformat()

    if stop_loss_pct is None:
        exit_row = _first_on_or_after(rows, exit_date)
        exit_price = float(exit_row["close"])
        ret = (exit_price - entry_price) / entry_price
        return ret, False, str(exit_row["date"])

    stop_price = entry_price * (1.0 - stop_loss_pct)
    hold_rows = [r for r in rows
                 if decision_date <= _row_date(r) <= exit_date]

    for row in hold_rows:
        trigger_price = float(row.get("low") or row["close"])
        if trigger_price <= stop_price:
            ret = (stop_price - entry_price) / entry_price
            return ret, True, str(row["date"])

    # No stop triggered
    exit_row = _first_on_or_after(rows, exit_date)
    exit_price = float(exit_row["close"])
    ret = (exit_price - entry_price) / entry_price
    return ret, False, str(exit_row["date"])


def _window_return_with_exit_engine(
    *,
    rows: list[dict[str, Any]],
    benchmark_rows: list[dict[str, Any]],
    decision_date: date,
    exit_date: date,
    exit_engine: ExitEngine,
    ticker: str,
    max_holding_days: int,
) -> dict[str, Any]:
    if not rows:
        return _fixed_window_exit_result(return_value=math.nan, exit_date=exit_date.isoformat())

    entry_row = _first_on_or_after(rows, decision_date)
    entry_date = _row_date(entry_row)
    entry_price = float(entry_row["close"])
    if entry_price <= 0:
        return _fixed_window_exit_result(return_value=math.nan, exit_date=exit_date.isoformat())

    position = ExitPosition(
        ticker=ticker,
        entry_date=entry_date,
        entry_price=entry_price,
        event_type="price_momentum",
        news_quality="unknown",
        entry_state="buy_probe",
        position_role="active_profit",
        max_holding_days=max_holding_days,
    )
    hold_rows = [
        row for row in rows
        if entry_date <= _row_date(row) <= exit_date
    ]
    if not hold_rows:
        return _fixed_window_exit_result(return_value=math.nan, exit_date=exit_date.isoformat())

    existing_stop: float | None = None
    profit_protection_taken = False
    trim_then_final_exit = False
    last_decision = None
    for index, row in enumerate(hold_rows, start=1):
        current_date = _row_date(row)
        path_so_far = hold_rows[:index]
        bench_so_far = [
            b for b in benchmark_rows
            if entry_date <= _row_date(b) <= current_date
        ]
        decision = exit_engine.evaluate(
            position,
            price_path=path_so_far,
            benchmark_path=bench_so_far,
            existing_stop=existing_stop,
            profit_protection_taken=profit_protection_taken,
        )
        last_decision = decision
        if decision.new_stop is not None:
            existing_stop = decision.new_stop
        if decision.trigger == "profit_protection":
            profit_protection_taken = True
            trim_then_final_exit = True
            continue
        if decision.decision in ("sell", "time_exit"):
            exit_price = float(row["close"])
            ret = (exit_price - entry_price) / entry_price
            result = _exit_engine_result(
                decision=decision.to_dict(),
                return_value=ret,
                exit_date=str(row["date"]),
            )
            result["trim_then_final_exit"] = trim_then_final_exit
            return result

    final_row = hold_rows[-1]
    final_price = float(final_row["close"])
    ret = (final_price - entry_price) / entry_price
    if last_decision is None:
        return _fixed_window_exit_result(return_value=ret, exit_date=str(final_row["date"]))
    result = _exit_engine_result(
        decision={
            **last_decision.to_dict(),
            "decision": "time_exit",
            "trigger": "max_holding_exit",
        },
        return_value=ret,
        exit_date=str(final_row["date"]),
    )
    result["trim_then_final_exit"] = trim_then_final_exit
    return result


def _exit_engine_result(
    *,
    decision: dict[str, Any],
    return_value: float,
    exit_date: str,
) -> dict[str, Any]:
    evidence = decision.get("evidence") if isinstance(decision.get("evidence"), dict) else {}
    peak_return = _float_or_zero(evidence.get("peak_return"))
    current_return = _float_or_zero(evidence.get("current_return"))
    return {
        "return": return_value,
        "exit_date": exit_date,
        "exit_trigger": decision.get("trigger") or "unknown",
        "exit_decision": decision.get("decision") or "hold",
        "holding_days": evidence.get("holding_days"),
        "max_favorable_excursion": evidence.get("max_favorable_excursion"),
        "max_adverse_excursion": evidence.get("max_adverse_excursion"),
        "gave_back_pct": round(max(0.0, peak_return - current_return) * 100, 2),
        "exit_event_type": evidence.get("exit_event_type"),
        "profit_protection_hit": decision.get("trigger") == "profit_protection",
        "time_stop_hit": decision.get("trigger") in ("time_stop", "max_holding_exit"),
        "thesis_invalidated": decision.get("trigger") == "thesis_invalidation",
        "trim_then_final_exit": False,
        "decision_evidence": decision,
    }


def _fixed_window_exit_result(
    *,
    return_value: float | None = None,
    exit_date: str | None = None,
    exit_trigger: str = "fixed_window",
    exit_decision: str = "time_exit",
) -> dict[str, Any]:
    return {
        "return": math.nan if return_value is None else return_value,
        "exit_date": exit_date or "",
        "exit_trigger": exit_trigger,
        "exit_decision": exit_decision,
        "holding_days": None,
        "max_favorable_excursion": None,
        "max_adverse_excursion": None,
        "gave_back_pct": None,
        "exit_event_type": None,
        "profit_protection_hit": False,
        "time_stop_hit": exit_trigger in ("time_stop", "fixed_window"),
        "thesis_invalidated": False,
        "trim_then_final_exit": False,
        "decision_evidence": {},
    }


# ── Risk metric helpers ───────────────────────────────────────────────────────

def _max_drawdown_from_curve(curve: list[float]) -> float:
    """Max peak-to-trough drawdown from an equity curve. Returns negative or 0."""
    if len(curve) < 2:
        return 0.0
    peak = curve[0]
    max_dd = 0.0
    for v in curve:
        peak = max(peak, v)
        if peak > 0:
            dd = (v - peak) / peak
            max_dd = min(max_dd, dd)
    return max_dd


def _annualized_vol(period_returns: list[float], periods_per_year: float) -> float:
    if len(period_returns) < 2:
        return 0.0
    try:
        std = statistics.stdev(period_returns)
    except statistics.StatisticsError:
        return 0.0
    return std * math.sqrt(periods_per_year)


def _build_warnings(
    stop_loss_pct: float | None,
    transaction_cost_bps: float,
    slippage_bps: float,
    stops_fired: int,
) -> list[str]:
    w = [
        "This is a historical simulation, not a guarantee of future returns.",
        (
            "Current-news and current-analyst data are intentionally excluded "
            "to avoid look-ahead bias."
        ),
        (
            "Small-cap candidates can have liquidity, dilution, and gap-risk "
            "not captured here."
        ),
    ]
    if stop_loss_pct is not None:
        w.append(
            f"Stop-loss at {stop_loss_pct * 100:.0f}% fired {stops_fired} time(s). "
            "Per Lo/Remorov 2017: too-tight stops may hurt returns via noise "
            "triggers and transaction costs."
        )
    if transaction_cost_bps == 0 and slippage_bps == 0:
        w.append(
            "Transaction costs and slippage are set to 0. "
            "Set transaction_cost_bps and slippage_bps for a more realistic simulation."
        )
    return w


# ── Utility functions (unchanged) ─────────────────────────────────────────────

def _clean_universe(universe: list[str] | tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    clean: list[str] = []
    for ticker in universe:
        try:
            symbol = _normalize_ticker(ticker)
        except ValueError:
            continue
        if symbol not in seen:
            seen.add(symbol)
            clean.append(symbol)
    return clean


def _parse_or_default_end(value: str | None) -> date:
    if value:
        return date.fromisoformat(value)
    return datetime.now(timezone.utc).date()


def _parse_or_default_start(value: str | None, end: date) -> date:
    if value:
        return date.fromisoformat(value)
    return end - timedelta(days=365)


def _row_date(row: dict[str, Any]) -> date:
    return date.fromisoformat(str(row["date"])[:10])


def _return_over(closes: list[float], window: int) -> float:
    if len(closes) < 2:
        return 0.0
    start_index = max(0, len(closes) - window - 1)
    start = closes[start_index]
    end = closes[-1]
    return (end - start) / start if start else 0.0


def _volatility(closes: list[float]) -> float:
    returns = [
        (closes[i] - closes[i - 1]) / closes[i - 1]
        for i in range(1, len(closes))
        if closes[i - 1]
    ]
    if len(returns) < 2:
        return 0.0
    avg = _mean(returns)
    variance = sum((r - avg) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(variance)


def _max_drawdown(closes: list[float]) -> float:
    if not closes:
        return 0.0
    peak = closes[0]
    max_dd = 0.0
    for close in closes:
        peak = max(peak, close)
        if peak:
            max_dd = min(max_dd, (close - peak) / peak)
    return max_dd


def _volume_trend(volumes: list[float]) -> float:
    if len(volumes) < 40:
        return 0.0
    recent = _mean(volumes[-20:])
    prior = _mean(volumes[-40:-20])
    return (recent - prior) / prior if prior else 0.0


def _first_on_or_after(rows: list[dict[str, Any]], target: date) -> dict[str, Any]:
    for row in rows:
        if _row_date(row) >= target:
            return row
    return rows[-1]


def _window_return(rows: list[dict[str, Any]], start: date, end: date) -> float:
    if not rows:
        return math.nan
    entry = _first_on_or_after(rows, start)
    exit_row = _first_on_or_after(rows, end)
    entry_price = float(entry["close"])
    exit_price = float(exit_row["close"])
    return (exit_price - entry_price) / entry_price if entry_price else math.nan


def _mean(values: list[float]) -> float:
    clean = [v for v in values if not math.isnan(v)]
    return sum(clean) / len(clean) if clean else 0.0


def _round_pct(value: float) -> float:
    if math.isnan(value):
        return 0.0
    return round(value * 100, 2)


def _float_or_zero(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _ticker_stats(picks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter(str(pick["ticker"]) for pick in picks)
    returns: dict[str, list[float]] = defaultdict(list)
    alphas: dict[str, list[float]] = defaultdict(list)
    for pick in picks:
        ticker = str(pick["ticker"])
        returns[ticker].append(float(pick.get("return_pct_net", pick.get("return_pct", 0))))
        alphas[ticker].append(float(pick["alpha_vs_benchmark_pct"]))
    rows = [
        {
            "ticker": ticker,
            "times_selected": count,
            "avg_return_pct": round(_mean(returns[ticker]), 2),
            "avg_alpha_pct": round(_mean(alphas[ticker]), 2),
        }
        for ticker, count in counts.items()
    ]
    rows.sort(key=lambda row: (row["avg_alpha_pct"], row["times_selected"]), reverse=True)
    return rows[:10]
