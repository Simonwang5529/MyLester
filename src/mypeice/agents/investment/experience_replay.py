from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore

HORIZONS = (5, 10, 20)


class PriceRangeProviderProtocol:
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        ...


class ExperienceReplayService:
    def __init__(
        self,
        *,
        store: InvestmentStore | None = None,
        price_provider: PriceRangeProviderProtocol | None = None,
        buffer_limit: int = 5000,
        default_benchmark: str = "QQQ",
        ranking_min_samples: int = 100,
        ranking_sample_context_min: int = 20,
        min_labeling_coverage: float = 0.0,
    ) -> None:
        self.store = store or InvestmentStore()
        self.price_provider = price_provider
        self.buffer_limit = max(100, int(buffer_limit))
        self.default_benchmark = str(default_benchmark or "QQQ").upper()
        self.ranking_min_samples = max(0, int(ranking_min_samples))
        self.ranking_sample_context_min = max(1, int(ranking_sample_context_min))
        self.min_labeling_coverage = max(0.0, min(1.0, float(min_labeling_coverage)))
        self._ensure_schema()

    def shadow_context_for_opportunity(
        self,
        opportunity: dict[str, Any],
        *,
        regime: str,
    ) -> dict[str, Any]:
        return _experience_context(opportunity, regime=_normalize_regime(regime))

    def record_plan_decisions(
        self,
        plan: dict[str, Any],
        *,
        source: str = "weekly_plan",
    ) -> dict[str, Any]:
        as_of = str(plan.get("as_of") or datetime.now(timezone.utc).date().isoformat())[:10]
        generated_at = str(plan.get("generated_at") or datetime.now(timezone.utc).isoformat())
        regime = _normalize_regime((plan.get("market_regime") or {}).get("state"))
        opportunities = list(
            (plan.get("active_profit_plan") or {}).get("opportunities") or []
        )
        rows = [
            self._experience_row(
                ticker=str(opp.get("ticker") or "").upper(),
                opportunity=opp,
                as_of=as_of,
                generated_at=generated_at,
                regime=regime,
                source=source,
                benchmark=self.default_benchmark,
            )
            for opp in opportunities
            if str(opp.get("ticker") or "").strip()
        ]
        saved = 0
        skipped = 0
        with self.store.connect() as conn:
            for row in rows:
                if row is None:
                    skipped += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO experience_replay (
                        id, timestamp, as_of, generated_at, ticker, source, benchmark,
                        context_key, regime, rotation_alignment, extension_score, sector_flow,
                        relative_strength, entry_rank, entry_score, decision, return_pct, alpha_pct,
                        future_5d_alpha, future_10d_alpha, future_20d_alpha
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        timestamp=excluded.timestamp,
                        as_of=excluded.as_of,
                        generated_at=excluded.generated_at,
                        source=excluded.source,
                        benchmark=excluded.benchmark,
                        context_key=excluded.context_key,
                        regime=excluded.regime,
                        rotation_alignment=excluded.rotation_alignment,
                        extension_score=excluded.extension_score,
                        sector_flow=excluded.sector_flow,
                        relative_strength=excluded.relative_strength,
                        entry_rank=excluded.entry_rank,
                        entry_score=excluded.entry_score,
                        decision=excluded.decision,
                        return_pct=excluded.return_pct,
                        alpha_pct=excluded.alpha_pct,
                        future_5d_alpha=excluded.future_5d_alpha,
                        future_10d_alpha=excluded.future_10d_alpha,
                        future_20d_alpha=excluded.future_20d_alpha
                    """,
                    [
                        row["id"],
                        row["timestamp"],
                        row["as_of"],
                        row["generated_at"],
                        row["ticker"],
                        row["source"],
                        row["benchmark"],
                        row["context_key"],
                        row["regime"],
                        row["rotation_alignment"],
                        row["extension_score"],
                        row["sector_flow"],
                        row["relative_strength"],
                        row["entry_rank"],
                        row["entry_score"],
                        row["decision"],
                        row["return_pct"],
                        row["alpha_pct"],
                        row["future_5d_alpha"],
                        row["future_10d_alpha"],
                        row["future_20d_alpha"],
                    ],
                )
                saved += 1
            self._trim_buffer(conn=conn)
        self.rebuild_patterns()
        return {
            "agent": "experience_replay",
            "status": "recorded",
            "source": source,
            "as_of": as_of,
            "generated_at": generated_at,
            "buffer_limit": self.buffer_limit,
            "saved": saved,
            "skipped": skipped,
        }

    def ingest_scorecard_rows(
        self,
        *,
        scorecard_rows: list[dict[str, Any]],
        trades: list[dict[str, Any]] | None = None,
        world_snapshots: list[dict[str, Any]] | None = None,
        source: str = "history_json",
        generated_at: str | None = None,
        benchmark: str | None = None,
        dry_run: bool = False,
        rebuild_patterns: bool = True,
    ) -> dict[str, Any]:
        """Import historical scorecard rows into experience_replay with optional outcomes."""
        if not scorecard_rows:
            return {
                "agent": "experience_replay",
                "status": "skipped",
                "source": source,
                "as_of": None,
                "generated_at": generated_at,
                "buffer_limit": self.buffer_limit,
                "saved": 0,
                "updated": 0,
                "skipped": 0,
            }
        trade_map = _trade_lookup_index((trades or []))
        snapshot_map = _snapshot_index((world_snapshots or []))
        as_ofs: set[str] = set()
        parsed_rows: list[tuple[str, dict[str, Any]]] = []
        for row in scorecard_rows:
            as_of = str(row.get("date") or "").strip()[:10]
            if not as_of:
                continue
            as_ofs.add(as_of)
            ticker = str(row.get("ticker") or "").upper()
            if not ticker:
                continue
            context = _scorecard_context(row=row, snapshot=snapshot_map.get(as_of))
            if not context:
                continue
            opportunity_context = {
                "ticker": ticker,
                "decision": str(row.get("decision") or "").strip(),
                "active_ranking_score": _first_float(
                    row.get("score"),
                    row.get("ranking_score"),
                    row.get("quality_adjusted_score"),
                ),
                "entry_rank": _to_int(row.get("entry_rank")),
                "capital_flow": {
                    "factors": {
                        "sector_rotation": {"score": context["sector_flow"]},
                        "relative_strength": {"score": context["relative_strength"]},
                    },
                    "theme_rotation_score": context["sector_flow"],
                    "relative_strength_score": context["relative_strength"],
                },
                "intraday_flow": {"intraday_extension_risk": context["extension_score"]},
                "style_rotation": {
                    "status": "strong" if context["rotation_alignment"] else "weak",
                },
            }
            decision = str(_coerce_decision(opportunity_context["decision"], default="observe"))
            outcome = _outcome_from_trade(trade=trade_map.get((as_of, ticker)))
            row_data = self._experience_row(
                ticker=ticker,
                opportunity=opportunity_context,
                as_of=as_of,
                generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
                regime=context["regime"],
                source=f"{source}:{ticker}:{as_of}:{decision}",
                benchmark=benchmark or self.default_benchmark,
                custom_context=context,
                **outcome,
            )
            if row_data:
                parsed_rows.append((as_of, row_data))
        if not parsed_rows:
            return {
                "agent": "experience_replay",
                "status": "skipped",
                "source": source,
                "as_of": sorted(as_ofs)[-1] if as_ofs else None,
                "generated_at": generated_at,
                "buffer_limit": self.buffer_limit,
                "saved": 0,
                "updated": 0,
                "skipped": len(scorecard_rows),
            }
        if dry_run:
            return {
                "agent": "experience_replay",
                "status": "dry_run",
                "source": source,
                "as_of": sorted(as_ofs)[-1],
                "generated_at": generated_at,
                "buffer_limit": self.buffer_limit,
                "saved": len(parsed_rows),
                "updated": 0,
                "skipped": 0,
            }
        saved = 0
        updated = 0
        with self.store.connect() as conn:
            for _, row_data in parsed_rows:
                existing = conn.execute(
                    "SELECT 1 FROM experience_replay WHERE id = ? LIMIT 1",
                    (row_data["id"],),
                ).fetchone()
                if existing is None:
                    saved += 1
                else:
                    updated += 1
                conn.execute(
                    """
                    INSERT INTO experience_replay (
                        id, timestamp, as_of, generated_at, ticker, source, benchmark,
                        context_key, regime, rotation_alignment, extension_score, sector_flow,
                        relative_strength, entry_rank, entry_score, decision, return_pct, alpha_pct,
                        future_5d_alpha, future_10d_alpha, future_20d_alpha
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        timestamp=excluded.timestamp,
                        as_of=excluded.as_of,
                        generated_at=excluded.generated_at,
                        source=excluded.source,
                        benchmark=excluded.benchmark,
                        context_key=excluded.context_key,
                        regime=excluded.regime,
                        rotation_alignment=excluded.rotation_alignment,
                        extension_score=excluded.extension_score,
                        sector_flow=excluded.sector_flow,
                        relative_strength=excluded.relative_strength,
                        entry_rank=excluded.entry_rank,
                        entry_score=excluded.entry_score,
                        decision=excluded.decision,
                        return_pct=excluded.return_pct,
                        alpha_pct=excluded.alpha_pct,
                        future_5d_alpha=excluded.future_5d_alpha,
                        future_10d_alpha=excluded.future_10d_alpha,
                        future_20d_alpha=excluded.future_20d_alpha
                    """,
                    [
                        row_data["id"],
                        row_data["timestamp"],
                        row_data["as_of"],
                        row_data["generated_at"],
                        row_data["ticker"],
                        row_data["source"],
                        row_data["benchmark"],
                        row_data["context_key"],
                        row_data["regime"],
                        row_data["rotation_alignment"],
                        row_data["extension_score"],
                        row_data["sector_flow"],
                        row_data["relative_strength"],
                        row_data["entry_rank"],
                        row_data["entry_score"],
                        row_data["decision"],
                        row_data["return_pct"],
                        row_data["alpha_pct"],
                        row_data["future_5d_alpha"],
                        row_data["future_10d_alpha"],
                        row_data["future_20d_alpha"],
                    ],
                )
            self._trim_buffer(conn=conn)
        if rebuild_patterns:
            rebuild_result = self.rebuild_patterns()
        else:
            rebuild_result = {
                "agent": "experience_replay",
                "status": "pending",
                "pattern_count": 0,
                "sample_count": 0,
            }
        return {
            "agent": "experience_replay",
            "status": "imported",
            "source": source,
            "as_of": sorted(as_ofs)[-1],
            "generated_at": generated_at,
            "buffer_limit": self.buffer_limit,
            "saved": saved,
            "updated": updated,
            "skipped": len(scorecard_rows) - len(parsed_rows),
            "rebuild": rebuild_result,
        }

    def latest(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM experience_replay
                ORDER BY as_of DESC, generated_at DESC, timestamp DESC, id DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 500)),),
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def by_context(
        self,
        context_key: str,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM experience_replay
                WHERE context_key = ?
                ORDER BY as_of DESC, generated_at DESC, timestamp DESC, id DESC
                LIMIT ?
                """,
                (context_key, max(1, min(int(limit), 500))),
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def patterns(
        self,
        *,
        min_sample_size: int = 1,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        limit_i = max(1, min(int(limit), 500))
        min_size = max(1, int(min_sample_size))
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM experience_patterns
                WHERE sample_count >= ?
                ORDER BY sample_count DESC, avg_alpha DESC, pattern_key ASC
                LIMIT ?
                """,
                (min_size, limit_i),
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def can_influence_ranking(self) -> bool:
        """Whether replay has enough accumulated history to influence production ranking."""
        if self.ranking_min_samples <= 0:
            return False
        if self._total_pattern_sample_count() < self.ranking_min_samples:
            return False
        if self.min_labeling_coverage > 0.0:
            if self._labeling_coverage() < self.min_labeling_coverage:
                return False
        return True

    def _labeling_coverage(self) -> float:
        """Fraction of rows that are old enough AND have future_20d_alpha labeled."""
        with self.store.connect() as conn:
            eligible = conn.execute(
                "SELECT COUNT(*) FROM experience_replay WHERE date(as_of) <= date('now', '-21 days')"
            ).fetchone()[0]
            if eligible == 0:
                return 0.0
            labeled = conn.execute(
                """SELECT COUNT(*) FROM experience_replay
                   WHERE date(as_of) <= date('now', '-21 days')
                   AND future_20d_alpha IS NOT NULL"""
            ).fetchone()[0]
        return labeled / eligible

    def ranking_status(self) -> dict[str, Any]:
        total_samples = self._total_pattern_sample_count()
        coverage = self._labeling_coverage() if self.min_labeling_coverage > 0.0 else None
        # Derive can_rank inline to avoid re-computing coverage via can_influence_ranking()
        can_rank = (
            self.ranking_min_samples > 0
            and total_samples >= self.ranking_min_samples
            and (coverage is None or coverage >= self.min_labeling_coverage)
        )
        return {
            "agent": "experience_replay",
            "phase": "recording_only" if not can_rank else "ranking_active",
            "total_samples": total_samples,
            "required_samples": self.ranking_min_samples,
            "required_context_samples": self.ranking_sample_context_min,
            "can_influence_ranking": can_rank,
            "labeling_coverage_pct": round(coverage * 100, 2) if coverage is not None else None,
            "min_labeling_coverage_pct": round(self.min_labeling_coverage * 100, 2),
        }

    def best_patterns(
        self,
        *,
        min_sample_size: int = 1,
        limit: int = 50,
        eligible_only: bool = False,
    ) -> list[dict[str, Any]]:
        return self._pattern_ranked(
            min_sample_size=min_sample_size,
            limit=limit,
            eligible_only=eligible_only,
            ascending=False,
        )

    def _total_pattern_sample_count(self) -> int:
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(sample_count), 0) AS n FROM experience_patterns"
            ).fetchone()
        return int(row["n"]) if row and row["n"] is not None else 0

    def worst_patterns(
        self,
        *,
        min_sample_size: int = 1,
        limit: int = 50,
        eligible_only: bool = False,
    ) -> list[dict[str, Any]]:
        return self._pattern_ranked(
            min_sample_size=min_sample_size,
            limit=limit,
            eligible_only=eligible_only,
            ascending=True,
        )

    def patterns_for_context(self, context_key: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM experience_patterns
                WHERE context_key = ?
                """,
                (context_key,),
            ).fetchone()
        return [self.store.row_to_dict(row)] if row else []

    def pattern(self, pattern_key: str) -> dict[str, Any] | None:
        key = _norm(pattern_key).lower()
        if not key:
            return None
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM experience_patterns
                WHERE LOWER(pattern_key) = ?
                """,
                (key,),
            ).fetchone()
        return self.store.row_to_dict(row) if row else None

    def update_outcomes(self, *, benchmark: str = "QQQ") -> dict[str, Any]:
        if self.price_provider is None:
            raise RuntimeError("ExperienceReplayService.update_outcomes requires a price provider.")
        rows = self._rows_for_outcome_update()
        updated = 0
        skipped: list[dict[str, Any]] = []
        for row in rows:
            try:
                outcome = self._outcome_for_row(row, benchmark=benchmark.upper())
            except Exception as exc:
                skipped.append({"experience_id": row["id"], "ticker": row["ticker"], "reason": str(exc)})
                continue
            if outcome is None:
                skipped.append({"experience_id": row["id"], "ticker": row["ticker"], "reason": "Insufficient forward price data."})
                continue
            self._save_outcome(row["id"], outcome)
            updated += 1
        self.rebuild_patterns()
        return {
            "agent": "experience_replay",
            "status": "completed",
            "benchmark": str(benchmark).upper(),
            "checked": len(rows),
            "updated": updated,
            "skipped": len(skipped),
            "skipped_samples": skipped[:20],
        }

    def rebuild_patterns(self) -> dict[str, Any]:
        rows = self._all_rows_with_alpha()
        patterns: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = _norm(row.get("context_key"))
            if not key:
                continue
            pattern_key = _pattern_key_from_context_key(key)
            alpha_20d = _to_float(row.get("future_20d_alpha"))
            alpha_10d = _to_float(row.get("future_10d_alpha"))
            alpha_5d = _to_float(row.get("future_5d_alpha"))
            ret = _to_float(row.get("return_pct"))
            if alpha_20d is None:
                continue
            entry = patterns.setdefault(
                key,
                {
                    "pattern_key": pattern_key,
                    "context_key": key,
                    "future_20d_values": [],
                    "future_10d_values": [],
                    "future_5d_values": [],
                    "return_values": [],
                    "last_seen": None,
                },
            )
            entry["future_20d_values"].append(alpha_20d)
            if alpha_10d is not None:
                entry["future_10d_values"].append(alpha_10d)
            if alpha_5d is not None:
                entry["future_5d_values"].append(alpha_5d)
            if ret is not None:
                entry["return_values"].append(ret)
            entry["last_seen"] = max(
                str(entry.get("last_seen") or ""),
                str(row.get("as_of") or ""),
            )

        with self.store.connect() as conn:
            conn.execute("DELETE FROM experience_patterns")
            for context_key, profile in patterns.items():
                pattern_key = str(profile.get("pattern_key") or _pattern_key_from_context_key(context_key))
                samples_20d = [float(v) for v in profile.get("future_20d_values") or [] if v is not None]
                samples_10d = [float(v) for v in profile.get("future_10d_values") or [] if v is not None]
                samples_5d = [float(v) for v in profile.get("future_5d_values") or [] if v is not None]
                return_values = [float(v) for v in profile.get("return_values") or [] if v is not None]
                sample_count = len(samples_20d)
                if sample_count <= 0:
                    continue
                avg_alpha = statistics.mean(samples_20d)
                median_alpha = statistics.median(samples_20d)
                avg_return = statistics.mean(return_values) if return_values else 0.0
                win_rate = len([value for value in samples_20d if value > 0]) / sample_count
                eligible = 1 if sample_count >= 20 else 0
                conn.execute(
                    """
                    INSERT INTO experience_patterns (
                        pattern_key, context_key, sample_count, avg_alpha, median_alpha,
                        avg_return, win_rate, future_5d_alpha, future_10d_alpha,
                        future_20d_alpha, last_seen, eligible_for_ranking, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pattern_key,
                        context_key,
                        sample_count,
                        round(avg_alpha, 6),
                        round(median_alpha, 6),
                        round(avg_return, 6),
                        round(win_rate * 100.0, 6),
                        round(statistics.mean(samples_5d), 6) if samples_5d else None,
                        round(statistics.mean(samples_10d), 6) if samples_10d else None,
                        round(statistics.mean(samples_20d), 6),
                        str(profile.get("last_seen") or ""),
                        eligible,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
        return {
            "agent": "experience_replay",
            "status": "rebuilt",
            "pattern_count": len(patterns),
            "sample_count": sum(
                int(len((v or {}).get("future_20d_values") or []))
                for v in patterns.values()
            ),
        }

    def recommend_context_adjustment(self, context: dict[str, Any]) -> dict[str, Any]:
        pattern = self._pattern_for_context(context)
        if not pattern:
            return {
                "status": "not_enough_data",
                "context_key": _context_key(context, fallback_only=False),
                "sample_count": 0,
                "confidence": 0.0,
                "score_delta": 0.0,
            }
        sample_count = int(pattern.get("sample_count") or 0)
        if sample_count <= 0:
            return {
                "status": "not_enough_data",
                "context_key": pattern.get("context_key"),
                "sample_count": 0,
                "confidence": 0.0,
                "score_delta": 0.0,
            }
        avg_alpha = _to_float(pattern.get("avg_alpha"), default=0.0)
        win_rate = _to_float(pattern.get("win_rate"), default=0.0) / 100.0
        confidence = min(1.0, sample_count / 20.0)
        score_delta = round(_experience_score_delta(avg_alpha, win_rate, confidence), 3)
        return {
            "status": "ok",
            "context_key": pattern.get("context_key"),
            "pattern_key": pattern.get("pattern_key"),
            "sample_count": sample_count,
            "avg_alpha": avg_alpha,
            "median_alpha": _to_float(pattern.get("median_alpha")),
            "win_rate": round(win_rate, 6),
            "confidence": round(confidence, 3),
            "score_delta": score_delta,
            "future_5d_alpha": _to_float(pattern.get("future_5d_alpha")),
            "future_10d_alpha": _to_float(pattern.get("future_10d_alpha")),
            "future_20d_alpha": _to_float(pattern.get("future_20d_alpha")),
            "last_seen": pattern.get("last_seen"),
            "eligible_for_ranking": bool(int(pattern.get("eligible_for_ranking") or 0)),
            "recommendation": _recommendation_signal(score_delta),
        }

    def replay_probe(
        self,
        context: dict[str, Any],
        *,
        min_sample_size: int = 5,
    ) -> dict[str, Any]:
        decision = self.recommend_context_adjustment(context)
        if decision.get("sample_count", 0) < max(1, int(min_sample_size)):
            decision["status"] = "insufficient"
            decision["score_delta"] = 0.0
            decision["recommendation"] = "insufficient_history"
        return {
            "agent": "experience_replay",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "input_context": {
                "regime": context.get("regime"),
                "rotation_alignment": context.get("rotation_alignment"),
                "extension_score": _to_float(context.get("extension_score")),
                "sector_flow": _to_float(context.get("sector_flow")),
                "relative_strength": _to_float(context.get("relative_strength")),
            },
            "decision": decision,
            "shadow": True,
            "note": "experience replay currently only influences scoring as a shadow signal.",
        }

    def _experience_row(
        self,
        *,
        ticker: str,
        opportunity: dict[str, Any],
        as_of: str,
        generated_at: str,
        regime: str,
        source: str,
        benchmark: str,
        custom_context: dict[str, Any] | None = None,
        return_pct: float | None = None,
        alpha_pct: float | None = None,
        future_5d_alpha: float | None = None,
        future_10d_alpha: float | None = None,
        future_20d_alpha: float | None = None,
    ) -> dict[str, Any] | None:
        context = custom_context or _experience_context(opportunity, regime=regime)
        if not context:
            return None
        decision = _coerce_decision(opportunity.get("decision") or "", default="observe")
        context_key = _context_key(context)
        context["context_key"] = context_key
        now = datetime.now(timezone.utc).isoformat()
        row = {
            "id": _experience_id(as_of=as_of, ticker=ticker, decision=decision, source=source),
            "timestamp": now,
            "as_of": as_of,
            "generated_at": generated_at,
            "ticker": ticker,
            "source": source,
            "benchmark": benchmark,
            "context_key": context_key,
            "regime": context["regime"],
            "rotation_alignment": 1 if context["rotation_alignment"] else 0,
            "extension_score": context["extension_score"],
            "sector_flow": context["sector_flow"],
            "relative_strength": context["relative_strength"],
            "entry_rank": _to_int(opportunity.get("entry_rank") or opportunity.get("rank")),
            "entry_score": _to_float(opportunity.get("active_ranking_score")),
            "decision": decision,
            "return_pct": _to_float(return_pct),
            "alpha_pct": _to_float(alpha_pct),
            "future_5d_alpha": _to_float(future_5d_alpha),
            "future_10d_alpha": _to_float(future_10d_alpha),
            "future_20d_alpha": _to_float(future_20d_alpha),
        }
        return row

    def _rows_for_outcome_update(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM experience_replay
                WHERE future_20d_alpha IS NULL
                ORDER BY as_of ASC, generated_at ASC
                """
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def _all_rows_with_alpha(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM experience_replay
                WHERE future_20d_alpha IS NOT NULL
                """
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def _outcome_for_row(
        self,
        row: dict[str, Any],
        *,
        benchmark: str,
    ) -> dict[str, Any] | None:
        start = _date_or_none(row.get("as_of"))
        if start is None:
            return None
        end = start + timedelta(days=max(HORIZONS) + 10)
        benchmark = str(benchmark or self.default_benchmark).upper()
        ticker_prices = _price_map(
            self.price_provider.get_price_range(row["ticker"], start.isoformat(), end.isoformat())
            if self.price_provider is not None
            else []
        )
        benchmark_prices = _price_map(
            self.price_provider.get_price_range(benchmark, start.isoformat(), end.isoformat())
            if self.price_provider is not None
            else []
        )
        _, entry = _first_price_on_or_after(ticker_prices, start)
        _, benchmark_entry = _first_price_on_or_after(benchmark_prices, start)
        if entry is None or benchmark_entry is None:
            return None
        result: dict[str, Any] = {
            "return_pct": _return_pct(entry, _first_price_on_or_after(ticker_prices, start + timedelta(days=20))[1]),
            "alpha_pct": None,
            "future_5d_alpha": None,
            "future_10d_alpha": None,
            "future_20d_alpha": None,
        }
        complete = 0
        for horizon in HORIZONS:
            _, exit_price = _first_price_on_or_after(ticker_prices, start + timedelta(days=horizon))
            _, benchmark_exit = _first_price_on_or_after(benchmark_prices, start + timedelta(days=horizon))
            if exit_price is None or benchmark_exit is None:
                continue
            ticker_return = _return_pct(entry, exit_price)
            benchmark_return = _return_pct(benchmark_entry, benchmark_exit)
            alpha = (
                None
                if ticker_return is None or benchmark_return is None
                else round(ticker_return - benchmark_return, 6)
            )
            if horizon == 5:
                result["future_5d_alpha"] = alpha
            elif horizon == 10:
                result["future_10d_alpha"] = alpha
            elif horizon == 20:
                result["future_20d_alpha"] = alpha
            if alpha is not None:
                complete += 1
        if result["future_20d_alpha"] is not None:
            result["alpha_pct"] = result["future_20d_alpha"]
        if complete:
            return result
        return None

    def _save_outcome(self, exp_id: str, outcome: dict[str, Any]) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                UPDATE experience_replay
                SET return_pct=?, alpha_pct=?, future_5d_alpha=?, future_10d_alpha=?, future_20d_alpha=?
                WHERE id=?
                """,
                [
                    outcome.get("return_pct"),
                    outcome.get("alpha_pct"),
                    outcome.get("future_5d_alpha"),
                    outcome.get("future_10d_alpha"),
                    outcome.get("future_20d_alpha"),
                    exp_id,
                ],
            )

    def _trim_buffer(self, *, conn) -> None:
        row = conn.execute("SELECT COUNT(*) AS n FROM experience_replay").fetchone()
        total = int(row[0]) if row else 0
        if total <= self.buffer_limit:
            return
        overflow = total - self.buffer_limit
        oldest = conn.execute(
            """
            SELECT id FROM experience_replay
            ORDER BY as_of ASC, generated_at ASC, timestamp ASC
            LIMIT ?
            """,
            (overflow,),
        ).fetchall()
        ids = [r[0] for r in oldest]
        if not ids:
            return
        placeholders = ", ".join("?" for _ in ids)
        conn.execute(
            f"DELETE FROM experience_replay WHERE id IN ({placeholders})",
            ids,
        )

    def _pattern_for_context(self, context: dict[str, Any]) -> dict[str, Any] | None:
        context_key = _context_key(context, fallback_only=False)
        if not context_key:
            return None
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM experience_patterns
                WHERE context_key = ?
                """,
                (context_key,),
            ).fetchone()
        return dict(row) if row else None

    def _pattern_ranked(
        self,
        *,
        min_sample_size: int,
        limit: int,
        eligible_only: bool,
        ascending: bool,
    ) -> list[dict[str, Any]]:
        limit_i = max(1, min(int(limit), 500))
        min_size = max(1, int(min_sample_size))
        clauses = ["sample_count >= ?"]
        args: list[Any] = [min_size]
        if eligible_only:
            clauses.append("eligible_for_ranking = 1")
        direction = "ASC" if ascending else "DESC"
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM experience_patterns
                WHERE {" AND ".join(clauses)}
                ORDER BY avg_alpha {direction}, sample_count DESC, pattern_key ASC
                LIMIT ?
                """,
                [*args, limit_i],
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS experience_replay (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'weekly_plan',
                    benchmark TEXT NOT NULL DEFAULT 'QQQ',
                    context_key TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    rotation_alignment INTEGER NOT NULL,
                    extension_score REAL,
                    sector_flow REAL,
                    relative_strength REAL,
                    entry_rank INTEGER,
                    entry_score REAL,
                    decision TEXT NOT NULL DEFAULT 'observe',
                    return_pct REAL,
                    alpha_pct REAL,
                    future_5d_alpha REAL,
                    future_10d_alpha REAL,
                    future_20d_alpha REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS experience_patterns (
                    pattern_key TEXT PRIMARY KEY,
                    context_key TEXT NOT NULL,
                    sample_count INTEGER NOT NULL,
                    avg_alpha REAL NOT NULL,
                    median_alpha REAL,
                    avg_return REAL NOT NULL,
                    win_rate REAL NOT NULL,
                    future_5d_alpha REAL,
                    future_10d_alpha REAL,
                    future_20d_alpha REAL,
                    last_seen TEXT,
                    eligible_for_ranking INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            columns = {
                row["name"] if hasattr(row, "keys") else row[1]
                for row in conn.execute("PRAGMA table_info(experience_patterns)").fetchall()
            }
            if "median_alpha" not in columns:
                conn.execute("ALTER TABLE experience_patterns ADD COLUMN median_alpha REAL")
            if "future_5d_alpha" not in columns:
                conn.execute("ALTER TABLE experience_patterns ADD COLUMN future_5d_alpha REAL")
            if "future_10d_alpha" not in columns:
                conn.execute("ALTER TABLE experience_patterns ADD COLUMN future_10d_alpha REAL")
            if "future_20d_alpha" not in columns:
                conn.execute("ALTER TABLE experience_patterns ADD COLUMN future_20d_alpha REAL")
            if "last_seen" not in columns:
                conn.execute("ALTER TABLE experience_patterns ADD COLUMN last_seen TEXT")
            if "eligible_for_ranking" not in columns:
                conn.execute(
                    "ALTER TABLE experience_patterns ADD COLUMN eligible_for_ranking INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_exp_replay_as_of
                ON experience_replay(as_of, generated_at, timestamp)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_exp_replay_context
                ON experience_replay(context_key, as_of)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_exp_patterns_sample
                ON experience_patterns(sample_count, avg_alpha)
                """
            )


def _experience_id(*, as_of: str, ticker: str, decision: str, source: str) -> str:
    return f"{as_of}:{ticker}:{source}:{decision}"


def _experience_context(opportunity: dict[str, Any], regime: str) -> dict[str, Any]:
    capital_flow = (
        opportunity.get("capital_flow")
        if isinstance(opportunity.get("capital_flow"), dict)
        else {}
    )
    factors = capital_flow.get("factors") if isinstance(capital_flow.get("factors"), dict) else {}
    intraday_flow = (
        opportunity.get("intraday_flow")
        if isinstance(opportunity.get("intraday_flow"), dict)
        else {}
    )
    style_rotation = (
        opportunity.get("style_rotation")
        if isinstance(opportunity.get("style_rotation"), dict)
        else {}
    )
    rotation_status = str(style_rotation.get("status") or "unknown")
    rotation_alignment = rotation_status in {"strong", "neutral", "valid"}
    extension_score = _to_float(
        intraday_flow.get("intraday_extension_risk")
        or intraday_flow.get("extension_risk")
        or capital_flow.get("extension_risk"),
        default=50.0,
    )
    sector_flow = _to_float(
        (factors.get("sector_rotation") or {}).get("score")
        or capital_flow.get("theme_rotation_score")
        or capital_flow.get("sector_rotation_score"),
        default=50.0,
    )
    relative_strength = _to_float(
        (factors.get("relative_strength") or {}).get("score")
        or capital_flow.get("relative_strength_score"),
        default=50.0,
    )
    if not regime:
        regime = "unknown"
    return {
        "regime": regime,
        "rotation_alignment": rotation_alignment,
        "extension_score": extension_score,
        "sector_flow": sector_flow,
        "relative_strength": relative_strength,
    }


def _snapshot_index(world_snapshots: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for snapshot in world_snapshots:
        date = str(snapshot.get("date") or "").strip()[:10]
        if not date:
            continue
        output[date] = snapshot
    return output


def _trade_lookup_index(
    trades: list[dict[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for trade in trades:
        row = {
            "ticker": str(trade.get("ticker") or "").upper(),
            "checkpoint_date": str(trade.get("checkpoint_date") or trade.get("entry_date") or "").strip()[:10],
            "entry_date": str(trade.get("entry_date") or "").strip()[:10],
            "return_pct": trade.get("return_pct"),
            "alpha": trade.get("alpha"),
            "alpha_pct": trade.get("alpha_pct"),
            "return": trade.get("return"),
            "entry_rank": trade.get("entry_rank"),
            "future_5d_alpha": trade.get("future_5d_alpha"),
            "future_10d_alpha": trade.get("future_10d_alpha"),
            "future_20d_alpha": trade.get("future_20d_alpha"),
        }
        date = row["checkpoint_date"] or row["entry_date"]
        if not row["ticker"] or not date:
            continue
        key = (date, row["ticker"])
        if key in records:
            continue
        records[key] = row
    return records


def _first_float(*values: Any) -> float | None:
    for value in values:
        converted = _to_float(value)
        if converted is not None:
            return converted
    return None


def _coerce_decimal_alpha(value: Any) -> float | None:
    raw = _to_float(value)
    if raw is None:
        return None
    if abs(raw) > 1.2:
        return round(raw / 100.0, 6)
    return round(raw, 6)


def _outcome_from_trade(trade: dict[str, Any] | None) -> dict[str, float | None]:
    if not trade:
        return {
            "return_pct": None,
            "alpha_pct": None,
            "future_5d_alpha": None,
            "future_10d_alpha": None,
            "future_20d_alpha": None,
        }
    alpha_raw = trade.get("alpha")
    alpha_pct_raw = trade.get("alpha_pct")
    return_pct_raw = trade.get("return_pct")
    if return_pct_raw is None:
        return_pct_raw = trade.get("return")
    future_5d_alpha = trade.get("future_5d_alpha")
    future_10d_alpha = trade.get("future_10d_alpha")
    future_20d_alpha = trade.get("future_20d_alpha")
    if alpha_pct_raw is not None and alpha_raw is None:
        alpha_raw = alpha_pct_raw
    if future_20d_alpha is None and alpha_raw is not None:
        future_20d_alpha = alpha_raw
    return {
        "return_pct": _coerce_decimal_alpha(return_pct_raw),
        "alpha_pct": _coerce_decimal_alpha(alpha_raw),
        "future_5d_alpha": _coerce_decimal_alpha(future_5d_alpha),
        "future_10d_alpha": _coerce_decimal_alpha(future_10d_alpha),
        "future_20d_alpha": _coerce_decimal_alpha(future_20d_alpha),
    }


def _scorecard_context(
    *,
    row: dict[str, Any],
    snapshot: dict[str, Any] | None,
) -> dict[str, float | str | bool] | None:
    if not isinstance(row, dict):
        return None
    regime = str(
        snapshot.get("market_regime")
        if isinstance(snapshot, dict)
        else row.get("market_regime")
        or "unknown"
    )
    regime = _normalize_regime(regime)
    rotation = row.get("rotation_alignment") if isinstance(row.get("rotation_alignment"), dict) else {}
    rotation_state = str(rotation.get("state") or rotation.get("status") or "").strip().lower()
    rotation_score = _to_float(rotation.get("score") or row.get("rotation_alignment_score"))
    if rotation_state in {"strong", "valid", "leading", "bullish"}:
        rotation_alignment = True
    elif rotation_state in {"weak", "mismatch", "defensive", "avoid", "neutral"}:
        rotation_alignment = False
    else:
        rotation_alignment = bool((rotation_score or 0.0) >= 55.0)

    agent_replay = row.get("agent_replay") if isinstance(row.get("agent_replay"), dict) else {}
    capital_flow = agent_replay.get("capital_flow") if isinstance(agent_replay.get("capital_flow"), dict) else {}
    flow_factors = {}
    if isinstance(capital_flow.get("factors"), dict):
        flow_factors = capital_flow.get("factors")
    elif isinstance(agent_replay.get("factors"), dict):
        flow_factors = agent_replay.get("factors")
    else:
        flow_factors = {}
    extension_score = _to_float(row.get("extension_score"), default=50.0)
    if extension_score is None:
        extension_score = 50.0
    sector_flow = _to_float(
        row.get("sector_rotation_score")
        or row.get("theme_rotation_score")
        or rotation.get("score")
        or (rotation.get("rotation_score") if isinstance(rotation, dict) else None)
        or _to_float(capital_flow.get("theme_rotation_score"))
        or _to_float((flow_factors.get("sector_rotation") or {}).get("score"))
        or _to_float((flow_factors.get("sector_rotation_score") or {}).get("score"))
        or 50.0,
        default=50.0,
    )
    relative_strength = _to_float(
        row.get("relative_strength_score")
        or _to_float(capital_flow.get("relative_strength_score"))
        or _to_float((flow_factors.get("relative_strength") or {}).get("score"))
        or 50.0,
        default=50.0,
    )
    return {
        "regime": regime,
        "rotation_alignment": rotation_alignment,
        "extension_score": extension_score,
        "sector_flow": sector_flow,
        "relative_strength": relative_strength,
    }


def _context_key(context: dict[str, Any], *, fallback_only: bool = True) -> str:
    regime = str(_norm(context.get("regime")) or "unknown")
    rotation = "RotationAlignment" if bool(context.get("rotation_alignment")) else "RotationMismatch"
    extension_score = _to_float(context.get("extension_score"), default=50.0)
    sector_flow = _to_float(context.get("sector_flow"), default=50.0)
    rs_score = _to_float(context.get("relative_strength"), default=50.0)
    ext_bucket = _bucket(extension_score, thresholds=(40.0, 70.0), labels=("Low", "Medium", "High"))
    sector_bucket = _bucket(sector_flow, thresholds=(35.0, 65.0), labels=("Low", "Medium", "High"))
    rs_bucket = _bucket(rs_score, thresholds=(40.0, 60.0), labels=("Weak", "Mixed", "Strong"))
    if not regime and fallback_only:
        return ""
    return f"{regime}|{rotation}|{ext_bucket}|{sector_bucket}|{rs_bucket}"


def _pattern_key_from_context_key(context_key: str) -> str:
    parts = [
        str(part).strip().lower().replace(" ", "")
        for part in str(context_key or "").split("|")
        if str(part).strip()
    ]
    return "_".join(parts)


def _coerce_decision(value: Any, *, default: str = "observe") -> str:
    if not value:
        return default
    text = str(value).strip().lower().replace("_", " ")
    if "buy" in text:
        return "buy"
    if "avoid" in text:
        return "avoid"
    if "wait" in text or "validate" in text:
        return "wait"
    return default


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float(value: Any, *, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _norm(value: Any) -> str:
    return str(value or "").strip()


def _date_or_none(value: Any) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None


def _bucket(value: float, *, thresholds: tuple[float, float], labels: tuple[str, str, str]) -> str:
    low, high = thresholds
    if value >= high:
        return labels[2]
    if value >= low:
        return labels[1]
    return labels[0]


def _price_map(rows: list[dict[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in rows:
        row_date = str(row.get("date") or row.get("as_of") or "")
        if not row_date:
            continue
        close = _to_float(row.get("close"))
        if close is None:
            continue
        out[row_date[:10]] = close
    return out


def _first_price_on_or_after(prices: dict[str, float], target_day: date) -> tuple[str | None, float | None]:
    target = target_day.isoformat()
    for day in sorted(prices.keys()):
        if day >= target:
            return day, prices[day]
    return None, None


def _return_pct(entry: float | None, exit_price: float | None) -> float | None:
    if entry is None or exit_price is None or entry <= 0:
        return None
    return round((exit_price / entry) - 1.0, 6)


def _experience_score_delta(avg_alpha: float, win_rate: float, confidence: float) -> float:
    raw = (avg_alpha * 100.0) + ((win_rate - 0.5) * 20.0)
    raw = max(-2.5, min(2.5, raw))
    return raw * confidence


def _recommendation_signal(delta: float) -> str:
    if delta >= 1.0:
        return "boost_shadow_ranking"
    if delta <= -1.0:
        return "deprioritize_shadow"
    return "neutral_shadow"


def _normalize_regime(value: Any) -> str:
    text = str(value or "").lower()
    if text in {
        "defensive",
        "riskoff",
        "risk_off",
        "risk-off",
        "risk off",
        "cautious",
    }:
        return "RiskOff"
    if text in {"riskon", "risk_on", "risk-on", "risk on", "aggressive", "growth"}:
        return "RiskOn"
    return "Unknown"
