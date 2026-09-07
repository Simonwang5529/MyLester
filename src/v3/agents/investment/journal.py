"""Trade journal: records recommendations, links actual trades, audits outcomes,
and tracks alpha-lab phase promotion."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import ACCOUNT_RISK_PCT, ACTIVE_ALPHA_LAB_PHASE, get_alpha_lab_phase
from .storage import InvestmentStore

_CORE_ANCHORS: set[str] = {"SPY", "QQQ", "VTI", "AGG", "GLD"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


_DDL = """
CREATE TABLE IF NOT EXISTS trade_recommendations (
    id TEXT PRIMARY KEY,
    recommendation_key TEXT UNIQUE NOT NULL,
    plan_id TEXT,
    recorded_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    entry_status TEXT NOT NULL,
    entry_zone REAL NOT NULL,
    score REAL,
    stop_price REAL,
    tp1 REAL,
    tp2 REAL,
    max_holding_days INTEGER,
    strategy_layer TEXT NOT NULL DEFAULT 'dynamic',
    resolved INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS actual_trades (
    id TEXT PRIMARY KEY,
    broker TEXT NOT NULL DEFAULT 'schwab',
    ticker TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    execution_price REAL NOT NULL,
    executed_at TEXT NOT NULL,
    order_id_hash TEXT,
    linked_recommendation_id TEXT,
    link_confidence TEXT DEFAULT 'low',
    manual_override_allowed INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS recommendation_audit (
    id TEXT PRIMARY KEY,
    recommendation_id TEXT NOT NULL,
    audited_at TEXT NOT NULL,
    ret_7d REAL,
    ret_14d REAL,
    ret_30d REAL,
    max_drawdown REAL,
    max_gain REAL,
    hit_tp1 INTEGER,
    hit_tp2 INTEGER,
    hit_stop INTEGER,
    outcome TEXT,
    r_multiple_final REAL,
    initial_risk_dollars REAL
);

CREATE TABLE IF NOT EXISTS alpha_lab_phase_log (
    id TEXT PRIMARY KEY,
    logged_at TEXT NOT NULL,
    old_phase INTEGER NOT NULL,
    new_phase INTEGER NOT NULL,
    reason TEXT NOT NULL,
    closed_trades_60d INTEGER,
    win_rate_60d REAL,
    expectancy_r_60d REAL,
    profit_factor_60d REAL
);
"""


class JournalService:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            for stmt in _DDL.strip().split(";"):
                stmt = stmt.strip()
                if stmt:
                    conn.execute(stmt)

    # ------------------------------------------------------------------
    def upsert_recommendations(self, plan: dict[str, Any]) -> int:
        """Idempotently write recommendations from a weekly plan. Returns count written."""
        plan_date = (plan.get("generated_at") or "")[:10]
        plan_id = plan.get("plan_id")
        exit_plans: dict[str, Any] = plan.get("exit_plans", {})
        rows: list[dict[str, Any]] = []

        # buy_plan rows
        buy_plan = plan.get("allocation", {}).get("buy_plan", [])
        for row in buy_plan:
            ticker = row.get("ticker", "")
            if not ticker:
                continue
            entry_status = row.get("entry_status", "buy_now")
            entry_zone = float(row.get("amount") or row.get("entry_zone") or 0.0)
            strategy_layer = "core" if ticker in _CORE_ANCHORS else "dynamic"
            ep = exit_plans.get(ticker, {})
            rows.append(
                dict(
                    ticker=ticker,
                    entry_status=entry_status,
                    entry_zone=entry_zone,
                    strategy_layer=strategy_layer,
                    score=row.get("score"),
                    stop_price=row.get("stop_price") or ep.get("initial_stop"),
                    tp1=row.get("tp1") or ep.get("tp1"),
                    tp2=row.get("tp2") or ep.get("tp2"),
                    max_holding_days=row.get("max_holding_days"),
                )
            )

        # gem_candidates
        for gem in plan.get("gem_candidates", []):
            ticker = gem.get("ticker", "")
            if not ticker:
                continue
            entry_status = gem.get("entry_status", "buy_now")
            entry_zone = float(gem.get("entry_zone") or gem.get("price") or 0.0)
            ep = exit_plans.get(ticker, {})
            rows.append(
                dict(
                    ticker=ticker,
                    entry_status=entry_status,
                    entry_zone=entry_zone,
                    strategy_layer="alpha_lab",
                    score=gem.get("score"),
                    stop_price=gem.get("stop_price") or ep.get("initial_stop"),
                    tp1=gem.get("tp1") or ep.get("tp1"),
                    tp2=gem.get("tp2") or ep.get("tp2"),
                    max_holding_days=gem.get("max_holding_days"),
                )
            )

        count = 0
        with self.store.connect() as conn:
            for r in rows:
                key = hashlib.md5(
                    f"{plan_date}|{r['ticker']}|{r['strategy_layer']}|{r['entry_status']}|{round(r['entry_zone'], 2)}".encode()
                ).hexdigest()
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO trade_recommendations
                        (id, recommendation_key, plan_id, recorded_at, ticker,
                         entry_status, entry_zone, score, stop_price, tp1, tp2,
                         max_holding_days, strategy_layer, resolved)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)
                    """,
                    (
                        _new_id(),
                        key,
                        plan_id,
                        _now(),
                        r["ticker"],
                        r["entry_status"],
                        r["entry_zone"],
                        r.get("score"),
                        r.get("stop_price"),
                        r.get("tp1"),
                        r.get("tp2"),
                        r.get("max_holding_days"),
                        r["strategy_layer"],
                    ),
                )
                count += cur.rowcount
        return count

    # ------------------------------------------------------------------
    def record_actual_trade(self, trade: dict[str, Any]) -> str:
        """Write an actual trade record. Returns the trade id."""
        self._ensure_schema()
        trade_id = trade.get("id") or _new_id()
        ticker = trade["ticker"]
        side = trade.get("side", "buy")
        execution_price = float(trade["execution_price"])
        executed_at = trade.get("executed_at") or _now()

        linked_rec_id: str | None = None
        link_confidence = "low"

        if side == "buy":
            with self.store.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, entry_zone FROM trade_recommendations
                    WHERE ticker = ? AND resolved = 0
                    ORDER BY recorded_at DESC LIMIT 5
                    """,
                    (ticker,),
                ).fetchall()
                for row in rows:
                    ez = row["entry_zone"]
                    if ez and abs(execution_price - ez) / ez <= 0.02:
                        linked_rec_id = row["id"]
                        link_confidence = "high"
                        break
                if linked_rec_id is None and rows:
                    linked_rec_id = rows[0]["id"]
                    link_confidence = "low"

        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO actual_trades
                    (id, broker, ticker, side, quantity, execution_price,
                     executed_at, order_id_hash, linked_recommendation_id,
                     link_confidence, manual_override_allowed)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    trade_id,
                    trade.get("broker", "schwab"),
                    ticker,
                    side,
                    float(trade.get("quantity", 0)),
                    execution_price,
                    executed_at,
                    trade.get("order_id_hash"),
                    linked_rec_id,
                    link_confidence,
                    int(trade.get("manual_override_allowed", 1)),
                ),
            )
        return trade_id

    # ------------------------------------------------------------------
    def get_latest_summary(self) -> dict[str, Any]:
        self._ensure_schema()
        with self.store.connect() as conn:
            # open recommendations
            open_recs = conn.execute(
                "SELECT COUNT(*) FROM trade_recommendations WHERE resolved=0"
            ).fetchone()[0]

            # closed in last 30d
            audit_30 = conn.execute(
                """
                SELECT ra.outcome, ra.r_multiple_final
                FROM recommendation_audit ra
                JOIN trade_recommendations tr ON ra.recommendation_id = tr.id
                WHERE ra.audited_at >= datetime('now','-30 days')
                  AND ra.outcome != 'open'
                """
            ).fetchall()

            closed_30d = len(audit_30)
            wins = [r for r in audit_30 if r["outcome"] in ("tp1_hit", "tp2_hit")]
            win_rate_30d = len(wins) / closed_30d if closed_30d else None
            r_mults = [r["r_multiple_final"] for r in audit_30 if r["r_multiple_final"] is not None]
            avg_r_30d = sum(r_mults) / len(r_mults) if r_mults else None
            avg_ret_30d: float | None = None  # placeholder — needs return data

            winners_r = [r for r in r_mults if r > 0]
            losers_r = [abs(r) for r in r_mults if r < 0]
            profit_factor_30d = (sum(winners_r) / sum(losers_r)) if losers_r else None
            expectancy_r_30d = avg_r_30d

            # execution summary
            linked_30d = conn.execute(
                """
                SELECT COUNT(*) FROM actual_trades
                WHERE executed_at >= datetime('now','-30 days')
                  AND linked_recommendation_id IS NOT NULL
                """
            ).fetchone()[0]

            manual_override_count = conn.execute(
                "SELECT COUNT(*) FROM actual_trades WHERE manual_override_allowed=1"
            ).fetchone()[0]

            # alpha_lab 60d
            alpha_audit = conn.execute(
                """
                SELECT ra.outcome, ra.r_multiple_final
                FROM recommendation_audit ra
                JOIN trade_recommendations tr ON ra.recommendation_id = tr.id
                WHERE tr.strategy_layer = 'alpha_lab'
                  AND ra.audited_at >= datetime('now','-60 days')
                  AND ra.outcome != 'open'
                """
            ).fetchall()

            alpha_closed_60d = len(alpha_audit)
            alpha_wins = [r for r in alpha_audit if r["outcome"] in ("tp1_hit", "tp2_hit")]
            alpha_wr = len(alpha_wins) / alpha_closed_60d if alpha_closed_60d else None
            alpha_r = [r["r_multiple_final"] for r in alpha_audit if r["r_multiple_final"] is not None]
            alpha_exp = sum(alpha_r) / len(alpha_r) if alpha_r else None
            alpha_w = [r for r in alpha_r if r > 0]
            alpha_l = [abs(r) for r in alpha_r if r < 0]
            alpha_pf = (sum(alpha_w) / sum(alpha_l)) if alpha_l else None

            current_phase = ACTIVE_ALPHA_LAB_PHASE
            phase = self.check_and_promote_phase(current_phase)
            phase_cfg = get_alpha_lab_phase(phase)
            phase_progress = phase_cfg.label if hasattr(phase_cfg, "label") else f"Phase {phase}"
            promotion_eligible = (
                alpha_closed_60d >= 10
                and (alpha_wr or 0) >= 0.55
                and (alpha_exp or 0) > 0
                and (alpha_pf or 0) >= 1.25
            )

        return {
            "recommendation_summary": {
                "open_recommendations": open_recs,
                "closed_30d": closed_30d,
                "win_rate_30d": win_rate_30d,
                "avg_return_30d": avg_ret_30d,
                "avg_r_multiple_30d": avg_r_30d,
                "expectancy_r_30d": expectancy_r_30d,
                "profit_factor_30d": profit_factor_30d,
                "score_signal_correlation": None,
            },
            "execution_summary": {
                "linked_actual_trades_30d": linked_30d,
                "followed_plan_rate": None,
                "avg_entry_slippage_pct": None,
                "manual_override_count": manual_override_count,
            },
            "alpha_lab": {
                "phase": phase,
                "closed_trades_60d": alpha_closed_60d,
                "win_rate_60d": alpha_wr,
                "expectancy_r_60d": alpha_exp,
                "profit_factor_60d": alpha_pf,
                "phase_progress": phase_progress,
                "promotion_eligible": promotion_eligible,
            },
        }

    # ------------------------------------------------------------------
    def check_and_promote_phase(self, current_phase: int) -> int:
        """Evaluate alpha-lab metrics and promote/demote phase as warranted."""
        self._ensure_schema()
        with self.store.connect() as conn:
            # Check if a promotion already happened in last 30 days
            recent_promo = conn.execute(
                """
                SELECT COUNT(*) FROM alpha_lab_phase_log
                WHERE logged_at >= datetime('now','-30 days')
                  AND new_phase > old_phase
                """
            ).fetchone()[0]

            alpha_rows = conn.execute(
                """
                SELECT ra.outcome, ra.r_multiple_final
                FROM recommendation_audit ra
                JOIN trade_recommendations tr ON ra.recommendation_id = tr.id
                WHERE tr.strategy_layer = 'alpha_lab'
                  AND tr.resolved = 1
                  AND ra.audited_at >= datetime('now','-60 days')
                """
            ).fetchall()

            closed = len(alpha_rows)
            wins = [r for r in alpha_rows if r["outcome"] in ("tp1_hit", "tp2_hit")]
            win_rate = len(wins) / closed if closed else 0.0
            r_vals = [r["r_multiple_final"] for r in alpha_rows if r["r_multiple_final"] is not None]
            expectancy_r = sum(r_vals) / len(r_vals) if r_vals else 0.0
            w_sum = sum(r for r in r_vals if r > 0)
            l_sum = sum(abs(r) for r in r_vals if r < 0)
            profit_factor = w_sum / l_sum if l_sum else 0.0

            new_phase = current_phase

            # Demotion check: 30d realized pnl < 0
            alpha_30d = conn.execute(
                """
                SELECT ra.r_multiple_final
                FROM recommendation_audit ra
                JOIN trade_recommendations tr ON ra.recommendation_id = tr.id
                WHERE tr.strategy_layer = 'alpha_lab'
                  AND tr.resolved = 1
                  AND ra.audited_at >= datetime('now','-30 days')
                """
            ).fetchall()
            pnl_30d = sum(r["r_multiple_final"] for r in alpha_30d if r["r_multiple_final"] is not None)

            if pnl_30d < 0:
                if current_phase >= 3:
                    new_phase = current_phase - 1
                # Phase 2 or 1 stays (freeze)
            elif not recent_promo:
                from .validation_service import ValidationService
                vs = ValidationService(store=self.store)
                val = vs.get_latest()

                oldest_rec = conn.execute(
                    """SELECT MIN(recorded_at) FROM trade_recommendations
                       WHERE strategy_layer='alpha_lab'"""
                ).fetchone()[0]
                days_live = 0
                if oldest_rec:
                    try:
                        t0 = datetime.fromisoformat(oldest_rec.replace("Z", "+00:00"))
                        days_live = (datetime.now(timezone.utc) - t0).days
                    except Exception:
                        days_live = 0

                def _pos(key: str) -> bool:
                    v = val.get(key) if val else None
                    return v is not None and v > 0

                if (
                    closed >= 10
                    and days_live >= 60
                    and expectancy_r > 0
                    and profit_factor >= 1.25
                    and val is not None
                    and _pos("score_ic")
                    and _pos("llm_lift_60d")
                    and _pos("alpha_vs_qqq_60d")
                ):
                    new_phase = current_phase + 1

            if new_phase != current_phase:
                reason = "promotion" if new_phase > current_phase else "demotion"
                conn.execute(
                    """
                    INSERT INTO alpha_lab_phase_log
                        (id, logged_at, old_phase, new_phase, reason,
                         closed_trades_60d, win_rate_60d, expectancy_r_60d, profit_factor_60d)
                    VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        _new_id(),
                        _now(),
                        current_phase,
                        new_phase,
                        reason,
                        closed,
                        win_rate,
                        expectancy_r,
                        profit_factor,
                    ),
                )

        return new_phase

    # ------------------------------------------------------------------
    def enqueue_audit_if_stale(self) -> None:
        """Run audit synchronously if any unresolved recommendations are > 7 days old."""
        self._ensure_schema()
        with self.store.connect() as conn:
            stale = conn.execute(
                """
                SELECT COUNT(*) FROM trade_recommendations
                WHERE resolved = 0
                  AND recorded_at <= datetime('now','-7 days')
                """
            ).fetchone()[0]
        if stale:
            JournalAuditService(store=self.store).run()


