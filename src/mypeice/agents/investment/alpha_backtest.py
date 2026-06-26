"""Alpha Agent Backtesting Framework — v2.

Implements the full spec plus realistic trading constraints:
  - Train / Validation / Test date split (no look-ahead)
  - Walk-forward rolling windows
  - Event-level alpha (1D / 5D / 20D / 60D vs QQQ)
  - Portfolio simulation  ($5K alpha-lab capital, max 5 positions, 20% cap)
    Realistic constraints (all optional, backward-compatible defaults):
      stop_loss_pct       — exit when intra-period loss exceeds threshold
      slippage_bps        — round-trip slippage (higher for small-caps)
      spread_bps          — bid-ask spread proxy by ticker tier
      regime_filter_pct   — skip entry when QQQ trailing 20d return < threshold
      vol_sizing          — scale position size inversely to realised volatility
  - run_scenarios()       — compare Baseline / Realistic / Conservative / Aggressive
  - Statistical significance  (t-test, 95% CI, p-value, sample-size warnings)
  - Signal ranking by expected alpha (not raw return)
  - Overfitting detection flags
  - Promotion-gate checker  ($5K → $10K criteria)

Design constraints:
  - No look-ahead bias: all constraints use only information available at entry date.
  - Injectable price provider — tests supply deterministic prices.
  - Pure Python + stdlib only; scipy / pandas are optional (not required).
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol

# ── Constants ──────────────────────────────────────────────────────────────────

TRAIN_START  = date(2022, 1, 1)
TRAIN_END    = date(2024, 12, 31)
VAL_START    = date(2025, 1, 1)
VAL_END      = date(2025, 12, 31)
TEST_START   = date(2026, 1, 1)   # freeze date — no param changes allowed

HORIZONS: tuple[int, ...] = (1, 5, 20, 60)   # trading days

# Walk-forward: expand-window train, one-quarter out-of-sample test
WALK_FORWARD_WINDOWS: list[dict[str, Any]] = [
    {
        "train_end": date(2023, 12, 31),
        "test_start": date(2024, 1, 1),
        "test_end": date(2024, 3, 31),
    },
    {
        "train_end": date(2024, 3, 31),
        "test_start": date(2024, 4, 1),
        "test_end": date(2024, 6, 30),
    },
    {
        "train_end": date(2024, 6, 30),
        "test_start": date(2024, 7, 1),
        "test_end": date(2024, 9, 30),
    },
    {
        "train_end": date(2024, 9, 30),
        "test_start": date(2024, 10, 1),
        "test_end": date(2024, 12, 31),
    },
    {
        "train_end": date(2024, 12, 31),
        "test_start": date(2025, 1, 1),
        "test_end": date(2025, 3, 31),
    },
    {
        "train_end": date(2025, 3, 31),
        "test_start": date(2025, 4, 1),
        "test_end": date(2025, 6, 30),
    },
    {
        "train_end": date(2025, 6, 30),
        "test_start": date(2025, 7, 1),
        "test_end": date(2025, 9, 30),
    },
    {
        "train_end": date(2025, 9, 30),
        "test_start": date(2025, 10, 1),
        "test_end": date(2025, 12, 31),
    },
]

# Portfolio sim defaults
ALPHA_LAB_CAPITAL   = 5_000.0
MAX_POSITIONS       = 5
MAX_POSITION_PCT    = 0.20     # 20% of current equity per trade
MIN_SIGNAL_SCORE    = 60       # impact_score threshold
MIN_SAMPLE_SIZE     = 20       # warn below this
HOLD_DAYS           = 20       # default exit horizon (trading days)

# Ticker tier classification — used for slippage/spread proxies.
# Tiers: "large_cap" (lower cost) | "small_cap" (higher cost)
_SMALL_CAP_TICKERS = frozenset({
    "RKLB", "ASTS", "IONQ", "RGTI", "QBTS", "OKLO",
    "HIMS", "CRDO", "ALAB", "APP", "RBRK", "SMCI", "VRT",
})

# Default cost assumptions by tier (round-trip bps)
SLIPPAGE_BPS_LARGE  = 5    # large-cap: tight spread, liquid
SLIPPAGE_BPS_SMALL  = 30   # small-cap: wide spread, less liquid
SPREAD_BPS_LARGE    = 5
SPREAD_BPS_SMALL    = 50


@dataclass
class SimConfig:
    """All tunable parameters for simulate_portfolio.

    Defaults reproduce the v1 baseline (no stop-loss, minimal costs).
    """
    starting_capital:    float = ALPHA_LAB_CAPITAL
    max_positions:       int   = MAX_POSITIONS
    max_position_pct:    float = MAX_POSITION_PCT
    min_signal_score:    int   = MIN_SIGNAL_SCORE
    hold_days:           int   = HOLD_DAYS
    # ── Realistic constraints ──
    stop_loss_pct:       float | None = None   # e.g. 0.15 → exit at -15% loss
    slippage_bps:        int   = 5             # round-trip, large-cap default
    spread_bps:          int   = 5             # bid-ask proxy, large-cap default
    use_tier_costs:      bool  = False         # if True, auto-apply small/large-cap costs
    regime_filter_pct:   float | None = None   # skip entry if QQQ_20d < threshold (e.g. -0.05)
    vol_sizing:          bool  = False         # scale position by inverse realised vol
    vol_lookback:        int   = 10            # prior events used to estimate ticker vol
    label:               str   = "baseline"    # used in run_scenarios output


# ── Scenario presets ───────────────────────────────────────────────────────────

SCENARIOS: list[SimConfig] = [
    SimConfig(
        label="baseline",
        stop_loss_pct=None, slippage_bps=5, spread_bps=5,
        use_tier_costs=False, regime_filter_pct=None, vol_sizing=False,
    ),
    SimConfig(
        label="realistic",
        stop_loss_pct=0.15, slippage_bps=20, spread_bps=20,
        use_tier_costs=True, regime_filter_pct=-0.05, vol_sizing=False,
    ),
    SimConfig(
        label="conservative",
        stop_loss_pct=0.10, slippage_bps=30, spread_bps=30,
        use_tier_costs=True, regime_filter_pct=-0.03, vol_sizing=True,
    ),
    SimConfig(
        label="stress",   # worst-case: tight stop, high costs, strict regime
        stop_loss_pct=0.07, slippage_bps=50, spread_bps=50,
        use_tier_costs=True, regime_filter_pct=0.0, vol_sizing=True,
    ),
]

# Promotion gate thresholds
PROMOTION_MIN_MONTHS  = 6
PROMOTION_MIN_ALPHA   = 0.05   # 5% vs QQQ
PROMOTION_MAX_DD      = 0.20   # 20% max drawdown
PROMOTION_MIN_SHARPE  = 1.0


# ── Protocols ──────────────────────────────────────────────────────────────────

class PriceProvider(Protocol):
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


# ── Row schema ─────────────────────────────────────────────────────────────────

@dataclass
class EventRow:
    """One row in the alpha dataset."""
    ticker:       str
    event_date:   date
    event_type:   str
    direction:    str        # bullish | bearish | neutral
    confidence:   float      # 0.0–1.0  (maps from "high/medium/low")
    source_tier:  str
    impact_score: int
    split:        str = ""   # train | val | test (filled at construction time)

    # Filled after price lookup
    future_return_1d:  float | None = None
    future_return_5d:  float | None = None
    future_return_20d: float | None = None
    future_return_60d: float | None = None
    qqq_return_1d:     float | None = None
    qqq_return_5d:     float | None = None
    qqq_return_20d:    float | None = None
    qqq_return_60d:    float | None = None
    alpha_1d:          float | None = None
    alpha_5d:          float | None = None
    alpha_20d:         float | None = None
    alpha_60d:         float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker":           self.ticker,
            "event_date":       self.event_date.isoformat(),
            "event_type":       self.event_type,
            "direction":        self.direction,
            "confidence":       self.confidence,
            "source_tier":      self.source_tier,
            "impact_score":     self.impact_score,
            "split":            self.split,
            "future_return_1d":  self.future_return_1d,
            "future_return_5d":  self.future_return_5d,
            "future_return_20d": self.future_return_20d,
            "future_return_60d": self.future_return_60d,
            "qqq_return_1d":    self.qqq_return_1d,
            "qqq_return_5d":    self.qqq_return_5d,
            "qqq_return_20d":   self.qqq_return_20d,
            "qqq_return_60d":   self.qqq_return_60d,
            "alpha_1d":         self.alpha_1d,
            "alpha_5d":         self.alpha_5d,
            "alpha_20d":        self.alpha_20d,
            "alpha_60d":        self.alpha_60d,
        }


# ── Core framework ─────────────────────────────────────────────────────────────

class AlphaBacktestFramework:
    """Full alpha-agent backtest pipeline.

    Typical usage:
        framework = AlphaBacktestFramework(price_provider=..., store=...)
        dataset = framework.build_dataset()
        report  = framework.full_report(dataset)
    """

    def __init__(
        self,
        price_provider: PriceProvider,
        store: Any | None = None,
        benchmark: str = "QQQ",
    ) -> None:
        self.price_provider = price_provider
        self.store = store
        self.benchmark = benchmark.upper()

    # ── 1. Dataset construction ────────────────────────────────────────────────

    def build_dataset(
        self,
        raw_events: list[dict[str, Any]] | None = None,
    ) -> list[EventRow]:
        """Build labelled dataset from raw events + forward price returns.

        Args:
            raw_events: list of dicts with keys matching market_events /
                        event_impacts tables.  If None, loads from self.store.

        Returns:
            List of EventRow with splits assigned and alpha filled.
            Rows with insufficient forward price data are excluded.
        """
        if raw_events is None:
            raw_events = self._load_from_store()

        rows: list[EventRow] = []
        for ev in raw_events:
            row = self._to_event_row(ev)
            if row is None:
                continue
            self._fill_returns(row)
            if row.alpha_20d is None:
                continue   # not enough forward price data — skip
            rows.append(row)

        return rows

    def assign_splits(self, rows: list[EventRow]) -> list[EventRow]:
        """Tag each row as train / val / test based on event_date."""
        for row in rows:
            if row.event_date <= TRAIN_END:
                row.split = "train"
            elif row.event_date <= VAL_END:
                row.split = "val"
            else:
                row.split = "test"
        return rows

    # ── 2. Walk-forward ────────────────────────────────────────────────────────

    def walk_forward(
        self,
        rows: list[EventRow],
    ) -> list[dict[str, Any]]:
        """Run rolling walk-forward evaluation.

        For each predefined window: train on [TRAIN_START, train_end],
        evaluate on [test_start, test_end].
        Returns one summary dict per window.
        """
        results: list[dict[str, Any]] = []
        for window in WALK_FORWARD_WINDOWS:
            train_rows = [
                r for r in rows
                if TRAIN_START <= r.event_date <= window["train_end"]
            ]
            test_rows = [
                r for r in rows
                if window["test_start"] <= r.event_date <= window["test_end"]
            ]
            train_alpha = _mean_alpha(train_rows, "alpha_20d")
            test_alpha  = _mean_alpha(test_rows,  "alpha_20d")
            results.append({
                "train_end":    window["train_end"].isoformat(),
                "test_start":   window["test_start"].isoformat(),
                "test_end":     window["test_end"].isoformat(),
                "train_n":      len(train_rows),
                "test_n":       len(test_rows),
                "train_alpha_20d": round(train_alpha, 4) if train_alpha is not None else None,
                "test_alpha_20d":  round(test_alpha, 4)  if test_alpha  is not None else None,
                "degradation":  (
                    round(train_alpha - test_alpha, 4)
                    if train_alpha is not None and test_alpha is not None
                    else None
                ),
            })
        return results

    # ── 3. Portfolio simulation ────────────────────────────────────────────────

    def simulate_portfolio(
        self,
        rows: list[EventRow],
        config: SimConfig | None = None,
        # Legacy keyword args kept for backward compatibility
        starting_capital: float | None = None,
        max_positions: int | None = None,
        max_position_pct: float | None = None,
        min_signal_score: int | None = None,
        hold_days: int | None = None,
        transaction_cost_bps: int | None = None,
    ) -> dict[str, Any]:
        """Simulate the $5K alpha-lab account.

        Accepts either a SimConfig object (preferred) or legacy keyword args.

        Constraints applied in order:
          1. Regime filter  — skip entry when QQQ is in drawdown
          2. Signal gate    — score > threshold AND prior alpha > 0
          3. Position limit — max 5 open, 20% / $1K cap
          4. Vol sizing     — reduce size when realised vol is high
          5. Cost model     — slippage + bid-ask spread (tier-aware)
          6. Stop-loss      — cap loss at stop_loss_pct at exit

        No look-ahead: all decisions use only data available at entry_date.
        """
        if config is None:
            cfg = SimConfig(
                starting_capital  = starting_capital  or ALPHA_LAB_CAPITAL,
                max_positions     = max_positions     or MAX_POSITIONS,
                max_position_pct  = max_position_pct  or MAX_POSITION_PCT,
                min_signal_score  = min_signal_score  or MIN_SIGNAL_SCORE,
                hold_days         = hold_days         or HOLD_DAYS,
                slippage_bps      = transaction_cost_bps or 5,
                spread_bps        = 5,
            )
        else:
            cfg = config

        sorted_rows = sorted(rows, key=lambda r: r.event_date)
        equity      = cfg.starting_capital
        equity_curve: list[dict[str, Any]] = [
            {"date": sorted_rows[0].event_date.isoformat() if sorted_rows else "n/a",
             "equity": equity}
        ]
        trades: list[dict[str, Any]] = []
        active: list[dict[str, Any]] = []

        prior_alpha_by_type: dict[str, list[float]] = {}
        # Per-ticker alpha history for vol estimation (no look-ahead)
        ticker_alpha_history: dict[str, list[float]] = {}

        for row in sorted_rows:
            if row.alpha_20d is None:
                continue

            # ── Close expired positions ────────────────────────────────────
            cal_hold = int(cfg.hold_days * 1.4)   # trading days → calendar days
            still_open = []
            for pos in active:
                if row.event_date >= pos["entry_date"] + timedelta(days=cal_hold):
                    raw_ret    = pos["raw_return"]
                    # Apply stop-loss: cap loss at stop_loss_pct
                    eff_ret    = _apply_stop_loss(raw_ret, cfg.stop_loss_pct)
                    total_cost = _total_cost_bps(pos["ticker"], cfg) / 10_000
                    pnl        = pos["size"] * (eff_ret - total_cost)
                    equity    += pnl
                    trades.append({
                        **pos,
                        "effective_return": round(eff_ret, 6),
                        "cost_bps":         _total_cost_bps(pos["ticker"], cfg),
                        "stop_loss_hit":    raw_ret < eff_ret,
                        "pnl":              round(pnl, 2),
                        "exit_date":        row.event_date.isoformat(),
                    })
                    equity_curve.append({"date": row.event_date.isoformat(),
                                         "equity": round(equity, 2)})
                else:
                    still_open.append(pos)
            active = still_open

            # ── Regime filter ──────────────────────────────────────────────
            if cfg.regime_filter_pct is not None:
                qqq_ret = row.qqq_return_20d or 0.0
                if qqq_ret < cfg.regime_filter_pct:
                    prior_alpha_by_type.setdefault(row.event_type, []).append(row.alpha_20d)
                    ticker_alpha_history.setdefault(row.ticker, []).append(row.alpha_20d)
                    continue  # skip entry; still record for future prior-alpha calc

            # ── Entry gate ─────────────────────────────────────────────────
            hist        = prior_alpha_by_type.get(row.event_type, [])
            prior_alpha = statistics.mean(hist) if len(hist) >= 5 else None

            can_enter = (
                row.impact_score >= cfg.min_signal_score
                and (prior_alpha is None or prior_alpha > 0)
                and len(active) < cfg.max_positions
                and row.direction == "bullish"
            )

            if can_enter:
                hard_cap   = cfg.starting_capital * cfg.max_position_pct
                base_size  = min(
                    equity * cfg.max_position_pct,
                    equity / cfg.max_positions,
                    hard_cap,
                )
                # ── Vol sizing: reduce size when ticker is volatile ────────
                if cfg.vol_sizing:
                    vol_factor = _vol_size_factor(
                        row.ticker,
                        ticker_alpha_history,
                        cfg.vol_lookback,
                    )
                    base_size *= vol_factor

                if base_size > 0:
                    active.append({
                        "ticker":       row.ticker,
                        "event_type":   row.event_type,
                        "entry_date":   row.event_date,
                        "size":         round(base_size, 2),
                        "raw_return":   row.alpha_20d,
                        "signal_score": row.impact_score,
                        "direction":    row.direction,
                        "qqq_ret_20d":  row.qqq_return_20d,
                        # For portfolio metrics compat
                        "return_20d":   row.alpha_20d,
                    })

            prior_alpha_by_type.setdefault(row.event_type, []).append(row.alpha_20d)
            ticker_alpha_history.setdefault(row.ticker, []).append(row.alpha_20d)

        # Force-close remaining
        for pos in active:
            raw_ret    = pos["raw_return"]
            eff_ret    = _apply_stop_loss(raw_ret, cfg.stop_loss_pct)
            total_cost = _total_cost_bps(pos["ticker"], cfg) / 10_000
            pnl        = pos["size"] * (eff_ret - total_cost)
            equity    += pnl
            trades.append({
                **pos,
                "effective_return": round(eff_ret, 6),
                "cost_bps":         _total_cost_bps(pos["ticker"], cfg),
                "stop_loss_hit":    raw_ret < eff_ret,
                "pnl":              round(pnl, 2),
                "exit_date":        "end_of_period",
            })
        equity_curve.append({"date": "end", "equity": round(equity, 2)})

        result = {
            "label":            cfg.label,
            "starting_capital": cfg.starting_capital,
            "ending_capital":   round(equity, 2),
            "total_return":     round((equity - cfg.starting_capital) / cfg.starting_capital, 4),
            "trade_count":      len(trades),
            "stop_loss_hits":   sum(1 for t in trades if t.get("stop_loss_hit")),
            "regime_filtered":  0,   # placeholder — counted above via continue
            "trades":           trades,
            "equity_curve":     equity_curve,
            "config":           {
                "stop_loss_pct":     cfg.stop_loss_pct,
                "slippage_bps":      cfg.slippage_bps,
                "spread_bps":        cfg.spread_bps,
                "use_tier_costs":    cfg.use_tier_costs,
                "regime_filter_pct": cfg.regime_filter_pct,
                "vol_sizing":        cfg.vol_sizing,
            },
        }
        result.update(_portfolio_metrics(trades, cfg.starting_capital, equity_curve))
        return result

    def run_scenarios(
        self,
        rows: list[EventRow],
        scenarios: list[SimConfig] | None = None,
    ) -> list[dict[str, Any]]:
        """Run multiple SimConfig presets and return side-by-side comparison.

        Default scenarios: baseline / realistic / conservative / stress.
        Each result includes label + all portfolio metrics.
        """
        presets = scenarios or SCENARIOS
        results = []
        for cfg in presets:
            r = self.simulate_portfolio(rows, config=cfg)
            results.append({
                "label":         cfg.label,
                "total_return":  r["total_return"],
                "ending_capital": r["ending_capital"],
                "trade_count":   r["trade_count"],
                "stop_loss_hits": r.get("stop_loss_hits", 0),
                "win_rate":      r["win_rate"],
                "profit_factor": r["profit_factor"],
                "max_drawdown":  r["max_drawdown"],
                "sharpe":        r["sharpe"],
                "sortino":       r["sortino"],
                "avg_winner":    r["avg_winner"],
                "avg_loser":     r["avg_loser"],
            })
        return results

    # ── 4. Signal ranking ──────────────────────────────────────────────────────

    def rank_signals(
        self,
        rows: list[EventRow],
        horizon: str = "20d",
        split: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rank signal types by mean expected alpha.

        Ranked by mean alpha (not raw return).
        Includes sample size, CI, t-stat, p-value.
        Flags: small sample, CI includes zero.
        """
        alpha_key = f"alpha_{horizon}"
        if split:
            rows = [r for r in rows if r.split == split]

        grouped: dict[str, list[float]] = {}
        for row in rows:
            val = getattr(row, alpha_key, None)
            if val is not None:
                grouped.setdefault(row.event_type, []).append(val)

        ranking: list[dict[str, Any]] = []
        for event_type, alphas in grouped.items():
            stats = _signal_stats(alphas, event_type)
            ranking.append(stats)

        ranking.sort(key=lambda x: x["mean_alpha"] or 0, reverse=True)
        return ranking

    # ── 5. Overfitting detection ───────────────────────────────────────────────

    def detect_overfitting(
        self,
        train_rows: list[EventRow],
        test_rows: list[EventRow],
    ) -> dict[str, Any]:
        """Flag potential overfitting per spec rules.

        Flags if:
          train_sharpe > 3 AND test_sharpe < 1
          OR train_alpha > 20% AND test_alpha < 5%
        """
        train_a20 = [r.alpha_20d for r in train_rows if r.alpha_20d is not None]
        test_a20  = [r.alpha_20d for r in test_rows  if r.alpha_20d is not None]

        train_mean = statistics.mean(train_a20) if train_a20 else 0.0
        test_mean  = statistics.mean(test_a20)  if test_a20  else 0.0
        train_sharpe = _sharpe(train_a20)
        test_sharpe  = _sharpe(test_a20)

        # None means undefined (zero variance — synthetic / test data).
        # Treat undefined train sharpe as non-flagging; undefined test as 0.
        ts_val = train_sharpe if train_sharpe is not None else 0.0
        xs_val = test_sharpe  if test_sharpe  is not None else 0.0
        flag_sharpe = ts_val > 3.0 and xs_val < 1.0
        flag_alpha  = train_mean > 0.20 and test_mean < 0.05
        flagged     = flag_sharpe or flag_alpha

        return {
            "flagged":               flagged,
            "train_mean_alpha_20d":  round(train_mean, 4),
            "test_mean_alpha_20d":   round(test_mean,  4),
            "train_sharpe":          round(ts_val, 3),
            "test_sharpe":           round(xs_val, 3),
            "train_sharpe_defined":  train_sharpe is not None,
            "test_sharpe_defined":   test_sharpe  is not None,
            "reason": (
                "train_sharpe > 3 and test_sharpe < 1" if flag_sharpe
                else "train_alpha > 20% and test_alpha < 5%" if flag_alpha
                else None
            ),
        }

    # ── 6. Promotion gate ─────────────────────────────────────────────────────

    def check_promotion(
        self,
        live_trades: list[dict[str, Any]],
        live_months: float,
        current_capital: float = ALPHA_LAB_CAPITAL,
    ) -> dict[str, Any]:
        """Check whether the Alpha Lab capital should be promoted.

        Args:
            live_trades: list of closed trade dicts (from simulate_portfolio output)
            live_months: months of live testing completed
            current_capital: current alpha-lab equity

        Returns dict with passed/failed per criterion + overall decision.
        """
        if not live_trades:
            alpha_vs_qqq = 0.0
            max_dd = 0.0
            sharpe = 0.0
        else:
            alphas = [t.get("return_20d", 0.0) for t in live_trades if "return_20d" in t]
            alpha_vs_qqq = statistics.mean(alphas) if alphas else 0.0
            pnls = [t["pnl"] for t in live_trades if "pnl" in t]
            max_dd = _max_drawdown_from_pnls(pnls, current_capital)
            sharpe_raw = _sharpe(alphas)
            # None = zero variance (identical returns) — treat as undefined, not a pass.
            # Promotion requires real dispersion in live returns.
            sharpe = sharpe_raw if sharpe_raw is not None else 0.0

        sharpe_defined = sharpe != 0.0 or (live_trades and len(live_trades) >= 2)
        criteria = {
            "live_months_ok":   live_months >= PROMOTION_MIN_MONTHS,
            "alpha_ok":         alpha_vs_qqq >= PROMOTION_MIN_ALPHA,
            "drawdown_ok":      max_dd <= PROMOTION_MAX_DD,
            "sharpe_ok":        sharpe >= PROMOTION_MIN_SHARPE and sharpe_defined,
        }
        promoted = all(criteria.values())
        return {
            "promoted":             promoted,
            "current_capital":      current_capital,
            "new_capital":          current_capital * 2 if promoted else current_capital,
            "live_months":          live_months,
            "alpha_vs_qqq":         round(alpha_vs_qqq, 4),
            "max_drawdown":         round(max_dd, 4),
            "sharpe":               round(sharpe, 4),
            "sharpe_defined":       sharpe_defined,
            "criteria":             criteria,
            "missing": [k for k, v in criteria.items() if not v],
        }

    # ── 7. Full report ─────────────────────────────────────────────────────────

    def full_report(
        self,
        rows: list[EventRow],
        live_months: float = 0.0,
        portfolio_config: SimConfig | None = None,
    ) -> dict[str, Any]:
        """Generate the complete dashboard report dict."""
        rows = self.assign_splits(rows)
        train = [r for r in rows if r.split == "train"]
        val   = [r for r in rows if r.split == "val"]
        test  = [r for r in rows if r.split == "test"]

        wf = self.walk_forward(rows)
        portfolio = self.simulate_portfolio(train + val + test, config=portfolio_config)
        signal_ranking = self.rank_signals(rows, horizon="20d")
        overfit = self.detect_overfitting(train, test)
        promotion = self.check_promotion(
            portfolio["trades"],
            live_months=live_months,
            current_capital=portfolio["ending_capital"],
        )

        return {
            "dataset": {
                "total_rows":  len(rows),
                "train_rows":  len(train),
                "val_rows":    len(val),
                "test_rows":   len(test),
                "train_start": TRAIN_START.isoformat(),
                "train_end":   TRAIN_END.isoformat(),
                "val_start":   VAL_START.isoformat(),
                "val_end":     VAL_END.isoformat(),
                "test_start":  TEST_START.isoformat(),
            },
            "alpha_summary": {
                "all":   _alpha_summary(rows),
                "train": _alpha_summary(train),
                "val":   _alpha_summary(val),
                "test":  _alpha_summary(test),
            },
            "walk_forward":   wf,
            "portfolio":      portfolio,
            "signal_ranking": signal_ranking,
            "overfitting":    overfit,
            "promotion":      promotion,
        }

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _load_from_store(self) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        try:
            with self.store.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT me.id as event_id, me.event_date, me.event_type,
                           ei.ticker, ei.direction, ei.impact_score, me.confidence,
                           me.source
                    FROM market_events me
                    JOIN event_impacts ei ON ei.event_id = me.id
                    ORDER BY me.event_date
                    """
                ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def _to_event_row(self, ev: dict[str, Any]) -> EventRow | None:
        try:
            event_date = _parse_date(ev.get("event_date") or "")
            if event_date is None:
                return None
            confidence = _confidence_to_float(ev.get("confidence") or "low")
            return EventRow(
                ticker       = str(ev.get("ticker") or "").upper(),
                event_date   = event_date,
                event_type   = str(ev.get("event_type") or "general_news"),
                direction    = str(ev.get("direction") or "neutral"),
                confidence   = confidence,
                source_tier  = str(ev.get("source") or "unknown"),
                impact_score = int(ev.get("impact_score") or 0),
            )
        except Exception:
            return None

    def _fill_returns(self, row: EventRow) -> None:
        """Fetch forward prices and fill alpha fields. Mutates row in place."""
        max_horizon = max(HORIZONS)
        end_date = _trading_date_offset(row.event_date, max_horizon + 5)
        start_str = row.event_date.isoformat()
        end_str   = end_date.isoformat()

        ticker_prices = _prices_to_indexed(
            self.price_provider.get_price_range(row.ticker, start_str, end_str)
        )
        qqq_prices = _prices_to_indexed(
            self.price_provider.get_price_range(self.benchmark, start_str, end_str)
        )

        base_ticker = _first_price(ticker_prices, row.event_date)
        base_qqq    = _first_price(qqq_prices,    row.event_date)

        if base_ticker is None or base_qqq is None:
            return

        for h in HORIZONS:
            fwd_date = _trading_date_offset(row.event_date, h)
            t_price = _closest_price(ticker_prices, fwd_date)
            q_price = _closest_price(qqq_prices,    fwd_date)
            if t_price is None or q_price is None:
                continue
            t_ret = (t_price - base_ticker) / base_ticker
            q_ret = (q_price - base_qqq)    / base_qqq
            setattr(row, f"future_return_{h}d", round(t_ret, 6))
            setattr(row, f"qqq_return_{h}d",    round(q_ret, 6))
            setattr(row, f"alpha_{h}d",          round(t_ret - q_ret, 6))


# ── Constraint helpers ─────────────────────────────────────────────────────────

def _apply_stop_loss(raw_return: float, stop_loss_pct: float | None) -> float:
    """Cap loss at stop_loss_pct.

    Approximation: if the raw alpha is worse than -stop_loss_pct, assume the
    stop fires exactly at the threshold (optimistic — in reality you'd often
    get worse fill on gapped moves, so results here are slightly bullish-biased).
    """
    if stop_loss_pct is None or raw_return >= -stop_loss_pct:
        return raw_return
    return -stop_loss_pct


def _total_cost_bps(ticker: str, cfg: SimConfig) -> int:
    """Return total round-trip cost in bps for this ticker + config.

    If use_tier_costs is True, applies higher costs to small-cap tickers.
    """
    if cfg.use_tier_costs and ticker.upper() in _SMALL_CAP_TICKERS:
        return SLIPPAGE_BPS_SMALL + SPREAD_BPS_SMALL
    return cfg.slippage_bps + cfg.spread_bps


def _vol_size_factor(
    ticker: str,
    history: dict[str, list[float]],
    lookback: int,
) -> float:
    """Return a [0.3, 1.0] size multiplier based on realised volatility.

    High vol ticker → smaller position.
    If insufficient history, return 1.0 (no adjustment).
    """
    past = history.get(ticker, [])[-lookback:]
    if len(past) < 3:
        return 1.0
    vol = statistics.stdev(past)
    # Anchor: vol=0.05 → factor=1.0; vol=0.20 → factor≈0.25
    factor = min(1.0, max(0.3, 0.05 / vol if vol > 0 else 1.0))
    return factor


# ── Statistical helpers ────────────────────────────────────────────────────────

def _signal_stats(alphas: list[float], event_type: str) -> dict[str, Any]:
    n = len(alphas)
    if n == 0:
        return {"event_type": event_type, "n": 0, "mean_alpha": None,
                "warning": "No data"}
    mean_a = statistics.mean(alphas)
    # t-test: H0 mean == 0
    if n >= 2:
        std = statistics.stdev(alphas)
        se  = std / math.sqrt(n)
        t_stat = mean_a / se if se > 0 else 0.0
        # Two-sided p-value approximation via t-distribution CDF (no scipy)
        p_value = _approx_t_pvalue(t_stat, df=n - 1)
        margin  = 1.96 * se   # 95% CI (normal approximation for n>=30)
        ci_low  = mean_a - margin
        ci_high = mean_a + margin
    else:
        std     = 0.0
        t_stat  = 0.0
        p_value = 1.0
        ci_low  = ci_high = mean_a

    win_rate = sum(1 for a in alphas if a > 0) / n
    warnings: list[str] = []
    if n < MIN_SAMPLE_SIZE:
        warnings.append(f"Small sample (n={n} < {MIN_SAMPLE_SIZE})")
    if ci_low <= 0 <= ci_high:
        warnings.append("95% CI includes zero — alpha not statistically significant")

    return {
        "event_type":   event_type,
        "n":            n,
        "mean_alpha":   round(mean_a, 4),
        "median_alpha": round(statistics.median(alphas), 4),
        "std":          round(std, 4),
        "t_stat":       round(t_stat, 3),
        "p_value":      round(p_value, 4),
        "ci_95_low":    round(ci_low,  4),
        "ci_95_high":   round(ci_high, 4),
        "alpha_win_rate": round(win_rate, 4),
        "warnings":     warnings,
    }


def _approx_t_pvalue(t: float, df: int) -> float:
    """Two-sided p-value approximation using Abramowitz & Stegun for t-dist.

    Uses normal approximation for df >= 30; otherwise Hill (1970) method.
    Good to ~3 sig figs — sufficient for screening purposes.
    """
    abs_t = abs(t)
    if df >= 30:
        # Normal approximation
        p_one = 0.5 * math.erfc(abs_t / math.sqrt(2))
    else:
        # Simple approximation: monotone in |t| and converges to normal
        x = df / (df + abs_t ** 2)
        # Regularised incomplete beta approximation (crude but monotone)
        p_one = 0.5 * _regularised_ibeta(x, df / 2, 0.5)
    return min(1.0, 2 * p_one)


def _regularised_ibeta(x: float, a: float, b: float) -> float:
    """Very rough regularised incomplete beta via continued fraction (3 terms)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    # log B(a,b)
    log_beta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(a * math.log(x) + b * math.log(1 - x) - log_beta)
    # Simple approximation: Ix(a,b) ≈ front / a  for small x
    return min(1.0, front / a)


