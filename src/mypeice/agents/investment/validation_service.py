"""Validation service: measures whether the system has real predictive value."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from .storage import InvestmentStore

_DDL = """
CREATE TABLE IF NOT EXISTS validation_snapshots (
    id TEXT PRIMARY KEY,
    generated_at TEXT NOT NULL,
    lookback_days INTEGER NOT NULL DEFAULT 60,
    recommendation_count INTEGER,
    score_ic REAL,
    llm_lift_30d REAL,
    llm_lift_60d REAL,
    win_rate REAL,
    avg_return REAL,
    avg_r_multiple REAL,
    expectancy_r REAL,
    profit_factor REAL,
    alpha_vs_qqq_30d REAL,
    alpha_vs_qqq_60d REAL,
    alpha_vs_qqq_180d REAL,
    status TEXT NOT NULL DEFAULT 'red'
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


class ValidationService:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            for stmt in _DDL.strip().split(";"):
                stmt = stmt.strip()
                if stmt:
                    conn.execute(stmt)
        try:
            with self.store.connect() as conn:
                conn.execute("ALTER TABLE trade_recommendations ADD COLUMN llm_verdict TEXT")
        except Exception:
            pass

    def get_latest(self) -> dict[str, Any] | None:
        """Return the most recent validation snapshot, or None."""
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM validation_snapshots ORDER BY generated_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return self.store.row_to_dict(row)

    def _compute_score_ic(self, lookback_days: int = 60) -> tuple[float | None, float | None]:
        """Spearman correlation between score and ret_30d. Returns (ic, p_value)."""
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT tr.score, ra.ret_30d
                FROM trade_recommendations tr
                JOIN recommendation_audit ra ON ra.recommendation_id = tr.id
                WHERE tr.score IS NOT NULL
                  AND ra.ret_30d IS NOT NULL
                  AND ra.audited_at >= datetime('now', ? || ' days')
                """,
                (f"-{lookback_days}",),
            ).fetchall()
        if len(rows) < 4:
            return None, None
        scores = [r["score"] for r in rows]
        returns = [r["ret_30d"] for r in rows]
        if len(set(scores)) <= 1 or len(set(returns)) <= 1:
            return None, None
        try:
            from scipy.stats import spearmanr
            result = spearmanr(scores, returns)
            return float(result.statistic), float(result.pvalue)
        except Exception:
            return None, None

    def _compute_llm_lift(self, lookback_days: int = 60) -> tuple[float | None, float | None]:
        """
        Returns (lift_30d, lift_60d).
        lift = avg_return(score>=0.60 AND llm_verdict='buy') - avg_return(score>=0.60).
        """
        def _avg_ret(rows: list) -> float | None:
            vals = [r["ret_30d"] for r in rows if r["ret_30d"] is not None]
            return sum(vals) / len(vals) if vals else None

        with self.store.connect() as conn:
            group_a = conn.execute(
                """
                SELECT ra.ret_30d
                FROM trade_recommendations tr
                JOIN recommendation_audit ra ON ra.recommendation_id = tr.id
                WHERE tr.score >= 0.60
                  AND ra.audited_at >= datetime('now', ? || ' days')
                """,
                (f"-{lookback_days}",),
            ).fetchall()

            group_b = conn.execute(
                """
                SELECT ra.ret_30d
                FROM trade_recommendations tr
                JOIN recommendation_audit ra ON ra.recommendation_id = tr.id
                WHERE tr.score >= 0.60
                  AND tr.llm_verdict = 'buy'
                  AND ra.audited_at >= datetime('now', ? || ' days')
                """,
                (f"-{lookback_days}",),
            ).fetchall()

        avg_a = _avg_ret(group_a)
        avg_b = _avg_ret(group_b)
        if avg_a is None or avg_b is None:
            return None, None
        lift = avg_b - avg_a
        return lift, lift

    def _compute_trade_metrics(self, lookback_days: int = 60) -> dict[str, Any]:
        """Compute win_rate, avg_r_multiple, expectancy_r, profit_factor from closed recs."""
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT ra.outcome, ra.r_multiple_final, ra.ret_30d
                FROM recommendation_audit ra
                JOIN trade_recommendations tr ON ra.recommendation_id = tr.id
                WHERE ra.outcome != 'open'
                  AND ra.r_multiple_final IS NOT NULL
                  AND ra.audited_at >= datetime('now', ? || ' days')
                """,
                (f"-{lookback_days}",),
            ).fetchall()

        if not rows:
            return {
                "recommendation_count": 0,
                "win_rate": None,
                "avg_return": None,
                "avg_r_multiple": None,
                "expectancy_r": None,
                "profit_factor": None,
            }

        wins = [r for r in rows if r["outcome"] in ("tp1_hit", "tp2_hit")]
        losses = [r for r in rows if r["outcome"] == "stop_hit"]
        n = len(rows)
        win_rate = len(wins) / n

        r_vals = [r["r_multiple_final"] for r in rows]
        avg_r = sum(r_vals) / len(r_vals)

        ret_vals = [r["ret_30d"] for r in rows if r["ret_30d"] is not None]
        avg_ret = sum(ret_vals) / len(ret_vals) if ret_vals else None

        win_r = [r["r_multiple_final"] for r in wins]
        loss_r = [abs(r["r_multiple_final"]) for r in losses]

        avg_win_r = sum(win_r) / len(win_r) if win_r else 0.0
        avg_loss_r = sum(loss_r) / len(loss_r) if loss_r else 0.0
        loss_rate = 1.0 - win_rate

        expectancy_r = (win_rate * avg_win_r) - (loss_rate * avg_loss_r)

        gross_profit = sum(win_r)
        gross_loss = sum(loss_r)
        profit_factor = gross_profit / gross_loss if gross_loss else None

        return {
            "recommendation_count": n,
            "win_rate": win_rate,
            "avg_return": avg_ret,
            "avg_r_multiple": avg_r,
            "expectancy_r": expectancy_r,
            "profit_factor": profit_factor,
        }

    def _get_qqq_return(self, days: int) -> float | None:
        """Fetch QQQ historical return over specified days. Returns None on failure."""
        try:
            import yfinance as yf  # type: ignore
            hist = yf.Ticker("QQQ").history(period=f"{days}d")
            if len(hist) < 2:
                return None
            start_price = hist["Close"].iloc[0]
            end_price = hist["Close"].iloc[-1]
            return float((end_price - start_price) / start_price)
        except Exception:
            return None

    def _compute_alpha_vs_qqq(
        self,
        lookback_days: int = 60,
        _qqq_return_override: float | None = None,
    ) -> tuple[float | None, float | None, float | None]:
        """Returns (alpha_30d, alpha_60d, alpha_180d)."""
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT ra.ret_30d
                FROM recommendation_audit ra
                WHERE ra.outcome != 'open'
                  AND ra.ret_30d IS NOT NULL
                  AND ra.audited_at >= datetime('now', ? || ' days')
                """,
                (f"-{lookback_days}",),
            ).fetchall()

        if not rows:
            return None, None, None

        portfolio_ret = sum(r["ret_30d"] for r in rows) / len(rows)

        if _qqq_return_override is not None:
            qqq_ret = _qqq_return_override
        else:
            qqq_ret = self._get_qqq_return(lookback_days)

        if qqq_ret is None:
            return None, None, None

        alpha = portfolio_ret - qqq_ret
        alpha_30d = alpha if lookback_days <= 30 else None
        alpha_60d = alpha if lookback_days <= 60 else None
        alpha_180d = alpha if lookback_days <= 180 else None
        return alpha_30d, alpha_60d, alpha_180d

    @staticmethod
    def _compute_status(
        score_ic: float | None,
        llm_lift: float | None,
        expectancy_r: float | None,
        profit_factor: float | None,
        alpha_vs_qqq_60d: float | None,
    ) -> str:
        def is_bad(x: float | None, threshold: float) -> bool:
            return x is not None and x < threshold

        if (
            is_bad(score_ic, 0)
            or is_bad(expectancy_r, 0)
            or is_bad(profit_factor, 1.0)
            or is_bad(alpha_vs_qqq_60d, 0)
        ):
            return "red"

        if not any(x is not None for x in [score_ic, expectancy_r, profit_factor, alpha_vs_qqq_60d]):
            return "red"

        if (
            (score_ic is None or score_ic > 0.05)
            and (llm_lift is None or llm_lift > 0)
            and (expectancy_r is None or expectancy_r > 0)
            and (profit_factor is None or profit_factor > 1.25)
            and (alpha_vs_qqq_60d is None or alpha_vs_qqq_60d > 0)
        ):
            return "green"

        return "yellow"

    def run(
        self,
        lookback_days: int = 60,
        _qqq_return_override: float | None = None,
    ) -> dict[str, Any]:
        """Compute all metrics, persist snapshot, return result dict."""
        try:
            ic, _ = self._compute_score_ic(lookback_days)
        except Exception:
            ic = None
        try:
            lift_30d, lift_60d = self._compute_llm_lift(lookback_days)
        except Exception:
            lift_30d, lift_60d = None, None
        try:
            trade_metrics = self._compute_trade_metrics(lookback_days)
        except Exception:
            trade_metrics = {
                "recommendation_count": 0, "win_rate": None, "avg_return": None,
                "avg_r_multiple": None, "expectancy_r": None, "profit_factor": None,
            }
        try:
            alpha_30d, alpha_60d, alpha_180d = self._compute_alpha_vs_qqq(
                lookback_days, _qqq_return_override
            )
        except Exception:
            alpha_30d, alpha_60d, alpha_180d = None, None, None

        status = self._compute_status(
            score_ic=ic,
            llm_lift=lift_60d,
            expectancy_r=trade_metrics.get("expectancy_r"),
            profit_factor=trade_metrics.get("profit_factor"),
            alpha_vs_qqq_60d=alpha_60d,
        )

        snapshot = {
            "id": _new_id(),
            "generated_at": _now(),
            "lookback_days": lookback_days,
            "recommendation_count": trade_metrics.get("recommendation_count"),
            "score_ic": ic,
            "llm_lift_30d": lift_30d,
            "llm_lift_60d": lift_60d,
            "win_rate": trade_metrics.get("win_rate"),
            "avg_return": trade_metrics.get("avg_return"),
            "avg_r_multiple": trade_metrics.get("avg_r_multiple"),
            "expectancy_r": trade_metrics.get("expectancy_r"),
            "profit_factor": trade_metrics.get("profit_factor"),
            "alpha_vs_qqq_30d": alpha_30d,
            "alpha_vs_qqq_60d": alpha_60d,
            "alpha_vs_qqq_180d": alpha_180d,
            "status": status,
        }

        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO validation_snapshots
                    (id, generated_at, lookback_days, recommendation_count,
                     score_ic, llm_lift_30d, llm_lift_60d,
                     win_rate, avg_return, avg_r_multiple,
                     expectancy_r, profit_factor,
                     alpha_vs_qqq_30d, alpha_vs_qqq_60d, alpha_vs_qqq_180d,
                     status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    snapshot["id"], snapshot["generated_at"], snapshot["lookback_days"],
                    snapshot["recommendation_count"], snapshot["score_ic"],
                    snapshot["llm_lift_30d"], snapshot["llm_lift_60d"],
                    snapshot["win_rate"], snapshot["avg_return"], snapshot["avg_r_multiple"],
                    snapshot["expectancy_r"], snapshot["profit_factor"],
                    snapshot["alpha_vs_qqq_30d"], snapshot["alpha_vs_qqq_60d"],
                    snapshot["alpha_vs_qqq_180d"], snapshot["status"],
                ),
            )

        return snapshot