# ---------------------------------------------------------------------------

class JournalAuditService:
    def __init__(
        self,
        store: InvestmentStore | None = None,
        price_service: Any | None = None,
    ) -> None:
        self.store = store or InvestmentStore()
        self.price_service = price_service

    def _get_price(self, ticker: str) -> float | None:
        if self.price_service:
            try:
                return self.price_service.get_price(ticker)
            except Exception:
                return None
        try:
            import yfinance as yf  # type: ignore
            return yf.Ticker(ticker).fast_info.last_price
        except Exception:
            return None

    def run(self) -> int:
        """Audit unresolved recommendations. Returns count updated."""
        JournalService(store=self.store)._ensure_schema()
        with self.store.connect() as conn:
            recs = conn.execute(
                """
                SELECT * FROM trade_recommendations
                WHERE resolved = 0
                  AND recorded_at <= datetime('now','-7 days')
                """
            ).fetchall()

        count = 0
        for rec in recs:
            rec = self.store.row_to_dict(rec)
            ticker = rec["ticker"]
            entry_zone = rec["entry_zone"] or 0.0
            stop_price = rec.get("stop_price")
            tp1 = rec.get("tp1")
            tp2 = rec.get("tp2")

            current_price = self._get_price(ticker)
            if current_price is None or entry_zone == 0:
                continue

            ret = (current_price - entry_zone) / entry_zone

            hit_tp1 = int(tp1 is not None and current_price >= tp1)
            hit_tp2 = int(tp2 is not None and current_price >= tp2)
            hit_stop = int(stop_price is not None and current_price <= stop_price)

            if hit_tp2:
                outcome = "tp2_hit"
            elif hit_tp1:
                outcome = "tp1_hit"
            elif hit_stop:
                outcome = "stop_hit"
            else:
                outcome = "open"

            risk = abs(entry_zone - stop_price) if stop_price else None
            r_multiple = (ret * entry_zone / risk) if risk else None
            initial_risk_dollars = (
                ACCOUNT_RISK_PCT * entry_zone if entry_zone else None
            )

            audit_id = _new_id()
            now = _now()

            with self.store.connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO recommendation_audit
                        (id, recommendation_id, audited_at,
                         ret_7d, ret_14d, ret_30d,
                         max_drawdown, max_gain,
                         hit_tp1, hit_tp2, hit_stop,
                         outcome, r_multiple_final, initial_risk_dollars)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        audit_id,
                        rec["id"],
                        now,
                        ret, ret, ret,  # placeholder — same value for all intervals
                        min(ret, 0.0),
                        max(ret, 0.0),
                        hit_tp1,
                        hit_tp2,
                        hit_stop,
                        outcome,
                        r_multiple,
                        initial_risk_dollars,
                    ),
                )
                if outcome != "open":
                    conn.execute(
                        "UPDATE trade_recommendations SET resolved=1 WHERE id=?",
                        (rec["id"],),
                    )
            count += 1

        return count


# ---------------------------------------------------------------------------

class NoOpJournalService:
    def upsert_recommendations(self, plan: dict[str, Any]) -> int:
        return 0

    def record_actual_trade(self, trade: dict[str, Any]) -> str:
        return ""

    def get_latest_summary(self) -> dict[str, Any]:
        return {}

    def enqueue_audit_if_stale(self) -> None:
        pass