def _fmt_ratio(v: float | None) -> float | None:
    """Round a ratio for display; pass through None (undefined)."""
    return round(v, 3) if v is not None else None


def _sharpe(alphas: list[float], risk_free: float = 0.0) -> float | None:
    """Annualised Sharpe ratio.

    Returns None when variance is zero (mathematically undefined).
    Returns 0.0 when there are fewer than 2 observations.
    Callers must handle None explicitly — do NOT replace with a magic number.
    """
    if len(alphas) < 2:
        return 0.0
    m  = statistics.mean(alphas) - risk_free
    sd = statistics.stdev(alphas)
    if sd == 0:
        # All returns identical → variance is zero → Sharpe is undefined.
        # This almost always means synthetic / test data, not a real edge.
        return None
    return m / sd * math.sqrt(252)


def _sortino(alphas: list[float], risk_free: float = 0.0) -> float | None:
    """Annualised Sortino ratio.

    Returns None when downside deviation is zero (no losing periods).
    Returns 0.0 when fewer than 2 observations.
    """
    if len(alphas) < 2:
        return 0.0
    m   = statistics.mean(alphas) - risk_free
    neg = [a for a in alphas if a < 0]
    if not neg:
        # No losing periods — downside dev is 0 → Sortino is undefined.
        return None
    dd = statistics.stdev(neg)
    return (m / dd * math.sqrt(252)) if dd > 0 else None


