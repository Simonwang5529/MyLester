from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from v3.agents.investment.live_phase8_selector import (
    merge_live_phase8_selector_into_evidence,
)
from v3.agents.investment.storage import InvestmentStore


class OpportunityScorecardStore:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self._store = store or InvestmentStore()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._store.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS opportunity_scorecards (
                    id           TEXT PRIMARY KEY,
                    as_of        TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    scorecard_json TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_opp_scorecards_as_of "
                "ON opportunity_scorecards(as_of)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS opportunity_candidate_snapshots (
                    id           TEXT PRIMARY KEY,
                    scorecard_id TEXT NOT NULL,
                    as_of        TEXT NOT NULL,
                    ticker       TEXT NOT NULL,
                    selected     INTEGER NOT NULL,
                    grade        TEXT NOT NULL,
                    action       TEXT NOT NULL,
                    sleeve       TEXT NOT NULL,
                    rank_overall INTEGER,
                    score_json   TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    rules_json   TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_opp_candidates_as_of_ticker "
                "ON opportunity_candidate_snapshots(as_of, ticker)"
            )

    def save(self, scorecard: Any, evidence_by_ticker: dict[str, Any] | None = None) -> str:
        scorecard_id = str(uuid.uuid4())
        as_of = scorecard.as_of
        generated_at = scorecard.generated_at
        created_at = datetime.now(timezone.utc).isoformat()
        scorecard_json = json.dumps(dataclasses.asdict(scorecard))

        with self._store.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO opportunity_scorecards "
                "(id, as_of, generated_at, scorecard_json, created_at) VALUES (?,?,?,?,?)",
                (scorecard_id, as_of, generated_at, scorecard_json, created_at),
            )

            all_opps = getattr(scorecard, "all_graded", None) or (
                scorecard.s_opportunities
                + scorecard.a_opportunities
                + scorecard.b_opportunities
                + scorecard.c_watch
            )
            selected_tickers = {
                g.ticker for g in
                scorecard.s_opportunities + scorecard.a_opportunities + scorecard.b_opportunities
            }

            for rank, opp in enumerate(all_opps, start=1):
                evidence = (evidence_by_ticker or {}).get(opp.ticker, {})
                if dataclasses.is_dataclass(evidence) and not isinstance(evidence, type):
                    evidence_dict = dataclasses.asdict(evidence)
                elif isinstance(evidence, dict):
                    evidence_dict = evidence
                else:
                    evidence_dict = {}
                if evidence_dict:
                    evidence_dict = merge_live_phase8_selector_into_evidence(
                        evidence_dict,
                        ticker=opp.ticker,
                        graded=opp,
                        as_of=as_of,
                        selector_rank=rank,
                        account_context={
                            "account_value": getattr(scorecard, "account_value", None),
                            "cash_available": getattr(scorecard, "cash_available", None),
                        },
                    )
                conn.execute(
                    "INSERT INTO opportunity_candidate_snapshots "
                    "(id, scorecard_id, as_of, ticker, selected, grade, action, "
                    "sleeve, rank_overall, score_json, evidence_json, rules_json, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(uuid.uuid4()),
                        scorecard_id,
                        as_of,
                        opp.ticker,
                        1 if opp.ticker in selected_tickers else 0,
                        opp.grade,
                        opp.action,
                        opp.sleeve,
                        rank,
                        json.dumps({
                            "alpha_score": opp.alpha_score,
                            "alpha_fallback_score": getattr(opp, "alpha_fallback_score", None),
                            "ranking_score": round(float(opp.ranking_score), 2),
                            "catalyst_score": opp.catalyst_score,
                            "adjusted_rs_score": getattr(opp, "adjusted_rs_score", None),
                            "sector": getattr(opp, "sector", None),
                            "factor_contribution": getattr(opp, "factor_contribution", None),
                        }),
                        json.dumps(evidence_dict),
                        json.dumps(opp.rules_fired),
                        created_at,
                    ),
                )

        return scorecard_id

    def get_latest(self, date: str | None = None) -> dict[str, Any] | None:
        with self._store.connect() as conn:
            if date:
                row = conn.execute(
                    "SELECT scorecard_json FROM opportunity_scorecards "
                    "WHERE as_of=? ORDER BY created_at DESC LIMIT 1",
                    (date,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT scorecard_json FROM opportunity_scorecards "
                    "ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
        return json.loads(row[0]) if row else None

    def get_recent_scorecards(self, *, limit: int = 5) -> list[dict[str, Any]]:
        with self._store.connect() as conn:
            rows = conn.execute(
                "SELECT scorecard_json FROM opportunity_scorecards "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def get_candidates(self, date: str | None = None) -> list[dict[str, Any]]:
        scorecard_id = self._latest_scorecard_id(date)
        if not scorecard_id:
            return []
        with self._store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM opportunity_candidate_snapshots "
                "WHERE scorecard_id=? ORDER BY rank_overall ASC",
                (scorecard_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def _latest_scorecard_id(self, date: str | None = None) -> str | None:
        with self._store.connect() as conn:
            if date:
                row = conn.execute(
                    "SELECT id FROM opportunity_scorecards "
                    "WHERE as_of=? ORDER BY created_at DESC LIMIT 1",
                    (date,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id FROM opportunity_scorecards "
                    "ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
        return str(row[0]) if row else None
