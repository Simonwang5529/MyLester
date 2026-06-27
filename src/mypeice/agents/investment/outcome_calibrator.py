from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mypeice.agents.investment.world_model_store import WorldModelStore


class OutcomeCalibrator:
    """Aggregate stage outcomes into hit-rate and PnL calibration stats."""

    def __init__(self, wm_store: WorldModelStore) -> None:
        self._store = wm_store

    def overall_accuracy(self, *, days_back: int = 90) -> dict[str, Any]:
        with self._store.store.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS n_total,
                    COUNT(event_judgment_correct) AS n_with_judgment,
                    SUM(CASE WHEN event_judgment_correct = 1 THEN 1 ELSE 0 END) AS n_correct,
                    AVG(CASE WHEN pnl_if_acted IS NOT NULL THEN pnl_if_acted END) AS avg_pnl
                FROM stage_outcomes
                WHERE evaluated_at >= date('now', ?)
                """,
                (f"-{days_back} days",),
            ).fetchone()

        n_total = int(row[0] or 0)
        n_with_judgment = int(row[1] or 0)
        n_correct = int(row[2] or 0)
        avg_pnl = row[3]
        accuracy_pct = (
            round(n_correct / n_with_judgment * 100, 2)
            if n_with_judgment > 0
            else 0.0
        )
        return {
            "n_total": n_total,
            "n_with_judgment": n_with_judgment,
            "n_correct_direction": n_correct,
            "accuracy_pct": accuracy_pct,
            "avg_pnl_pct": round(float(avg_pnl), 3) if avg_pnl is not None else None,
            "days_back": days_back,
        }

    def stats_by_decision(self, *, days_back: int = 90) -> list[dict[str, Any]]:
        with self._store.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    a.decision,
                    COUNT(*) AS n_total,
                    AVG(o.pnl_if_acted) AS avg_pnl,
                    SUM(CASE WHEN o.pnl_if_acted > 0 THEN 1 ELSE 0 END) AS n_wins,
                    COUNT(o.pnl_if_acted) AS n_with_pnl
                FROM stage_outcomes o
                JOIN world_model_analysis a ON a.id = o.analysis_id
                WHERE o.evaluated_at >= date('now', ?)
                GROUP BY a.decision
                ORDER BY n_total DESC, a.decision ASC
                """,
                (f"-{days_back} days",),
            ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            n_with_pnl = int(row[4] or 0)
            n_wins = int(row[3] or 0)
            avg_pnl = row[2]
            result.append(
                {
                    "decision": row[0],
                    "n_total": int(row[1] or 0),
                    "avg_pnl": round(float(avg_pnl), 3) if avg_pnl is not None else None,
                    "win_rate_pct": (
                        round(n_wins / n_with_pnl * 100, 1)
                        if n_with_pnl > 0
                        else None
                    ),
                    "n_with_pnl": n_with_pnl,
                }
            )
        return result