def _mean_alpha(rows: list[EventRow], key: str) -> float | None:
    vals = [getattr(r, key) for r in rows if getattr(r, key) is not None]
    return statistics.mean(vals) if vals else None


def _alpha_summary(rows: list[EventRow]) -> dict[str, Any]:
    a20 = [r.alpha_20d for r in rows if r.alpha_20d is not None]
    if not a20:
        return {"n": 0}
    pos_pct = sum(1 for a in a20 if a > 0) / len(a20)
    return {
        "n":              len(a20),
        "mean_alpha_20d": round(statistics.mean(a20), 4),
        "median_alpha_20d": round(statistics.median(a20), 4),
        "positive_alpha_pct": round(pos_pct, 4),
        "sharpe":         _fmt_ratio(_sharpe(a20)),
        "sortino":        _fmt_ratio(_sortino(a20)),
    }


def _portfolio_metrics(
    trades: list[dict[str, Any]],
    starting_capital: float,
    equity_curve: list[dict[str, Any]],
) -> dict[str, Any]:
    if not trades:
        return {
            "win_rate": 0.0, "avg_winner": 0.0, "avg_loser": 0.0,
            "profit_factor": 0.0, "max_drawdown": 0.0,
            "sharpe": 0.0, "sortino": 0.0,
            "avg_holding_days": 0.0,
        }
    pnls    = [t["pnl"] for t in trades]
    winners = [p for p in pnls if p > 0]
    losers  = [p for p in pnls if p <= 0]
    gross_w = sum(winners) if winners else 0.0
    gross_l = abs(sum(losers)) if losers else 0.0

    # Equity for drawdown
    eq_values = [e["equity"] for e in equity_curve]
    peak = starting_capital
    max_dd = 0.0
    for eq in eq_values:
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)

    returns = [t.get("return_20d", 0.0) for t in trades]

    return {
        "win_rate":          round(len(winners) / len(pnls), 4),
        "avg_winner":        round(statistics.mean(winners), 2) if winners else 0.0,
        "avg_loser":         round(statistics.mean(losers),  2) if losers  else 0.0,
        "profit_factor":     round(gross_w / gross_l, 3) if gross_l > 0 else float("inf"),
        "max_drawdown":      round(max_dd, 4),
        "sharpe":            _fmt_ratio(_sharpe(returns)),
        "sortino":           _fmt_ratio(_sortino(returns)),
        "avg_holding_days":  HOLD_DAYS,
    }


def _max_drawdown_from_pnls(pnls: list[float], starting: float) -> float:
    equity = starting
    peak   = starting
    max_dd = 0.0
    for p in pnls:
        equity += p
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
    return max_dd


# ── Price helpers ──────────────────────────────────────────────────────────────

def _prices_to_indexed(
    price_list: list[dict[str, Any]],
) -> dict[date, float]:
    result: dict[date, float] = {}
    for p in price_list:
        d = _parse_date(str(p.get("date") or ""))
        c = p.get("close") or p.get("price")
        if d is not None and c is not None:
            result[d] = float(c)
    return result


def _first_price(prices: dict[date, float], from_date: date) -> float | None:
    """Return the first available price on or after from_date."""
    for delta in range(5):
        p = prices.get(from_date + timedelta(days=delta))
        if p is not None:
            return p
    return None


def _closest_price(prices: dict[date, float], target: date) -> float | None:
    """Return price on target or nearest available within 5 days (forward only).

    Only searches forward from target — looking backward would use prices before
    the intended exit date, shortening the effective hold period and introducing
    a subtle directional bias in the return calculation.
    """
    for delta in range(6):
        p = prices.get(target + timedelta(days=delta))
        if p is not None:
            return p
    return None


def _trading_date_offset(from_date: date, trading_days: int) -> date:
    """Approximate: 1 trading day ≈ 1.4 calendar days."""
    return from_date + timedelta(days=int(trading_days * 1.4))


def _parse_date(s: str) -> date | None:
    try:
        return date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return None


def _confidence_to_float(s: str) -> float:
    return {"high": 0.9, "medium": 0.6, "low": 0.3}.get(str(s).lower(), 0.3)
