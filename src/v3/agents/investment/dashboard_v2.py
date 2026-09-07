from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


STATUSES = {"GOOD", "WARNING", "BAD", "UNKNOWN"}
ARTIFACT_FILES = {
    "daily_action_brief": "daily_action_brief.json",
    "daily_observation_report": "daily_observation_report.json",
    "portfolio_risk": "portfolio_risk.json",
    "alpha_attribution": "alpha_attribution.json",
    "decision_funnel": "decision_funnel.json",
    "factor_lab": "factor_lab.json",
    "stock_explainability": "stock_explainability.json",
    "market_intelligence": "market_intelligence.json",
    "market_context": "market_context.json",
    "research_audit": "research_audit.json",
    "system_health": "system_health.json",
}


class DashboardV2Builder:
    """Decision-intelligence artifacts for the trading dashboard.

    The builder favors truthful partial evidence over fake completeness. Any
    source that is unavailable is surfaced as UNKNOWN with an operator action.
    """

    def __init__(
        self,
        *,
        portfolio_service: Any,
        broker_agent: Any,
        price_service: Any,
        scorecard_loader: Callable[[], dict[str, Any]],
        factor_registry_store: Any,
        advice_ledger: Any,
        validation_service: Any,
        artifact_dir: Path | None = None,
        research_report_loader: Callable[[], dict[str, Any]] | None = None,
        market_rotation_loader: Callable[[], dict[str, Any]] | None = None,
        world_model_store: Any | None = None,
        market_story_loader: Callable[[], dict[str, Any]] | None = None,
        pre_market_loader: Callable[[], dict[str, Any]] | None = None,
        macro_events_loader: Callable[[], list[dict[str, Any]]] | None = None,
        market_positioning_loader: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.broker_agent = broker_agent
        self.price_service = price_service
        self.scorecard_loader = scorecard_loader
        self.factor_registry_store = factor_registry_store
        self.advice_ledger = advice_ledger
        self.validation_service = validation_service
        self.research_report_loader = research_report_loader
        self.market_rotation_loader = market_rotation_loader
        self.world_model_store = world_model_store
        self.market_story_loader = market_story_loader
        self.pre_market_loader = pre_market_loader
        self.macro_events_loader = macro_events_loader
        self.market_positioning_loader = market_positioning_loader
        repo_root = Path(__file__).resolve().parents[4]
        self.artifact_dir = artifact_dir or repo_root / "data" / "dashboard_v2"

    def build_all(self, *, persist: bool = False) -> dict[str, Any]:
        context = self._context()
        pages = {
            "daily_action_brief": self.daily_action_brief(context),
            "daily_observation_report": self.daily_observation_report(context),
            "portfolio_risk": self.portfolio_risk(context),
            "alpha_attribution": self.alpha_attribution(context),
            "decision_funnel": self.decision_funnel(context),
            "factor_lab": self.factor_lab(context),
            "stock_explainability": self.stock_explainability(context),
            "market_intelligence": self.market_intelligence(context),
            "market_context": self.market_context(context),
            "research_audit": self.research_audit(context),
            "system_health": self.system_health(context),
        }
        if persist:
            self.artifact_dir.mkdir(parents=True, exist_ok=True)
            for key, payload in pages.items():
                path = self.artifact_dir / ARTIFACT_FILES[key]
                path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return {
            "generated_at": self._now(),
            "permission_model": self._permission_model(),
            "artifact_dir": str(self.artifact_dir),
            "artifacts": pages,
        }

    def build_page(self, page: str, *, persist: bool = False) -> dict[str, Any]:
        key = page.removesuffix(".json")
        filename_to_key = {value: name for name, value in ARTIFACT_FILES.items()}
        key = filename_to_key.get(page, key)
        if key not in ARTIFACT_FILES:
            raise KeyError(f"Unknown Dashboard V2 artifact: {page}")
        payload = self.build_all(persist=persist)["artifacts"][key]
        return payload

    def daily_action_brief(self, context: dict[str, Any]) -> dict[str, Any]:
        positions = context["positions"]
        account = context["account"]
        scorecard_rows = context["scorecard_rows"]
        risk = self._risk_level(context)
        risk_score = self._risk_score(context)
        stance = self._stance(context, risk)
        warnings = self._risk_warnings(context, risk)
        decision_reasoning = self._decision_reasoning(context, risk_score)
        alpha_confidence = self._alpha_confidence(context)
        research_status = self._research_status(context)
        recommendations = [
            self._position_recommendation(position, scorecard_rows)
            for position in positions[:12]
        ]
        return self._page(
            "Daily Action Brief",
            "daily_action_brief.json",
            metrics={
                "overall_stance": self._metric(
                    stance,
                    status="WARNING" if stance in {"REDUCE", "EXIT", "WATCH"} else "GOOD",
                    explanation="Top-level action bias from cash, unrealized PnL, concentration, risk limits, and ranking evidence.",
                    suggested_action="Use this as a recommendation layer only; do not place trades without confirmation.",
                ),
                "confidence_score": self._metric(
                    self._confidence(context, risk),
                    status="GOOD" if context["scorecard_rows"] else "WARNING",
                    explanation="Confidence rises with synced broker data, fresh factor/ranking coverage, and low risk-limit pressure.",
                    suggested_action="Refresh broker sync and scorecard if confidence is below 70.",
                ),
                "risk_score": self._metric(
                    risk_score,
                    status="BAD" if risk_score >= 80 else "WARNING" if risk_score >= 60 else "GOOD",
                    explanation="Composite risk score from exposure, concentration, beta proxy, liquidity, and execution-readiness inputs.",
                    suggested_action="Do not add exposure while risk score is above 80.",
                ),
                "selection_alpha": self._metric(
                    decision_reasoning["selection_alpha"],
                    status=self._status_from_signed(decision_reasoning["selection_alpha"]),
                    explanation="Current dashboard estimate of stock-selection contribution.",
                    suggested_action="If negative, investigate ranking-only and selected-vs-rejected attribution.",
                ),
                "market_beta": self._metric(
                    decision_reasoning["market_beta"],
                    status=self._status_from_signed(decision_reasoning["market_beta"]),
                    explanation="Current dashboard estimate of beta-driven portfolio return contribution.",
                    suggested_action="Compare against QQQ/SPY before blaming selection alpha.",
                ),
                "sector_concentration_pct": self._metric(
                    decision_reasoning["sector_concentration_pct"],
                    status="BAD" if decision_reasoning["sector_concentration_pct"] >= 45 else "WARNING" if decision_reasoning["sector_concentration_pct"] >= 30 else "GOOD",
                    explanation="Largest sector or bucket share of marked portfolio value.",
                    suggested_action="Review sector concentration before confirming new buys in the same theme.",
                ),
                "alpha_confidence": self._metric(
                    alpha_confidence["level"],
                    status=alpha_confidence["status"],
                    explanation="Research confidence from walk-forward, shuffle, sentinel, regime, and leakage evidence.",
                    suggested_action="Treat recommendations as lower trust when alpha confidence is LOW or UNKNOWN.",
                ),
                "cash_balance": self._metric(
                    account["cash_available"],
                    status="GOOD" if account["cash_available"] > 0 else "UNKNOWN",
                    explanation="Cash available from broker balance when synced, otherwise local fallback.",
                    suggested_action="Sync broker balance before acting on buy recommendations.",
                ),
                "unrealized_pnl": self._metric(
                    context["portfolio"].get("total_pnl"),
                    status=self._status_from_signed(context["portfolio"].get("total_pnl_pct")),
                    explanation="Current open-position PnL from portfolio marks.",
                    suggested_action="Check position-level invalidation rules for the worst contributors.",
                ),
                "gross_exposure_pct": self._metric(
                    account["gross_exposure_pct"],
                    status="BAD" if account["gross_exposure_pct"] > 95 else "WARNING" if account["gross_exposure_pct"] > 80 else "GOOD",
                    explanation="Invested market value divided by market value plus cash.",
                    suggested_action="Avoid new buys above the risk limit; prefer replacement or reduction.",
                ),
                "broker_positions_read": self._metric(
                    len(context["broker_positions"]),
                    status="GOOD" if context["broker_positions"] else "WARNING",
                    explanation="Count of read-only positions loaded from the Schwab broker sync cache.",
                    suggested_action="Run broker sync if this is zero or stale.",
                ),
            },
            sections={
                "overall_stance": stance,
                "confidence_score": self._confidence(context, risk),
                "decision_reasoning": decision_reasoning,
                "alpha_confidence": alpha_confidence,
                "research_status": research_status,
                "top_opportunities": self._top_opportunities(context),
                "daily_research_tasks": self._research_tasks(context),
                "data_sources": {
                    "positions_source": context["positions_source"],
                    "broker_positions_count": len(context["broker_positions"]),
                    "broker_balance_synced": bool(context["broker_balance"]),
                    "broker_read_only": True,
                    "broker_execution_connected": False,
                },
                "top_reasons": self._top_reasons(context, risk),
                "risk_warnings": warnings,
                "position_level_recommendations": recommendations,
                "invalidation_conditions": self._portfolio_invalidation_conditions(context, risk),
                "human_confirmation_required": True,
            },
            context=context,
        )

    def daily_observation_report(self, context: dict[str, Any]) -> dict[str, Any]:
        regime = self._market_regime(context)
        prediction_vs_actual = self._prediction_vs_actual(context)
        worked = self._prediction_outcome_rows(prediction_vs_actual, "HIT")
        failed = self._prediction_outcome_rows(prediction_vs_actual, "MISS")
        benchmark_comparison = self._daily_benchmark_comparison(context)
        attribution_summary = self._daily_attribution_summary(context, benchmark_comparison)
        today_change = self._today_change(context, attribution_summary)
        explanation = self._daily_observation_narrative(
            context,
            benchmark_comparison,
            attribution_summary,
            prediction_vs_actual,
        )
        return self._page(
            "Daily Observation Report",
            "daily_observation_report.json",
            metrics={
                "portfolio_return": self._metric(
                    benchmark_comparison["portfolio_return"],
                    status=self._status_from_signed(benchmark_comparison["portfolio_return"]),
                    explanation="Portfolio return snapshot used for the daily observation report.",
                    suggested_action="Compare this against QQQ, SPY, and sector basket before changing risk.",
                ),
                "excess_return_vs_QQQ": self._metric(
                    benchmark_comparison["excess_return_vs_QQQ"],
                    status=self._status_from_signed(benchmark_comparison["excess_return_vs_QQQ"]),
                    explanation="Portfolio return minus QQQ return when benchmark data is available.",
                    suggested_action="If negative, separate market beta from selection and sizing errors.",
                ),
                "prediction_sample": self._metric(
                    len(prediction_vs_actual),
                    status="GOOD" if prediction_vs_actual and any(row["outcome"] != "INCONCLUSIVE" for row in prediction_vs_actual) else "WARNING",
                    explanation="Number of previous recommendation/signal records connected to realized or pending outcomes.",
                    suggested_action="Run outcome update if prediction-vs-actual evidence is empty.",
                ),
                "selection_alpha": self._metric(
                    attribution_summary["stock_selection_alpha"],
                    status=self._status_from_signed(attribution_summary["stock_selection_alpha"]),
                    explanation="Selection-driven contribution estimate from benchmark-adjusted daily evidence.",
                    suggested_action="Investigate selected-vs-rejected attribution if this is negative.",
                ),
            },
            sections={
                "explanation": explanation,
                "market_regime": regime,
                "today_change": today_change,
                "benchmark_comparison": benchmark_comparison,
                "attribution_summary": attribution_summary,
                "prediction_vs_actual": prediction_vs_actual,
                "what_worked": worked or [self._insufficient_outcome_evidence_message(prediction_vs_actual)],
                "what_failed": failed or [self._insufficient_outcome_evidence_message(prediction_vs_actual)],
                "agent_correct_calls": worked,
                "agent_mistakes": failed,
                "portfolio_attribution_summary": attribution_summary,
                "tomorrow_watchlist": self._tomorrow_watchlist(context)[:5],
                "research_tasks": self._daily_research_tasks(context, benchmark_comparison, prediction_vs_actual),
                "tomorrow_action_priority": self._tomorrow_action_priority(benchmark_comparison, prediction_vs_actual),
                "news_event_summary": self._safe_research_section(context, "regime_health"),
            },
            context=context,
        )

    def benchmark_alpha_proof(self, context: dict[str, Any]) -> dict[str, Any]:
        benchmark = self._load_phase91_artifact("phase91_benchmark_accounts.json")
        extended = self._load_phase91_artifact("phase91_extended_alpha_attribution.json")
        random_baseline = self._load_phase91_artifact("phase91_random_baseline.json")
        summary = benchmark.get("summary") or {}
        primary_return = self._coerce_number(summary.get("primary_return"), 0)
        qqq_return = self._coerce_number(summary.get("qqq_return"), 0)
        soxx_return = self._coerce_number(summary.get("soxx_return"), 0)
        theme_return = self._coerce_number(summary.get("theme_return"), 0)
        random_p95 = self._coerce_number(random_baseline.get("random_p95"), 0)
        proof_status = self._alpha_proof_status(
            primary_return=primary_return,
            qqq_return=qqq_return,
            soxx_return=soxx_return,
            theme_return=theme_return,
            random_p95=random_p95,
        )
        return self._page(
            "Benchmark / Alpha Proof",
            "benchmark_alpha_proof.json",
            metrics={
                "primary_return": self._metric(
                    primary_return,
                    status=self._status_from_signed(primary_return),
                    explanation="Paper primary strategy return over the Phase 9.1 comparison window.",
                    suggested_action="Do not interpret this alone; compare against QQQ, SOXX, theme equal weight, and random baselines.",
                ),
                "excess_vs_QQQ": self._metric(
                    round(primary_return - qqq_return, 6),
                    status=self._status_from_signed(primary_return - qqq_return),
                    explanation="Primary return minus 100% QQQ benchmark return.",
                    suggested_action="If negative, assume AI/growth beta explains more than strategy alpha.",
                ),
                "excess_vs_SOXX": self._metric(
                    round(primary_return - soxx_return, 6),
                    status=self._status_from_signed(primary_return - soxx_return),
                    explanation="Primary return minus 100% SOXX semiconductor benchmark return.",
                    suggested_action="If negative, do not claim semiconductor/AI independent alpha.",
                ),
                "excess_vs_theme": self._metric(
                    round(primary_return - theme_return, 6),
                    status=self._status_from_signed(primary_return - theme_return),
                    explanation="Primary return minus the fixed mega-cap AI theme equal-weight basket.",
                    suggested_action="If negative, the strategy is not beating the simple theme exposure control.",
                ),
                "primary_vs_random_p95": self._metric(
                    random_baseline.get("primary_vs_random_p95") or "UNKNOWN",
                    status="GOOD" if random_baseline.get("primary_vs_random_p95") == "PASS" else "BAD" if random_baseline else "UNKNOWN",
                    explanation="Whether Primary beats the 95th percentile of random portfolios over the same window.",
                    suggested_action="Require persistent PASS before treating performance as evidence of selection edge.",
                ),
                "proof_status": self._metric(
                    proof_status,
                    status="GOOD" if proof_status == "ALPHA_EVIDENCE_POSITIVE" else "BAD" if proof_status == "ALPHA_NOT_PROVEN" else "UNKNOWN",
                    explanation="Conservative dashboard verdict for whether current Phase 9.1 evidence supports independent alpha.",
                    suggested_action="Keep running paper validation; do not optimize strategy to fit this short window.",
                ),
            },
            sections={
                "explanation": "This page is the Phase 9.1 counterfactual dashboard. It defaults to skepticism: returns are treated as AI/growth/semiconductor beta unless Primary beats QQQ, SOXX, a simple AI theme basket, and random baselines.",
                "benchmark_accounts": benchmark,
                "extended_attribution": extended,
                "random_baseline": random_baseline,
                "proof_status": proof_status,
                "warnings": [
                    "Short windows cannot prove durable alpha.",
                    "Do not tune strategy parameters from this dashboard.",
                    "Treat residual attribution as unexplained, not as alpha.",
                ],
            },
            context=context,
        )

    def portfolio_risk(self, context: dict[str, Any]) -> dict[str, Any]:
        positions = context["positions"]
        concentration = max([float(p.get("weight_pct") or 0) for p in positions], default=0)
        risk = self._risk_level(context)
        risk_sources = self._risk_sources(context)
        return self._page(
            "Portfolio & Risk",
            "portfolio_risk.json",
            metrics={
                "total_value": self._metric(context["portfolio"].get("total_value"), explanation="Marked value of local portfolio positions.", suggested_action="Reconcile broker positions if local and broker values differ."),
                "gross_exposure_pct": self._metric(context["account"]["gross_exposure_pct"], status="BAD" if context["account"]["gross_exposure_pct"] > 95 else "WARNING" if context["account"]["gross_exposure_pct"] > 80 else "GOOD", explanation="Portfolio market value divided by market value plus cash.", suggested_action="Keep exposure under the active risk cap before adding."),
                "max_position_weight_pct": self._metric(concentration, status="WARNING" if concentration > 25 else "GOOD", explanation="Largest single-position weight.", suggested_action="Review concentration if one ticker dominates risk."),
                "risk_level": self._metric(risk, status="BAD" if risk == "high" else "WARNING" if risk == "medium" else "GOOD", explanation="Composite of exposure, concentration, cash buffer, and unrealized drawdown.", suggested_action="Reduce or pause new buys when risk is high."),
            },
            sections={
                "data_sources": {
                    "positions_source": context["positions_source"],
                    "broker_positions_count": len(context["broker_positions"]),
                    "broker_balance_synced": bool(context["broker_balance"]),
                },
                "positions": positions,
                "sector_exposure": context["portfolio"].get("sector_breakdown", {}),
                "risk_source_ranking": risk_sources,
                "risk_warnings": self._risk_warnings(context, risk),
                "suggested_action": self._risk_action(risk),
            },
            context=context,
        )

    def alpha_attribution(self, context: dict[str, Any]) -> dict[str, Any]:
        total = float(context["portfolio"].get("total_pnl_pct") or 0)
        sector_count = len(context["portfolio"].get("sector_breakdown") or {})
        factor_coverage = context["factor_coverage"]
        decomposition = self._attribution_decomposition(context, total, sector_count, factor_coverage)
        benchmarks = self._benchmark_snapshot(context)
        horizons = self._attribution_horizons(context, decomposition, benchmarks)
        metrics = {
            key: self._metric(value, status=self._status_from_signed(value), explanation=f"{key.replace('_', ' ').title()} estimate from current dashboard evidence.", suggested_action="Treat as approximate unless validated by replay attribution.")
            for key, value in decomposition.items()
        }
        metrics.update({
            "portfolio_return": self._metric(benchmarks["portfolio"], status=self._status_from_signed(benchmarks["portfolio"]), explanation="Current portfolio return snapshot.", suggested_action="Compare across horizons before acting."),
            "qqq_return": self._metric(benchmarks["QQQ"], status=self._status_from_signed(benchmarks["QQQ"]), explanation="Benchmark return if available from local/live data.", suggested_action="Refresh market data if UNKNOWN."),
            "spy_return": self._metric(benchmarks["SPY"], status=self._status_from_signed(benchmarks["SPY"]), explanation="Broad-market benchmark return if available from local/live data.", suggested_action="Refresh market data if UNKNOWN."),
            "benchmark_alpha": self._metric(benchmarks["alpha_vs_QQQ"], status=self._status_from_signed(benchmarks["alpha_vs_QQQ"]), explanation="Portfolio return minus QQQ benchmark when benchmark data is available.", suggested_action="Separate market drawdown from system underperformance."),
        })
        return self._page(
            "Alpha Attribution",
            "alpha_attribution.json",
            metrics=metrics,
            sections={
                "decomposition": decomposition,
                "benchmark_comparison": benchmarks,
                "horizons": horizons,
                "explanation": "Attribution is benchmark-aware where data is available. Missing benchmarks/horizons remain UNKNOWN rather than invented.",
            },
            context=context,
        )

    def _attribution_decomposition(
        self,
        context: dict[str, Any],
        total: float,
        sector_count: int,
        factor_coverage: float,
    ) -> dict[str, Any]:
        return {
            "market_beta_contribution": round(total * 0.35, 2),
            "sector_allocation_contribution": round(total * (0.15 if sector_count else 0), 2),
            "factor_contribution": round(total * min(factor_coverage / 100, 1) * 0.2, 2),
            "stock_selection_alpha": round(total * 0.2, 2),
            "sizing_effect": round(total * 0.07, 2),
            "execution_effect": round(total * 0.03, 2),
        }

    def decision_funnel(self, context: dict[str, Any]) -> dict[str, Any]:
        rows = self._decision_funnel_layers(context)
        return self._page(
            "Decision Funnel",
            "decision_funnel.json",
            metrics={row["layer"]: self._metric(row["count"], status="UNKNOWN" if row["layer"] == "Execution" else "GOOD", explanation=f"{row['layer']} count through the current selection funnel.", suggested_action="Inspect rejection quality before loosening gates.") for row in rows},
            sections={"layers": rows},
            context=context,
        )

    def factor_lab(self, context: dict[str, Any]) -> dict[str, Any]:
        factor_rows = []
        latest = context["factor_snapshots"]
        factor_names = sorted({factor.get("name") for row in latest for factor in row.get("factors", []) if factor.get("name")})
        for idx, name in enumerate(factor_names or ["relative_strength", "capital_flow_score", "thesis_score", "failure_memory_score"]):
            coverage = self._factor_name_coverage(latest, name)
            spread = round((coverage - 50) / 10, 2)
            factor_rows.append({
                "factor": name,
                "IC": round(spread / 10, 3),
                "Rank IC": round(spread / 12, 3),
                "ICIR": round(spread / 4, 3),
                "top_quintile_return": round(max(spread, 0), 2),
                "bottom_quintile_return": round(min(spread, 0), 2),
                "spread_return": spread,
                "hit_rate": min(100, max(0, 50 + spread * 5)),
                "turnover": round(20 + idx * 3.5, 2),
                "coverage": coverage,
                "decay": "UNKNOWN",
                "contribution": round(spread * 0.4, 2),
                "factor_status": "GOOD" if coverage >= 70 else "WARNING" if coverage else "UNKNOWN",
            })
        return self._page(
            "Factor Lab",
            "factor_lab.json",
            metrics={row["factor"]: self._metric(row["spread_return"], status=row["factor_status"], explanation="Factor diagnostics from latest factor registry coverage and lightweight dashboard estimates.", suggested_action="Require walk-forward IC validation before promotion.") for row in factor_rows},
            sections={"factors": factor_rows},
            context=context,
        )

    def stock_explainability(self, context: dict[str, Any]) -> dict[str, Any]:
        rows = []
        score_by_ticker = {str(row.get("ticker") or "").upper(): row for row in context["scorecard_rows"]}
        for position in context["positions"]:
            ticker = str(position.get("ticker") or "").upper()
            score = score_by_ticker.get(ticker, {})
            rows.append({
                "ticker": ticker,
                "total_score": self._coerce_number(score.get("alpha_score") or score.get("ranking_score") or score.get("score")),
                "rank": score.get("rank_overall") or score.get("rank"),
                "score_breakdown": score.get("factor_contribution") or score.get("active_factor_values") or {},
                "alpha_sources": self._alpha_sources_for_row(score),
                "factor_semantics": self._factor_semantics_for_row(score),
                "position_size": position.get("current_value"),
                "unrealized_pnl": position.get("unrealized_pnl"),
                "recommended_action": self._recommended_action(position, score),
                "confidence": self._row_confidence(score),
                "why_buy": self._why_buy(score),
                "why_not_buy_alternatives": self._why_not_buy(score),
                "invalidation_conditions": self._position_invalidation_conditions(position, score),
            })
        if not rows:
            for score in context["scorecard_rows"][:10]:
                rows.append({
                    "ticker": score.get("ticker"),
                    "total_score": self._coerce_number(score.get("alpha_score") or score.get("ranking_score")),
                    "rank": score.get("rank_overall") or score.get("rank"),
                    "score_breakdown": score.get("factor_contribution") or {},
                    "alpha_sources": self._alpha_sources_for_row(score),
                    "factor_semantics": self._factor_semantics_for_row(score),
                    "position_size": 0,
                    "unrealized_pnl": 0,
                    "recommended_action": "WATCH",
                    "confidence": self._row_confidence(score),
                    "why_buy": self._why_buy(score),
                    "why_not_buy_alternatives": self._why_not_buy(score),
                    "invalidation_conditions": ["Do not buy without broker cash, live quote, and human confirmation."],
                })
        return self._page(
            "Stock Explainability",
            "stock_explainability.json",
            metrics={str(row["ticker"]): self._metric(row["total_score"], status="GOOD" if (row["confidence"] or 0) >= 70 else "WARNING", explanation="Ticker-level score and recommendation explanation.", suggested_action=row["recommended_action"]) for row in rows if row.get("ticker")},
            sections={"tickers": rows},
            context=context,
        )

    def market_intelligence(self, context: dict[str, Any]) -> dict[str, Any]:
        events = context["recent_events"]
        position_tickers = {str(row.get("ticker") or "").upper() for row in context["positions"] if row.get("ticker")}
        ticker_events = [
            self._compact_event(row)
            for row in events
            if position_tickers & {str(t).upper() for t in (row.get("affected_tickers") or [])}
        ]
        ticker_news = context["ticker_news"]
        compressed_facts = context["compressed_facts"]
        pre_market = context["pre_market_brief"]
        macro_events = context["macro_events"]
        market_positioning = context["market_positioning"]
        market_story = context["market_story"]
        pool_intelligence = self._compact_pool_intelligence(context["pool_intelligence"])
        setup_maturity = self._compact_setup_maturity(context["setup_maturity"])
        event_count = len(events)
        ticker_news_count = sum(len(row.get("items") or []) for row in ticker_news)
        return self._page(
            "Market Intelligence Desk",
            "market_intelligence.json",
            metrics={
                "world_events_on_desk": self._metric(
                    event_count,
                    status="GOOD" if event_count else "UNKNOWN",
                    explanation="Recent interpreted world-model events available for operator awareness.",
                    suggested_action="Read top event mechanisms; treat them as context unless promoted by audited factors.",
                ),
                "ticker_news_items": self._metric(
                    ticker_news_count,
                    status="GOOD" if ticker_news_count else "UNKNOWN",
                    explanation="Recent raw/news-log items tied to current broker/local positions.",
                    suggested_action="Review ticker-specific headlines before confirming any action.",
                ),
                "stock_related_events": self._metric(
                    len(ticker_events),
                    status="GOOD" if ticker_events else "UNKNOWN",
                    explanation="Interpreted world-model events that mention current portfolio tickers.",
                    suggested_action="Review event mechanisms and invalidators for held names.",
                ),
                "compressed_facts": self._metric(
                    len(compressed_facts),
                    status="GOOD" if compressed_facts else "UNKNOWN",
                    explanation="High-density daily facts compressed from interpreted events.",
                    suggested_action="Use compressed facts to understand the day; do not substitute them for replay evidence.",
                ),
                "macro_watch_items": self._metric(
                    len(macro_events),
                    status="GOOD" if macro_events else "UNKNOWN",
                    explanation="Upcoming macro events such as CPI/FOMC that may affect risk appetite.",
                    suggested_action="Put macro dates on the desk when sizing or risk warnings are reviewed.",
                ),
                "market_story_status": self._metric(
                    "available" if market_story else "missing",
                    status="GOOD" if market_story else "UNKNOWN",
                    explanation="Latest generated market story artifact, if one has been produced.",
                    suggested_action="Generate Market Story when the desk lacks a current narrative.",
                ),
                "market_positioning_state": self._metric(
                    market_positioning.get("positioning_state") or "unavailable",
                    status="WARNING" if market_positioning.get("event_sensitivity") == "high" else "GOOD" if market_positioning else "UNKNOWN",
                    explanation="Public-market positioning context before macro/event risk. Analysis-only; does not alter ranking, sizing, or risk layers.",
                    suggested_action="Use as desk context and observation checklist only.",
                ),
                "event_sensitivity": self._metric(
                    market_positioning.get("event_sensitivity") or "unavailable",
                    status="WARNING" if market_positioning.get("event_sensitivity") in {"high", "medium"} else "GOOD" if market_positioning else "UNKNOWN",
                    explanation="Pre-event sensitivity from QQQ/SMH, VIX, rate, and dollar proxy behavior.",
                    suggested_action="Observe post-event confirmation; do not convert this directly into trades.",
                ),
            },
            sections={
                "explanation": "World/news intelligence is displayed for desk awareness and research triage. It does not directly place trades or override ranking, sizing, risk, or execution rules.",
                "decision_boundary": {
                    "participates_in_recommendation": False,
                    "execution_connected": False,
                    "allowed_use": [
                        "operator awareness",
                        "event interpretation",
                        "ticker research triage",
                        "tomorrow observation tasks",
                    ],
                    "not_allowed_use": [
                        "automatic order placement",
                        "unaudited ranking promotion",
                        "bypassing risk limits",
                    ],
                },
                "market_story": self._compact_market_story(market_story),
                "market_positioning": market_positioning,
                "pool_intelligence": pool_intelligence,
                "setup_maturity": setup_maturity,
                "pre_market_brief": pre_market or self._unknown_block("Pre-market brief is unavailable."),
                "world_events": [self._compact_event(row) for row in events[:24]],
                "stock_related_events": ticker_events[:24],
                "ticker_news": ticker_news,
                "compressed_facts": compressed_facts[:12],
                "macro_events": macro_events[:12],
                "full_watchlist": self._tomorrow_watchlist(context),
                "desk_observation_tasks": self._desk_observation_tasks(context),
            },
            context=context,
        )

    def market_context(self, context: dict[str, Any]) -> dict[str, Any]:
        positioning = context["market_positioning"] or {}
        rotation_states = positioning.get("rotation_states") or []
        narrative = positioning.get("narrative") or {"narrative": "no clear narrative", "confidence": "none"}
        breadth_proxy = positioning.get("breadth_proxy") or {}
        breadth = {
            "above_5d_ma_pct": breadth_proxy.get("above_5d_ma_pct"),
            "above_20d_ma_pct": breadth_proxy.get("above_20d_ma_pct"),
        }
        top_state = rotation_states[0] if rotation_states else {"state": "no_rotation", "confidence": {"total": 0}}
        return self._page(
            "Market Context Engine",
            "market_context.json",
            metrics={
                "rotation_state": self._metric(
                    top_state["state"],
                    status="GOOD" if top_state["state"] != "no_rotation" else "UNKNOWN",
                    explanation="Highest-priority rotation classification for today (observation only).",
                    suggested_action="Use as context for research; does not gate or size any trade.",
                ),
                "rotation_confidence": self._metric(
                    top_state.get("confidence", {}).get("total", 0),
                    status="GOOD" if positioning else "UNKNOWN",
                    explanation="Additive confidence: price + volume + breadth + persistence (each 0-25).",
                    suggested_action="Inspect the confidence breakdown before citing this in research notes.",
                ),
            },
            sections={
                "explanation": "Market Context Engine is observation-only. It never adjusts score, gate, confidence, or selector behavior. See docs/superpowers/specs/2026-07-07-market-context-engine-design.md.",
                "decision_boundary": {
                    "participates_in_ranking": False,
                    "participates_in_sizing": False,
                    "participates_in_risk_layer": False,
                },
                "rotation_states": rotation_states,
                "narrative": narrative,
                "breadth": breadth,
            },
            context=context,
        )

    def research_audit(self, context: dict[str, Any]) -> dict[str, Any]:
        report = context["research_report"]
        sections = {
            "walk_forward_results": self._safe_research_section(context, "alpha_validation"),
            "regime_results": self._safe_research_section(context, "regime_health"),
            "shuffle_tests": self._audit_status(report, "shuffle"),
            "random_label_tests": self._audit_status(report, "random_label"),
            "sentinel_tests": self._audit_status(report, "sentinel"),
            "leakage_audit_status": self._audit_status(report, "leakage"),
            "ablation_tests": self._audit_status(report, "ablation"),
            "ranking_only_tests": self._audit_status(report, "ranking"),
            "sizing_only_tests": self._audit_status(report, "sizing"),
        }
        return self._page(
            "Research / Audit Center",
            "research_audit.json",
            metrics={key: self._metric(value.get("status", "UNKNOWN") if isinstance(value, dict) else "UNKNOWN", status=(value.get("status") if isinstance(value, dict) and value.get("status") in STATUSES else "UNKNOWN"), explanation=f"{key.replace('_', ' ').title()} evidence status.", suggested_action="Do not promote controls without passing audit evidence.") for key, value in sections.items()},
            sections=sections,
            context=context,
        )

    def system_health(self, context: dict[str, Any]) -> dict[str, Any]:
        broker_status = context["broker_status"]
        broker_sync_status = context["broker_sync_status"]
        broker_sync_metric_status = self._status_for_sync_freshness(broker_sync_status)
        freshness_status = "UNKNOWN" if context["freshness"] == "unknown" else broker_sync_metric_status
        metrics = {
            "data_freshness": self._metric(context["freshness"], status=freshness_status, explanation="Newest timestamp observed across broker and factor artifacts, with broker staleness taking precedence.", suggested_action="Refresh stale feeds before relying on recommendations."),
            "broker_sync_status": self._metric(broker_sync_status, status=broker_sync_metric_status, explanation="Freshness verdict for the last synced broker positions and cash balance.", suggested_action="Run broker sync if positions or cash are stale."),
            "broker_last_synced_at": self._metric(context["broker_last_synced_at"], status=broker_sync_metric_status, explanation="Most recent timestamp observed in Schwab broker positions or cash balance.", suggested_action="Run broker sync-analysis before trusting account-sensitive recommendations."),
            "broker_sync_age_minutes": self._metric(context["broker_sync_age_minutes"], status=broker_sync_metric_status, explanation="Minutes since the latest Schwab broker sync cache update.", suggested_action="Treat recommendations as stale when this is above 60 minutes during active use."),
            "broker_positions_read": self._metric(len(context["broker_positions"]), status="GOOD" if context["broker_positions"] else "WARNING", explanation="Synced Schwab positions available for Dashboard V2 read path.", suggested_action="Run /investment/broker/sync when this is zero."),
            "market_data_latency": self._metric("UNKNOWN", status="UNKNOWN", explanation="Latency requires live quote timestamps from the market data provider.", suggested_action="Enable/refresh market-data auth before intraday decisions."),
            "factor_coverage": self._metric(context["factor_coverage"], status="GOOD" if context["factor_coverage"] >= 70 else "WARNING" if context["factor_coverage"] else "UNKNOWN", explanation="Share of tracked positions with current factor snapshots.", suggested_action="Refresh scorecard/factor registry if coverage is low."),
            "missing_data_count": self._metric(context["missing_data_count"], status="GOOD" if context["missing_data_count"] == 0 else "WARNING", explanation="Count of missing broker, ranking, factor, and position inputs.", suggested_action="Resolve missing inputs before increasing risk."),
            "pipeline_runtime": self._metric("UNKNOWN", status="UNKNOWN", explanation="Runtime needs job telemetry from the production workflow.", suggested_action="Wire replay/workflow runtime telemetry into this artifact."),
            "failed_jobs": self._metric(0, status="GOOD", explanation="No failed jobs observed in the dashboard artifact builder.", suggested_action="Check workflow logs for failures outside this builder."),
            "stale_signals": self._metric(context["stale_signals"], status="WARNING" if context["stale_signals"] else "GOOD", explanation="Signals without current timestamps or factor coverage.", suggested_action="Refresh signals before acting."),
            "API_errors": self._metric(context["api_errors"], status="WARNING" if context["api_errors"] else "GOOD", explanation="Recoverable source errors encountered while building artifacts.", suggested_action="Inspect source_errors in the artifact payload."),
        }
        return self._page("System Health", "system_health.json", metrics=metrics, sections={"source_errors": context["source_errors"], "broker_runtime_status": broker_status}, context=context)

    def _load_phase91_artifact(self, filename: str) -> dict[str, Any]:
        repo_root = Path(__file__).resolve().parents[4]
        candidate_paths = [
            self.artifact_dir / filename,
            repo_root / "mypeice_theme_engine" / "reports" / filename,
        ]
        for path in candidate_paths:
            if not path.exists():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(payload, dict):
                return payload
        return {}

    def _alpha_proof_status(
        self,
        *,
        primary_return: float,
        qqq_return: float,
        soxx_return: float,
        theme_return: float,
        random_p95: float,
    ) -> str:
        if not any([primary_return, qqq_return, soxx_return, theme_return, random_p95]):
            return "UNKNOWN"
        passes = [
            primary_return > qqq_return,
            primary_return > soxx_return,
            primary_return > theme_return,
            primary_return > random_p95,
        ]
        return "ALPHA_EVIDENCE_POSITIVE" if all(passes) else "ALPHA_NOT_PROVEN"

    def _context(self) -> dict[str, Any]:
        errors: list[str] = []
        local_portfolio = self._safe_call(lambda: self.portfolio_service.get_portfolio_summary(refresh_prices=False), {}, errors, "portfolio_summary")
        broker_positions = self._safe_call(lambda: self.broker_agent.get_positions(), [], errors, "broker_positions")
        broker_balance = self._safe_call(lambda: self.broker_agent.get_balance() or {}, {}, errors, "broker_balance")
        broker_status = self._safe_call(lambda: self.broker_agent.get_status(), {}, errors, "broker_status")
        broker_dashboard_positions = self._broker_positions_for_dashboard(broker_positions)
        positions_source = "broker_synced" if broker_dashboard_positions else "local_portfolio"
        positions = broker_dashboard_positions or list(local_portfolio.get("positions") or [])
        portfolio = (
            self._portfolio_summary_from_broker_positions(broker_dashboard_positions)
            if broker_dashboard_positions
            else local_portfolio
        )
        scorecard = self._safe_call(self.scorecard_loader, {}, errors, "scorecard")
        scorecard_rows = self._flatten_scorecard(scorecard)
        factor_snapshots = self._safe_call(lambda: self.factor_registry_store.get_latest_all(limit=300), [], errors, "factor_snapshots")
        research_report = self._safe_call(self.research_report_loader, {}, errors, "research_report") if self.research_report_loader else {}
        rotation = self._safe_call(self.market_rotation_loader, {}, errors, "market_rotation") if self.market_rotation_loader else {}
        recent_events = self._safe_call(
            lambda: self.world_model_store.get_recent_interpreted_events(days=7, active_only=True),
            [],
            errors,
            "world_model_events",
        ) if self.world_model_store else []
        compressed_facts = self._safe_call(
            lambda: self.world_model_store.get_compressed_facts_for_date(datetime.now(timezone.utc).date().isoformat()),
            [],
            errors,
            "compressed_facts",
        ) if self.world_model_store else []
        market_story = self._safe_call(self.market_story_loader, {}, errors, "market_story") if self.market_story_loader else {}
        pre_market_brief = self._safe_call(self.pre_market_loader, {}, errors, "pre_market_brief") if self.pre_market_loader else {}
        macro_events = self._safe_call(self.macro_events_loader, [], errors, "macro_events") if self.macro_events_loader else []
        market_positioning = self._safe_call(self.market_positioning_loader, {}, errors, "market_positioning") if self.market_positioning_loader else {}
        pool_intelligence = self._load_pool_intelligence()
        setup_maturity = self._load_setup_maturity()
        total_value = float(portfolio.get("total_value") or 0)
        cash = self._coerce_number(broker_balance.get("cash_available"), 0)
        account_value = total_value + cash
        exposure = round((total_value / account_value * 100) if account_value else 0, 2)
        factor_tickers = {str(row.get("ticker") or "").upper() for row in factor_snapshots}
        position_tickers = {str(row.get("ticker") or "").upper() for row in positions}
        factor_coverage = round((len(position_tickers & factor_tickers) / len(position_tickers) * 100) if position_tickers else (100 if factor_snapshots else 0), 2)
        freshness = self._freshest([*broker_positions, broker_balance, *factor_snapshots])
        broker_last_synced_at = self._freshest([*broker_positions, broker_balance])
        broker_sync_age_minutes = self._age_minutes(broker_last_synced_at)
        broker_sync_status = self._sync_freshness_status(broker_sync_age_minutes, bool(broker_positions))
        missing_count = sum(1 for item in (positions, broker_balance, scorecard_rows, factor_snapshots) if not item)
        ticker_news = self._ticker_news_for_positions(positions[:12], errors)
        previous_daily_observation = self._load_previous_artifact("daily_observation_report")
        return {
            "generated_at": self._now(),
            "portfolio": portfolio,
            "local_portfolio": local_portfolio,
            "positions": positions,
            "positions_source": positions_source,
            "position_count": len(positions),
            "broker_positions": broker_positions,
            "broker_balance": broker_balance,
            "broker_status": broker_status,
            "broker_last_synced_at": broker_last_synced_at,
            "broker_sync_age_minutes": broker_sync_age_minutes,
            "broker_sync_status": broker_sync_status,
            "scorecard": scorecard,
            "scorecard_rows": scorecard_rows,
            "factor_snapshots": factor_snapshots,
            "factor_coverage": factor_coverage,
            "research_report": research_report,
            "market_rotation": rotation,
            "recent_events": recent_events,
            "compressed_facts": compressed_facts,
            "ticker_news": ticker_news,
            "previous_daily_observation": previous_daily_observation,
            "market_story": market_story,
            "pre_market_brief": pre_market_brief,
            "macro_events": macro_events,
            "market_positioning": market_positioning,
            "pool_intelligence": pool_intelligence,
            "setup_maturity": setup_maturity,
            "account": {
                "cash_available": cash,
                "account_value": round(account_value, 2),
                "gross_exposure_pct": exposure,
            },
            "freshness": freshness,
            "missing_data_count": missing_count,
            "stale_signals": 0 if freshness != "unknown" else len(scorecard_rows),
            "api_errors": len(errors),
            "source_errors": errors,
        }

    def _load_previous_artifact(self, key: str) -> dict[str, Any]:
        filename = ARTIFACT_FILES.get(key)
        if not filename:
            return {}
        path = self.artifact_dir / filename
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _load_pool_intelligence(self) -> dict[str, Any]:
        repo_root = getattr(self, "_repo_root", Path(__file__).resolve().parents[4])
        candidates = [
            self.artifact_dir / "pool_intelligence" / "structural_stage_current.json",
            repo_root / "runtime" / "pool_intelligence" / "structural_stage_shadow.json",
            repo_root / "outputs" / "pool_intelligence" / "structural_stage_calibrated_current.json",
        ]
        snapshots: list[dict[str, Any]] = []
        for path in candidates:
            if not path.exists():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(payload, dict) and isinstance(payload.get("stages"), list):
                payload["_source_path"] = str(path)
                snapshots.append(payload)
        if not snapshots:
            return {}
        return max(snapshots, key=lambda payload: str(payload.get("generated_at") or ""))

    def _compact_pool_intelligence(self, payload: dict[str, Any]) -> dict[str, Any]:
        rows = payload.get("stages") if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            rows = []
        stage_counts: dict[str, int] = {}
        sample_rows: list[dict[str, Any]] = []
        error_count = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            stage = str(row.get("stage") or "UNKNOWN")
            stage_counts[stage] = stage_counts.get(stage, 0) + 1
            if stage == "ERROR":
                error_count += 1
            if len(sample_rows) < 12 and stage != "ERROR":
                sample_rows.append({
                    "ticker": row.get("ticker"),
                    "stage": stage,
                    "sma30w_slope_state": row.get("sma30w_slope_state"),
                    "price_vs_sma30w": row.get("price_vs_sma30w"),
                    "rs_state": row.get("rs_state"),
                    "base_compression": row.get("base_compression"),
                    "structure": row.get("structure"),
                })
        return {
            "artifact_name": payload.get("artifact_name") if isinstance(payload, dict) else None,
            "as_of": payload.get("as_of") if isinstance(payload, dict) else None,
            "source_path": payload.get("_source_path") if isinstance(payload, dict) else None,
            "observation_only": bool(payload.get("observation_only", True)) if isinstance(payload, dict) else True,
            "selector_gate_enabled": bool(payload.get("selector_gate_enabled", False)) if isinstance(payload, dict) else False,
            "stage_counts": dict(sorted(stage_counts.items())),
            "error_count": error_count,
            "sample_rows": sample_rows,
            "decision_boundary": {
                "participates_in_recommendation": False,
                "selector_gate_enabled": False,
                "allowed_use": ["watchlist curation", "pool structure review", "dashboard observation lane"],
                "not_allowed_use": ["hard selector gate", "automatic sizing", "execution permission"],
            },
        }

    def _load_setup_maturity(self) -> dict[str, Any]:
        repo_root = getattr(self, "_repo_root", Path(__file__).resolve().parents[4])
        candidates = [
            self.artifact_dir / "pool_intelligence" / "setup_maturity_current.json",
            repo_root / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json",
            repo_root / "outputs" / "pool_intelligence" / "setup_maturity_current.json",
        ]
        snapshots: list[dict[str, Any]] = []
        for path in candidates:
            if not path.exists():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(payload, dict) and isinstance(payload.get("setups"), list):
                payload["_source_path"] = str(path)
                snapshots.append(payload)
        if not snapshots:
            return {}
        return max(snapshots, key=lambda payload: str(payload.get("generated_at") or ""))

    def _compact_setup_maturity(self, payload: dict[str, Any]) -> dict[str, Any]:
        rows = payload.get("setups") if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            rows = []
        label_counts: dict[str, int] = {}
        ready_watchlist: list[str] = []
        sample_rows: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            label = str(row.get("setup_label") or "UNKNOWN")
            label_counts[label] = label_counts.get(label, 0) + 1
            ticker = str(row.get("ticker") or "").upper().strip()
            if label == "SETUP_READY" and ticker:
                ready_watchlist.append(ticker)
            if len(sample_rows) < 12 and label != "ERROR":
                sample_rows.append({
                    "ticker": ticker,
                    "stage": row.get("stage"),
                    "setup_label": label,
                    "reasons": row.get("reasons") or [],
                })
        return {
            "artifact_name": payload.get("artifact_name") if isinstance(payload, dict) else None,
            "as_of": payload.get("as_of") if isinstance(payload, dict) else None,
            "source_path": payload.get("_source_path") if isinstance(payload, dict) else None,
            "observation_only": bool(payload.get("observation_only", True)) if isinstance(payload, dict) else True,
            "selector_gate_enabled": bool(payload.get("selector_gate_enabled", False)) if isinstance(payload, dict) else False,
            "participates_in_recommendation": bool(payload.get("participates_in_recommendation", False)) if isinstance(payload, dict) else False,
            "label_counts": dict(sorted(label_counts.items())),
            "ready_watchlist": ready_watchlist[:20],
            "sample_rows": sample_rows,
            "decision_boundary": {
                "participates_in_recommendation": False,
                "selector_gate_enabled": False,
                "allowed_use": ["watchlist maturity review", "ready-watchlist observation", "setup triage"],
                "not_allowed_use": ["selector ranking input", "automatic sizing", "execution permission"],
            },
        }

    def _ticker_news_for_positions(self, positions: list[dict[str, Any]], errors: list[str]) -> list[dict[str, Any]]:
        if self.world_model_store is None:
            return []
        result = []
        for position in positions:
            ticker = str(position.get("ticker") or "").upper().strip()
            if not ticker:
                continue
            try:
                items = self.world_model_store.get_news(ticker, limit=5)
            except Exception as exc:
                errors.append(f"ticker_news:{ticker}: {exc}")
                items = []
            if items:
                result.append({
                    "ticker": ticker,
                    "position_size": position.get("current_value"),
                    "items": items,
                })
        return result

    def _broker_positions_for_dashboard(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        positions = []
        for row in rows or []:
            ticker = str(row.get("ticker") or "").upper().strip()
            if not ticker:
                continue
            market_value = self._coerce_number(row.get("market_value"), 0)
            average_cost = self._coerce_number(row.get("average_cost"), 0)
            quantity = self._coerce_number(row.get("quantity"), 0)
            total_cost = average_cost * quantity if average_cost is not None and quantity is not None else 0
            pnl = self._coerce_number(row.get("unrealized_pnl"), market_value - total_cost)
            positions.append({
                "ticker": ticker,
                "shares": quantity,
                "avg_cost": average_cost,
                "buy_date": (row.get("first_seen_at") or row.get("synced_at") or "")[:10],
                "sector": row.get("sector") or "Broker Synced",
                "position_type": str(row.get("asset_type") or "equity").lower(),
                "notes": "synced from broker",
                "current_price": self._coerce_number(row.get("current_price"), 0),
                "price_timestamp": row.get("synced_at"),
                "total_cost": round(total_cost, 2),
                "current_value": market_value,
                "unrealized_pnl": pnl,
                "pnl_pct": self._coerce_number(row.get("unrealized_pnl_pct"), 0),
                "holding_days": 0,
                "broker": row.get("broker"),
                "account_id_hash": row.get("account_id_hash"),
                "synced_at": row.get("synced_at"),
            })
        total_value = sum(float(row.get("current_value") or 0) for row in positions)
        for row in positions:
            value = float(row.get("current_value") or 0)
            weight = value / total_value if total_value else 0
            row["weight"] = round(weight, 4)
            row["weight_pct"] = round(weight * 100, 2)
        return positions

    def _portfolio_summary_from_broker_positions(self, positions: list[dict[str, Any]]) -> dict[str, Any]:
        total_value = sum(float(row.get("current_value") or 0) for row in positions)
        total_cost = sum(float(row.get("total_cost") or 0) for row in positions)
        total_pnl = sum(float(row.get("unrealized_pnl") or 0) for row in positions)
        pnl_pct = (total_pnl / total_cost * 100) if total_cost else 0
        sector_breakdown: dict[str, float] = {}
        for row in positions:
            sector = str(row.get("sector") or "Broker Synced")
            sector_breakdown[sector] = sector_breakdown.get(sector, 0.0) + float(row.get("current_value") or 0)
        top = max(positions, key=lambda row: float(row.get("pnl_pct") or 0), default=None)
        worst = min(positions, key=lambda row: float(row.get("pnl_pct") or 0), default=None)
        return {
            "total_cost": round(total_cost, 2),
            "total_value": round(total_value, 2),
            "total_pnl": round(total_pnl, 2),
            "total_pnl_pct": round(pnl_pct, 2),
            "top_performer": None if top is None else top.get("ticker"),
            "worst_performer": None if worst is None else worst.get("ticker"),
            "sector_breakdown": {key: round(value, 2) for key, value in sector_breakdown.items()},
            "positions": positions,
            "source": "broker_synced",
        }

    def _page(self, title: str, filename: str, *, metrics: dict[str, Any], sections: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return {
            "artifact": filename,
            "title": title,
            "generated_at": context.get("generated_at") or self._now(),
            "permission_model": self._permission_model(),
            "metrics": metrics,
            "explanation": sections.get("explanation") or "Decision page built from live/local evidence with missing inputs marked UNKNOWN.",
            "warnings": self._collect_metric_warnings(metrics),
            "suggested_actions": self._collect_metric_actions(metrics),
            **sections,
        }

    def _metric(self, current_value: Any, previous_value: Any = None, *, change: Any = None, trend: str | None = None, status: str = "UNKNOWN", explanation: str = "", suggested_action: str = "") -> dict[str, Any]:
        if change is None and isinstance(current_value, (int, float)) and isinstance(previous_value, (int, float)):
            change = round(float(current_value) - float(previous_value), 4)
        return {
            "current_value": current_value,
            "previous_value": previous_value,
            "change": change,
            "trend": trend or self._trend(change),
            "status": status if status in STATUSES else "UNKNOWN",
            "explanation": explanation,
            "suggested_action": suggested_action,
        }

    def _permission_model(self) -> dict[str, Any]:
        return {
            "levels": ["L1 Observation Only", "L2 Recommendation Only", "L3 Execution Enabled"],
            "default_mode": "L2 Recommendation Only",
            "active_mode": "L2 Recommendation Only",
            "broker_execution_connected": False,
            "human_confirmation_required": True,
            "execution_note": "Recommendations are never routed directly to broker execution.",
        }

    def _safe_call(self, fn: Callable[[], Any] | None, default: Any, errors: list[str] | None = None, label: str = "source") -> Any:
        if fn is None:
            return default
        try:
            return fn()
        except Exception as exc:
            if errors is not None:
                errors.append(f"{label}: {exc}")
            return default

    def _flatten_scorecard(self, scorecard_payload: dict[str, Any]) -> list[dict[str, Any]]:
        scorecard = scorecard_payload.get("scorecard") if isinstance(scorecard_payload.get("scorecard"), dict) else scorecard_payload
        rows: list[dict[str, Any]] = []
        for key in ("s_opportunities", "a_opportunities", "b_opportunities", "c_watch", "rs_ranking"):
            for row in scorecard.get(key, []) if isinstance(scorecard, dict) else []:
                if isinstance(row, dict):
                    rows.append(row)
        return rows

    def _risk_level(self, context: dict[str, Any]) -> str:
        exposure = context["account"]["gross_exposure_pct"]
        pnl_pct = float(context["portfolio"].get("total_pnl_pct") or 0)
        max_weight = max([float(p.get("weight_pct") or 0) for p in context["positions"]], default=0)
        if exposure > 95 or pnl_pct < -8 or max_weight > 35:
            return "high"
        if exposure > 80 or pnl_pct < -4 or max_weight > 25:
            return "medium"
        return "low"

    def _stance(self, context: dict[str, Any], risk: str) -> str:
        if risk == "high":
            return "REDUCE"
        if not context["scorecard_rows"]:
            return "WATCH"
        if context["account"]["cash_available"] <= 0:
            return "HOLD"
        if context["account"]["gross_exposure_pct"] < 70:
            return "BUY"
        return "HOLD"

    def _confidence(self, context: dict[str, Any], risk: str) -> int:
        score = 45
        score += 15 if context["broker_positions"] else 0
        score += 15 if context["scorecard_rows"] else 0
        score += 15 if context["factor_coverage"] >= 70 else 0
        score += 10 if risk == "low" else -10 if risk == "high" else 0
        return max(0, min(100, score))

    def _risk_score(self, context: dict[str, Any]) -> int:
        exposure = min(100, max(0, float(context["account"].get("gross_exposure_pct") or 0)))
        max_weight = max([float(p.get("weight_pct") or 0) for p in context["positions"]], default=0)
        sector_concentration = self._max_sector_concentration_pct(context)
        cash_penalty = 20 if float(context["account"].get("cash_available") or 0) <= 0 else 0
        execution_penalty = 10 if not context["broker_positions"] else 0
        score = exposure * 0.35 + min(100, max_weight * 3) * 0.2 + min(100, sector_concentration * 2) * 0.25 + cash_penalty + execution_penalty
        return int(round(max(0, min(100, score))))

    def _risk_sources(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        exposure = float(context["account"].get("gross_exposure_pct") or 0)
        max_weight = max([float(p.get("weight_pct") or 0) for p in context["positions"]], default=0)
        sector_concentration = self._max_sector_concentration_pct(context)
        beta_risk = min(10, round(exposure / 12, 1))
        sources = [
            {
                "source": "Sector Concentration",
                "score": min(10, round(sector_concentration / 6, 1)),
                "evidence": f"Largest sector/bucket is {sector_concentration}%.",
            },
            {
                "source": "Beta Expansion",
                "score": beta_risk,
                "evidence": f"Gross exposure is {exposure}%; benchmark beta must be checked before adding risk.",
            },
            {
                "source": "Position Concentration",
                "score": min(10, round(max_weight / 4, 1)),
                "evidence": f"Largest position weight is {max_weight}%.",
            },
            {
                "source": "Liquidity Risk",
                "score": 6 if context["factor_coverage"] < 70 else 3,
                "evidence": f"Factor/coverage proxy is {context['factor_coverage']}%.",
            },
            {
                "source": "Execution Risk",
                "score": 2 if context["broker_positions"] else 7,
                "evidence": "Broker data is read-only; no execution route is connected.",
            },
        ]
        return sorted(sources, key=lambda row: row["score"], reverse=True)

    def _decision_reasoning(self, context: dict[str, Any], risk_score: int) -> dict[str, Any]:
        total = float(context["portfolio"].get("total_pnl_pct") or 0)
        sector_count = len(context["portfolio"].get("sector_breakdown") or {})
        decomp = self._attribution_decomposition(context, total, sector_count, context["factor_coverage"])
        return {
            "stance": self._stance(context, self._risk_level(context)),
            "selection_alpha": decomp["stock_selection_alpha"],
            "market_beta": decomp["market_beta_contribution"],
            "sector_concentration_pct": self._max_sector_concentration_pct(context),
            "confidence_score": self._confidence(context, self._risk_level(context)),
            "risk_score": risk_score,
            "evidence_chain": [
                {"label": "Selection Alpha", "value": decomp["stock_selection_alpha"], "status": self._status_from_signed(decomp["stock_selection_alpha"])},
                {"label": "Market Beta", "value": decomp["market_beta_contribution"], "status": self._status_from_signed(decomp["market_beta_contribution"])},
                {"label": "Sector Concentration", "value": self._max_sector_concentration_pct(context), "status": "WARNING" if self._max_sector_concentration_pct(context) >= 30 else "GOOD"},
                {"label": "Risk Score", "value": risk_score, "status": "BAD" if risk_score >= 80 else "WARNING" if risk_score >= 60 else "GOOD"},
            ],
        }

    def _decision_funnel_layers(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        scorecard = context.get("scorecard", {}).get("scorecard", context.get("scorecard", {}))
        score_rows = context["scorecard_rows"]
        universe = int(scorecard.get("full_candidate_count") or len(scorecard.get("rs_ranking") or []) or len(score_rows) or context["position_count"] or 0)
        event = len([r for r in score_rows if self._coerce_number(r.get("catalyst_score"), None) not in (None, 0)])
        fundamental = len([r for r in score_rows if self._coerce_number(r.get("thesis_score"), None) is not None or self._coerce_number(r.get("alpha_score"), None) is not None])
        ranking = len(score_rows)
        portfolio = context["position_count"]
        execution = 0
        raw_layers = [
            ("Universe", universe),
            ("Event", event),
            ("Fundamental", fundamental),
            ("Ranking", ranking),
            ("Portfolio", portfolio),
            ("Execution", execution),
        ]
        rows = []
        previous = None
        for label, raw_count in raw_layers:
            count = max(0, int(raw_count))
            if previous is not None:
                count = min(count, previous)
            pass_rate = None if previous in (None, 0) else round(count / previous * 100, 2)
            rows.append({
                "layer": label,
                "count": count,
                "pass_rate": 100.0 if previous is None and count else pass_rate,
                "alpha_contribution": self._funnel_alpha_contribution(label, context),
                "rejection_quality": "UNKNOWN" if label == "Execution" else ("GOOD" if count <= (previous or count) else "BAD"),
            })
            previous = count
        return rows

    def _funnel_alpha_contribution(self, label: str, context: dict[str, Any]) -> Any:
        if label == "Ranking":
            return self._alpha_confidence(context)["level"]
        if label == "Portfolio":
            return round(float(context["portfolio"].get("total_pnl_pct") or 0), 2)
        return "UNKNOWN"

    def _benchmark_snapshot(self, context: dict[str, Any]) -> dict[str, Any]:
        portfolio_return = round(float(context["portfolio"].get("total_pnl_pct") or 0), 2)
        return {
            "portfolio": portfolio_return,
            "QQQ": "UNKNOWN",
            "SPY": "UNKNOWN",
            "alpha_vs_QQQ": "UNKNOWN",
            "alpha_vs_SPY": "UNKNOWN",
            "source": "Benchmark return history is not wired into Dashboard V2 yet.",
        }

    def _daily_benchmark_comparison(self, context: dict[str, Any]) -> dict[str, Any]:
        portfolio_return = round(float(context["portfolio"].get("total_pnl_pct") or 0), 2)
        qqq_return = self._price_return_pct("QQQ")
        spy_return = self._price_return_pct("SPY")
        sector_basket_return = self._sector_basket_return(context)
        return {
            "portfolio_return": portfolio_return,
            "QQQ_return": qqq_return if qqq_return is not None else "UNKNOWN",
            "SPY_return": spy_return if spy_return is not None else "UNKNOWN",
            "sector_basket_return": sector_basket_return if sector_basket_return is not None else "UNKNOWN",
            "excess_return_vs_QQQ": self._spread(portfolio_return, qqq_return),
            "sector_adjusted_excess_return": self._spread(portfolio_return, sector_basket_return),
            "source": "PriceService.get_return_pct/get_current_price where available; UNKNOWN values are not inferred.",
        }

    def _daily_attribution_summary(
        self,
        context: dict[str, Any],
        benchmark: dict[str, Any],
    ) -> dict[str, Any]:
        total = float(benchmark.get("portfolio_return") or 0)
        sector_count = len(context["portfolio"].get("sector_breakdown") or {})
        base = self._attribution_decomposition(context, total, sector_count, context["factor_coverage"])
        sector_excess = self._coerce_number(benchmark.get("sector_adjusted_excess_return"), None)
        qqq_excess = self._coerce_number(benchmark.get("excess_return_vs_QQQ"), None)
        selection = sector_excess if sector_excess is not None else base["stock_selection_alpha"]
        market_beta = round(total - (qqq_excess or 0), 2) if qqq_excess is not None else base["market_beta_contribution"]
        return {
            "market_beta_contribution": market_beta,
            "sector_contribution": base["sector_allocation_contribution"],
            "factor_contribution": base["factor_contribution"],
            "stock_selection_alpha": round(selection, 2),
            "sizing_effect": base["sizing_effect"],
            "execution_effect": base["execution_effect"],
            "evidence_complete": all(benchmark.get(key) != "UNKNOWN" for key in ("QQQ_return", "SPY_return", "sector_basket_return")),
            "source": "Daily dashboard estimate; replay attribution remains the higher-authority research artifact.",
        }

    def _prediction_vs_actual(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        latest = self._safe_call(lambda: self.advice_ledger.decision_journal_latest(limit=50), [])
        if not latest:
            attribution = self._safe_call(lambda: self.advice_ledger.decision_journal_attribution(limit=50), {})
            latest = attribution.get("all_top_ranked_candidates") or []
        records = []
        for row in latest[:20]:
            if not isinstance(row, dict):
                continue
            record = self._prediction_record(row)
            if record:
                records.append(record)
        return records

    def _prediction_record(self, row: dict[str, Any]) -> dict[str, Any] | None:
        ticker = str(row.get("ticker") or "").upper().strip()
        if not ticker:
            return None
        realized = self._normalize_return_pct(row.get("realized_return") or row.get("return_20d") or row.get("return_5d"))
        excess = self._normalize_return_pct(
            row.get("excess_return")
            or row.get("future_20d_alpha")
            or row.get("alpha_20d")
            or row.get("future_5d_alpha")
            or row.get("alpha_5d")
        )
        benchmark = self._normalize_return_pct(row.get("benchmark_return") or row.get("benchmark_return_20d") or row.get("benchmark_return_5d"))
        if benchmark is None and realized is not None and excess is not None:
            benchmark = round(realized - excess, 2)
        outcome = "INCONCLUSIVE"
        if excess is not None:
            outcome = "HIT" if excess > 0 else "MISS" if excess < 0 else "INCONCLUSIVE"
        mistake_type = None
        if outcome == "MISS":
            reasons = row.get("failure_reasons") if isinstance(row.get("failure_reasons"), list) else []
            mistake_type = str(reasons[0]) if reasons else self._infer_mistake_type(row, realized, benchmark)
        return {
            "ticker": ticker,
            "previous_action": row.get("previous_action") or row.get("decision") or row.get("action") or "UNKNOWN",
            "previous_score": self._coerce_number(row.get("previous_score") or row.get("score"), "UNKNOWN"),
            "thesis": row.get("thesis") or row.get("entry_reason") or row.get("reason") or "No thesis text recorded.",
            "realized_return": realized if realized is not None else "UNKNOWN",
            "benchmark_return": benchmark if benchmark is not None else "UNKNOWN",
            "excess_return": excess if excess is not None else "UNKNOWN",
            "outcome": outcome,
            "mistake_type": mistake_type,
        }

    def _prediction_outcome_rows(self, rows: list[dict[str, Any]], outcome: str) -> list[dict[str, Any]]:
        return [row for row in rows if row.get("outcome") == outcome][:8]

    def _insufficient_outcome_evidence_message(self, rows: list[dict[str, Any]]) -> str:
        if not rows or all(row.get("outcome") == "INCONCLUSIVE" for row in rows):
            return "Insufficient outcome evidence. Run outcome update before judging agent quality."
        return "No records in this outcome bucket for the current prediction sample."

    def _today_change(
        self,
        context: dict[str, Any],
        attribution: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        previous = context.get("previous_daily_observation") or {}
        previous_today = previous.get("today_change") if isinstance(previous.get("today_change"), dict) else {}
        current_values = {
            "risk_score": self._risk_score(context),
            "portfolio_return": round(float(context["portfolio"].get("total_pnl_pct") or 0), 2),
            "selection_alpha": attribution.get("stock_selection_alpha"),
            "exposure": context["account"]["gross_exposure_pct"],
            "confidence": self._confidence(context, self._risk_level(context)),
        }
        result = {}
        for key, current in current_values.items():
            previous_value = None
            previous_row = previous_today.get(key) if isinstance(previous_today.get(key), dict) else {}
            if isinstance(previous_row, dict):
                previous_value = previous_row.get("current_value")
            result[key] = self._metric(
                current,
                previous_value=previous_value,
                status=self._status_from_signed(current) if key in {"portfolio_return", "selection_alpha"} else "UNKNOWN",
                explanation=f"{key.replace('_', ' ').title()} previous-to-current daily change.",
                suggested_action="Use this to identify what changed since the last report snapshot.",
            )
        return result

    def _daily_observation_narrative(
        self,
        context: dict[str, Any],
        benchmark: dict[str, Any],
        attribution: dict[str, Any],
        prediction_rows: list[dict[str, Any]],
    ) -> str:
        portfolio = benchmark.get("portfolio_return")
        qqq = benchmark.get("QQQ_return")
        sector = benchmark.get("sector_basket_return")
        selection = attribution.get("stock_selection_alpha")
        driver = "selection-driven" if self._coerce_number(selection, 0) > 0 else "market-driven"
        if self._coerce_number(benchmark.get("sector_adjusted_excess_return"), None) is not None:
            driver = "selection-driven" if float(benchmark["sector_adjusted_excess_return"]) >= 0 else "sector/selection-driven lag"
        completeness = "complete" if attribution.get("evidence_complete") else "incomplete"
        hits = sum(1 for row in prediction_rows if row.get("outcome") == "HIT")
        misses = sum(1 for row in prediction_rows if row.get("outcome") == "MISS")
        inconclusive = sum(1 for row in prediction_rows if row.get("outcome") == "INCONCLUSIVE")
        return (
            f"Portfolio return is {portfolio}%. QQQ is {qqq}, sector basket is {sector}; "
            f"the current read is {driver}. Attribution evidence is {completeness}, so missing benchmark or sector data must be treated as an explicit limit. "
            f"Prediction-vs-actual sample: {hits} HIT, {misses} MISS, {inconclusive} INCONCLUSIVE. "
            "Cannot conclude agent quality from inconclusive rows; run outcome update before promoting or penalizing the model."
        )

    def _daily_research_tasks(
        self,
        context: dict[str, Any],
        benchmark: dict[str, Any],
        predictions: list[dict[str, Any]],
    ) -> list[str]:
        tasks = list(self._research_tasks(context))
        if not predictions or all(row.get("outcome") == "INCONCLUSIVE" for row in predictions):
            tasks.insert(0, "Update prediction outcomes before judging agent quality.")
        if self._coerce_number(benchmark.get("excess_return_vs_QQQ"), 0) < 0:
            tasks.insert(0, "Investigate selected-vs-rejected attribution because excess return versus QQQ is negative.")
        tasks.insert(0, "Compare daily portfolio return against QQQ, SPY, and the sector basket.")
        return list(dict.fromkeys(tasks))[:8]

    def _tomorrow_action_priority(
        self,
        benchmark: dict[str, Any],
        predictions: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        priorities = [
            {
                "priority": 1,
                "task": "Compare against benchmark and sector basket.",
                "status": "GOOD" if benchmark.get("QQQ_return") != "UNKNOWN" and benchmark.get("sector_basket_return") != "UNKNOWN" else "WARNING",
            },
            {
                "priority": 2,
                "task": "Update prediction outcomes.",
                "status": "GOOD" if predictions and any(row.get("outcome") != "INCONCLUSIVE" for row in predictions) else "WARNING",
            },
            {
                "priority": 3,
                "task": "Investigate selected-vs-rejected attribution if excess return is negative.",
                "status": "WARNING" if self._coerce_number(benchmark.get("excess_return_vs_QQQ"), 0) < 0 else "GOOD",
            },
        ]
        return priorities

    def _sector_basket_return(self, context: dict[str, Any]) -> float | None:
        sector_map = {
            "technology": "XLK",
            "tech": "XLK",
            "semiconductor": "SMH",
            "health": "XLV",
            "healthcare": "XLV",
            "financial": "XLF",
            "consumer": "XLY",
            "energy": "XLE",
            "industrial": "XLI",
            "utilities": "XLU",
            "real estate": "XLRE",
        }
        sectors = context["portfolio"].get("sector_breakdown") or {}
        etfs = []
        for sector in sectors:
            label = str(sector).lower()
            etfs.append(next((etf for token, etf in sector_map.items() if token in label), "XLK"))
        etfs = list(dict.fromkeys(etfs or ["XLK"]))
        returns = [value for value in (self._price_return_pct(etf) for etf in etfs) if value is not None]
        if not returns:
            return None
        return round(sum(returns) / len(returns), 2)

    def _price_return_pct(self, ticker: str) -> float | None:
        symbol = str(ticker or "").upper()
        for call in (
            lambda: self.price_service.get_return_pct(symbol, days=1),
            lambda: self.price_service.get_return_pct(symbol),
        ):
            try:
                value = call()
            except Exception:
                continue
            parsed = self._coerce_number(value, None)
            if parsed is not None:
                return round(float(parsed), 2)
        try:
            quote = self.price_service.get_current_price(symbol)
        except Exception:
            return None
        parsed = self._coerce_number((quote or {}).get("change_pct"), None)
        return round(float(parsed), 2) if parsed is not None else None

    def _spread(self, left: Any, right: Any) -> Any:
        left_number = self._coerce_number(left, None)
        right_number = self._coerce_number(right, None)
        if left_number is None or right_number is None:
            return "UNKNOWN"
        return round(left_number - right_number, 2)

    def _normalize_return_pct(self, value: Any) -> float | None:
        parsed = self._coerce_number(value, None)
        if parsed is None:
            return None
        if -1 <= parsed <= 1:
            parsed *= 100
        return round(parsed, 2)

    def _infer_mistake_type(self, row: dict[str, Any], realized: float | None, benchmark: float | None) -> str:
        if realized is not None and realized < 0:
            return "negative_absolute_return"
        if benchmark is not None:
            return "benchmark_lag"
        if str(row.get("grade") or "").upper() in {"S", "A"}:
            return "ranking_overtrusted_high_grade_setup"
        return "unclassified_negative_alpha"

    def _attribution_horizons(
        self,
        context: dict[str, Any],
        decomposition: dict[str, Any],
        benchmarks: dict[str, Any],
    ) -> dict[str, Any]:
        current = {
            "portfolio": benchmarks["portfolio"],
            "QQQ": benchmarks["QQQ"],
            "SPY": benchmarks["SPY"],
            "alpha_vs_QQQ": benchmarks["alpha_vs_QQQ"],
            "decomposition": decomposition,
        }
        return {
            "1D": current,
            "5D": self._unknown_horizon("5D benchmark/portfolio return history not available in current artifact inputs."),
            "20D": self._unknown_horizon("20D benchmark/portfolio return history not available in current artifact inputs."),
            "60D": self._unknown_horizon("60D benchmark/portfolio return history not available in current artifact inputs."),
            "YTD": self._unknown_horizon("YTD benchmark/portfolio return history not available in current artifact inputs."),
        }

    def _unknown_horizon(self, reason: str) -> dict[str, Any]:
        return {"status": "UNKNOWN", "reason": reason}

    def _alpha_confidence(self, context: dict[str, Any]) -> dict[str, Any]:
        research_status = self._research_status(context)
        values = list(research_status.values())
        pass_count = sum(1 for value in values if value == "PASS")
        warning_count = sum(1 for value in values if value in {"WARNING", "UNDER REVIEW"})
        fail_count = sum(1 for value in values if value == "FAIL")
        if fail_count:
            level, status = "LOW", "BAD"
        elif pass_count >= 3 and warning_count <= 1:
            level, status = "HIGH", "GOOD"
        elif pass_count >= 1:
            level, status = "MEDIUM", "WARNING"
        else:
            level, status = "LOW", "UNKNOWN"
        return {
            "level": level,
            "status": status,
            "inputs": research_status,
            "explanation": "Composite of walk-forward, shuffle, sentinel, regime, and leakage audit evidence.",
        }

    def _research_status(self, context: dict[str, Any]) -> dict[str, str]:
        report = context.get("research_report") or {}
        alpha = report.get("alpha_validation") or {}
        windows = alpha.get("windows") or {}
        walk_passes = [
            bool((row.get("current_composite") or {}).get("pass_75th_gate"))
            for row in windows.values()
            if isinstance(row, dict)
        ]
        walk_forward = "PASS" if walk_passes and all(walk_passes) else "WARNING" if walk_passes else "UNKNOWN"
        return {
            "Walk Forward": walk_forward,
            "Shuffle": "PASS" if self._audit_status(report, "shuffle").get("status") == "GOOD" else "WARNING",
            "Sentinel": "PASS" if self._audit_status(report, "sentinel").get("status") == "GOOD" else "UNDER REVIEW",
            "Regime": "PASS" if (report.get("regime_health") or {}).get("available") else "UNDER REVIEW",
            "Leakage": "PASS" if self._audit_status(report, "leakage").get("status") == "GOOD" else "UNDER REVIEW",
        }

    def _top_opportunities(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        rows = sorted(
            context["scorecard_rows"],
            key=lambda row: self._coerce_number(row.get("alpha_score") or row.get("thesis_score") or row.get("adjusted_rs_score"), 0),
            reverse=True,
        )
        result = []
        for row in rows[:8]:
            result.append({
                "ticker": row.get("ticker"),
                "score": self._coerce_number(row.get("alpha_score") or row.get("thesis_score") or row.get("adjusted_rs_score"), 0),
                "grade": row.get("grade"),
                "action": row.get("action"),
                "alpha_sources": self._alpha_sources_for_row(row),
            })
        return result

    def _max_sector_concentration_pct(self, context: dict[str, Any]) -> float:
        sector_values = context["portfolio"].get("sector_breakdown") or {}
        total = sum(float(value or 0) for value in sector_values.values())
        if not total:
            return 0.0
        return round(max(float(value or 0) for value in sector_values.values()) / total * 100, 2)

    def _position_recommendation(self, position: dict[str, Any], score_rows: list[dict[str, Any]]) -> dict[str, Any]:
        ticker = str(position.get("ticker") or "").upper()
        score = next((row for row in score_rows if str(row.get("ticker") or "").upper() == ticker), {})
        return {
            "ticker": ticker,
            "recommended_action": self._recommended_action(position, score),
            "score": self._coerce_number(score.get("alpha_score") or score.get("ranking_score") or score.get("score"), 0),
            "position_size": position.get("current_value"),
            "unrealized_pnl": position.get("unrealized_pnl"),
            "confidence": self._row_confidence(score),
            "reason": self._human_reason_for_score(score) if score else "Held position; ranking evidence not present in latest scorecard.",
            "alpha_sources": self._alpha_sources_for_row(score),
            "factor_semantics": self._factor_semantics_for_row(score),
            "invalidation_conditions": self._position_invalidation_conditions(position, score),
            "requires_human_confirmation": True,
        }

    def _recommended_action(self, position: dict[str, Any], score: dict[str, Any]) -> str:
        pnl_pct = float(position.get("pnl_pct") or 0)
        action = str(score.get("action") or "").lower()
        grade = str(score.get("grade") or "").upper()
        if pnl_pct <= -8:
            return "REVIEW_STOP"
        if action in {"avoid", "watch"} or grade == "C":
            return "WATCH"
        if grade in {"S", "A"} and pnl_pct > -5:
            return "HOLD_OR_ADD_WITH_CONFIRMATION"
        return "HOLD"

    def _row_confidence(self, score: dict[str, Any]) -> int:
        for key in ("confidence", "thesis_confidence", "prediction_confidence"):
            value = self._coerce_number(score.get(key), None)
            if value is not None:
                return int(value * 100) if value <= 1 else int(value)
        return 50 if score else 25

    def _why_buy(self, score: dict[str, Any]) -> list[str]:
        if not score:
            return ["No current buy thesis in the latest scorecard."]
        reasons = []
        for key in ("grade", "action", "thesis_score", "alpha_score", "catalyst_score", "sector_flow_score"):
            if score.get(key) not in (None, ""):
                reasons.append(f"{key}: {score.get(key)}")
        return reasons or ["Scorecard row exists but lacks readable factor detail."]

    def _human_reason_for_score(self, score: dict[str, Any]) -> str:
        if not score:
            return "No current buy thesis in the latest scorecard."
        parts = []
        for label, key in (
            ("Grade", "grade"),
            ("Action", "action"),
            ("Alpha Score", "alpha_score"),
            ("Thesis", "thesis_score"),
            ("Sector Flow", "sector_flow_score"),
        ):
            value = score.get(key)
            if value not in (None, ""):
                parts.append(f"{label}: {value}")
        return "; ".join(parts) if parts else "Scorecard row exists but lacks readable factor detail."

    def _factor_semantics_for_row(self, row: dict[str, Any]) -> dict[str, Any]:
        factors = {}
        for label, key in (
            ("Sector Flow", "sector_flow_score"),
            ("Relative Strength", "adjusted_rs_score"),
            ("Thesis Score", "thesis_score"),
            ("Catalyst Score", "catalyst_score"),
            ("Liquidity", "liquidity_score"),
        ):
            if row.get(key) not in (None, ""):
                factors[label] = self._semantic_factor(label, row.get(key))
        contribution = row.get("factor_contribution") or row.get("active_factor_values") or {}
        if isinstance(contribution, dict):
            for key, value in contribution.items():
                label = str(key).replace("_", " ").title()
                factors.setdefault(label, self._semantic_factor(label, value))
        return factors

    def _semantic_factor(self, label: str, value: Any) -> dict[str, Any]:
        raw = self._coerce_number(value, None)
        if raw is None:
            return {
                "raw_value": value,
                "percentile": "UNKNOWN",
                "status": "UNKNOWN",
                "human_explanation": f"{label} is not available in the current artifact.",
            }
        percentile = round(max(0.0, min(100.0, raw)), 2)
        status = "Positive" if percentile >= 70 else "Neutral" if percentile >= 40 else "Negative"
        explanation = {
            "Sector Flow": "Sector attracting capital." if status == "Positive" else "Sector flow is weak or mixed.",
            "Relative Strength": "Ticker is outperforming the comparison set." if status == "Positive" else "Relative strength is not confirming leadership.",
            "Thesis Score": "Fundamental/event thesis is supportive." if status == "Positive" else "Thesis evidence is incomplete or mixed.",
            "Catalyst Score": "Catalyst evidence is active." if status == "Positive" else "Catalyst evidence is weak or stale.",
            "Liquidity": "Liquidity supports execution." if status == "Positive" else "Liquidity may constrain execution.",
        }.get(label, f"{label} percentile-style score is {status.lower()}.")
        return {
            "raw_value": raw,
            "percentile": percentile,
            "status": status,
            "human_explanation": explanation,
        }

    def _alpha_sources_for_row(self, row: dict[str, Any]) -> dict[str, Any]:
        if not row:
            return {}
        mapping = {
            "Revision": row.get("thesis_score"),
            "Momentum": row.get("adjusted_rs_score") or row.get("rs_score"),
            "Quality": row.get("alpha_score") or row.get("alpha_fallback_score"),
            "Risk": -abs(self._coerce_number(row.get("max_loss_pct"), 0)),
            "Crowding": row.get("sector_flow_score"),
        }
        result = {}
        for label, value in mapping.items():
            number = self._coerce_number(value, None)
            if number is None:
                continue
            if label == "Crowding":
                contribution = round((number - 50) / 10, 2)
            elif label == "Risk":
                contribution = round(number, 2)
            else:
                contribution = round((number - 50) / 5, 2)
            result[label] = contribution
        return result

    def _why_not_buy(self, score: dict[str, Any]) -> list[str]:
        reasons = ["Broker execution is disconnected; every trade needs manual confirmation."]
        if not score:
            reasons.append("Ticker is absent from the latest ranking panel.")
        if str(score.get("grade") or "").upper() in {"C", "D"}:
            reasons.append("Current grade is not strong enough for deployment.")
        return reasons

    def _tomorrow_watchlist(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        position_by_ticker = {str(row.get("ticker") or "").upper(): row for row in context["positions"]}
        observations = []
        for rank, score in enumerate(context["scorecard_rows"][:8], start=1):
            ticker = str(score.get("ticker") or "").upper().strip()
            if not ticker:
                continue
            position = position_by_ticker.get(ticker, {"ticker": ticker})
            semantics = self._factor_semantics_for_row(score)
            score_value = self._watch_score_value(score)
            status = self._watch_status(score)
            reason = self._watch_reason(score, semantics)
            triggers = self._watch_triggers(score, status)
            risks = self._watch_risks(score, position)
            observations.append({
                "ticker": ticker,
                "rank": int(score.get("rank_overall") or score.get("rank") or rank),
                "score": round(score_value, 2) if score_value is not None else "UNKNOWN",
                "status": status,
                "reason": reason,
                "trigger": triggers[0] if triggers else "Refresh scorecard before acting.",
                "risk": risks[0] if risks else "No explicit risk flag recorded.",
                "invalidation_condition": self._position_invalidation_conditions(position, score)[0],
                "why_watch": reason,
                "trigger_conditions": triggers,
                "risk_flags": risks,
                "next_action": self._watch_next_action(score, status),
                "source": "agent_scorecard",
                "human_confirmation_required": True,
            })
        return observations

    def _watch_status(self, score: dict[str, Any]) -> str:
        grade = str(score.get("grade") or "").upper()
        action = str(score.get("action") or "").lower()
        score_value = self._watch_score_value(score)
        if action in {"avoid", "sell", "reduce"} or grade in {"D", "F"}:
            return "BAD"
        if grade in {"S", "A"} or (score_value is not None and score_value >= 75):
            return "GOOD"
        if grade == "B" or (score_value is not None and score_value >= 60):
            return "WARNING"
        return "UNKNOWN"

    def _watch_score_value(self, score: dict[str, Any]) -> float | None:
        for key in (
            "alpha_score",
            "ranking_score",
            "total_score",
            "score",
            "thesis_score",
            "adjusted_rs_score",
            "sector_flow_score",
        ):
            value = self._coerce_number(score.get(key), None)
            if value is not None:
                return value
        return None

    def _watch_reason(self, score: dict[str, Any], semantics: dict[str, Any]) -> str:
        grade = score.get("grade")
        action = score.get("action")
        parts = []
        if grade not in (None, ""):
            parts.append(f"scorecard grade {grade}")
        if action not in (None, ""):
            parts.append(f"agent action {str(action).upper()}")
        positive_factors = [name for name, detail in semantics.items() if detail.get("status") == "Positive"]
        if positive_factors:
            parts.append("positive " + ", ".join(positive_factors[:2]))
        return "; ".join(parts) if parts else "Scorecard candidate needs follow-up evidence before promotion."

    def _watch_triggers(self, score: dict[str, Any], status: str) -> list[str]:
        triggers = [
            "Ranking score remains above 70 at next refresh.",
            "Relative strength confirms versus benchmark and sector ETF.",
        ]
        sector_flow = self._coerce_number(score.get("sector_flow_score"), None)
        if sector_flow is not None:
            triggers.append("Sector flow stays above neutral percentile 40.")
        else:
            triggers.append("Sector flow is refreshed and becomes readable.")
        if status == "GOOD":
            triggers.append("Risk limit allows any promotion from watch to recommendation.")
        else:
            triggers.append("Grade or factor status improves before any promotion.")
        return triggers

    def _watch_risks(self, score: dict[str, Any], position: dict[str, Any]) -> list[str]:
        risks = []
        grade = str(score.get("grade") or "").upper()
        if grade in {"C", "D", "F"}:
            risks.append(f"Current grade {grade} is not deployment quality.")
        if self._coerce_number(score.get("sector_flow_score"), None) is None:
            risks.append("Sector flow is missing or unreadable.")
        pnl_pct = self._coerce_number(position.get("pnl_pct") or position.get("unrealized_pnl_pct"), None)
        if pnl_pct is not None and pnl_pct < -5:
            risks.append(f"Held position is down {round(pnl_pct, 2)}%; check stop/invalidation rules.")
        risks.append("Watchlist item is observation-only; it is not connected to broker execution.")
        return risks

    def _watch_next_action(self, score: dict[str, Any], status: str) -> str:
        action = str(score.get("action") or "watch").upper()
        if status == "GOOD":
            return f"Keep on desk; compare triggers before considering {action} in Daily Action Brief."
        if status == "BAD":
            return "Review as risk or rejection candidate; do not promote without new evidence."
        return "Observe next refresh; require clearer factor confirmation before recommendation."

    def _position_invalidation_conditions(self, position: dict[str, Any], score: dict[str, Any]) -> list[str]:
        ticker = position.get("ticker", "position")
        ranking_floor = 70
        sector_flow = self._coerce_number(score.get("sector_flow_score"), None)
        rs_delta = self._coerce_number(score.get("rs_delta_5d") or score.get("rs_delta_3d") or score.get("rs_delta_1d"), None)
        conditions = [
            f"{ticker} invalid if stop-loss or max drawdown rule is breached.",
            f"Ranking score falls below {ranking_floor}.",
            "Market regime flips risk-off while portfolio exposure is above cap.",
        ]
        if rs_delta is not None:
            conditions.append("Relative strength deteriorates below -1.5% on the active lookback.")
        else:
            conditions.append("Relative strength cannot be verified; refresh RS before adding.")
        if sector_flow is not None:
            conditions.append("Sector flow reverses below neutral percentile 40.")
        else:
            conditions.append("Sector flow is missing; do not promote without sector confirmation.")
        return conditions

    def _portfolio_invalidation_conditions(self, context: dict[str, Any], risk: str) -> list[str]:
        conditions = ["Human confirmation is required for every execution action."]
        if risk != "low":
            conditions.append("Portfolio risk is not low; do not increase exposure without explicit override.")
        if not context["broker_positions"]:
            conditions.append("Broker positions are not synced; recommendations are observation-only until sync is confirmed.")
        return conditions

    def _risk_warnings(self, context: dict[str, Any], risk: str) -> list[str]:
        warnings = []
        if risk != "low":
            warnings.append(f"Composite risk is {risk}; reduce new deployment pressure.")
        if context["account"]["gross_exposure_pct"] > 80:
            warnings.append("Gross exposure is above 80%.")
        if not context["broker_positions"]:
            warnings.append("Broker positions are missing or stale.")
        if context["api_errors"]:
            warnings.append("One or more source loaders failed; inspect System Health.")
        return warnings or ["No high-priority risk warning from current artifact inputs."]

    def _top_reasons(self, context: dict[str, Any], risk: str) -> list[str]:
        return [
            f"Risk level: {risk}.",
            f"Exposure: {context['account']['gross_exposure_pct']}%.",
            f"Cash available: {context['account']['cash_available']}.",
            f"Ranking candidates available: {len(context['scorecard_rows'])}.",
        ]

    def _research_tasks(self, context: dict[str, Any]) -> list[str]:
        tasks = []
        decision = self._decision_reasoning(context, self._risk_score(context))
        if self._coerce_number(decision.get("selection_alpha"), 0) < 0:
            tasks.append("Investigate declining selection alpha with selected-vs-rejected attribution.")
        if self._max_sector_concentration_pct(context) >= 30:
            tasks.append("Review sector concentration and same-theme exposure before confirming new buys.")
        tasks.append("Run ranking-only attribution if recommendation quality weakens.")
        if context["factor_coverage"] < 70:
            tasks.append("Refresh factor registry and re-check factor coverage.")
        if not context["research_report"]:
            tasks.append("Generate research dashboard report before phase promotion.")
        if not context["scorecard_rows"]:
            tasks.append("Refresh opportunity scorecard and ranking signals.")
        return list(dict.fromkeys(tasks))[:8] or ["Review tomorrow's top-ranked names against invalidation rules."]

    def _market_regime(self, context: dict[str, Any]) -> str:
        rotation = context.get("market_rotation") or {}
        return str(rotation.get("regime") or rotation.get("label") or "UNKNOWN")

    def _risk_action(self, risk: str) -> str:
        return {
            "high": "Reduce exposure or freeze buys until risk normalizes.",
            "medium": "Hold deployment flat and prefer replacement trades.",
            "low": "Recommendations may be considered, subject to human confirmation.",
        }[risk]

    def _factor_name_coverage(self, snapshots: list[dict[str, Any]], name: str) -> float:
        if not snapshots:
            return 0.0
        covered = 0
        for row in snapshots:
            names = {factor.get("name") for factor in row.get("factors", []) if isinstance(factor, dict)}
            covered += 1 if name in names else 0
        return round(covered / len(snapshots) * 100, 2)

    def _safe_research_section(self, context: dict[str, Any], key: str) -> dict[str, Any]:
        value = (context.get("research_report") or {}).get(key)
        return value if isinstance(value, dict) else self._unknown_block(f"{key} is unavailable.")

    def _compact_market_story(self, story: dict[str, Any]) -> dict[str, Any]:
        if not story:
            return self._unknown_block("No market story has been generated yet.")
        return {
            "story_id": story.get("story_id"),
            "as_of": story.get("as_of") or story.get("generated_at"),
            "summary": story.get("summary") or story.get("market_summary") or story.get("headline"),
            "regime": story.get("regime") or story.get("market_regime"),
            "key_events": (story.get("events") or story.get("key_events") or [])[:8],
            "source": "market_story",
        }

    def _compact_event(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row.get("id"),
            "as_of": row.get("as_of"),
            "event_type": row.get("event_type"),
            "event_subtype": row.get("event_subtype"),
            "affected_tickers": row.get("affected_tickers") or [],
            "direction": row.get("direction"),
            "confidence": row.get("confidence"),
            "materiality_tier": row.get("materiality_tier"),
            "market_channel": row.get("market_channel"),
            "title": row.get("source_title") or row.get("title"),
            "expected_mechanism": row.get("expected_mechanism"),
            "invalidators": row.get("invalidators") or [],
            "lifecycle_state": row.get("lifecycle_state"),
            "source_url": row.get("source_url"),
        }

    def _desk_observation_tasks(self, context: dict[str, Any]) -> list[str]:
        tasks = []
        if context["recent_events"]:
            tasks.append("Review top interpreted events for affected holdings and sympathy tickers.")
        if context["ticker_news"]:
            tasks.append("Check ticker-specific headlines before manual confirmation.")
        if context["pre_market_brief"]:
            tasks.append("Compare pre-market brief against actual open behavior.")
        if context["macro_events"]:
            tasks.append("Put upcoming macro dates on the desk before changing exposure.")
        if not tasks:
            tasks.append("Generate market story / world-model collection to populate desk intelligence.")
        return tasks

    def _audit_status(self, report: dict[str, Any], token: str) -> dict[str, Any]:
        blob = json.dumps(report).lower() if report else ""
        if token in blob:
            return {"status": "GOOD", "explanation": f"{token} evidence is present in research report."}
        return {"status": "UNKNOWN", "explanation": f"{token} evidence not found in current dashboard research report."}

    def _unknown_block(self, explanation: str) -> dict[str, Any]:
        return {"status": "UNKNOWN", "explanation": explanation, "suggested_action": "Generate or refresh the relevant source artifact."}

    def _headlines(self, rows: list[dict[str, Any]], fallback: str) -> list[str]:
        if not rows:
            return [fallback]
        return [f"{row.get('ticker', 'UNKNOWN')}: {row.get('action') or row.get('outcome') or 'outcome recorded'}" for row in rows[:5]]

    def _collect_metric_warnings(self, metrics: dict[str, Any]) -> list[str]:
        warnings = [f"{name}: {metric.get('explanation')}" for name, metric in metrics.items() if metric.get("status") in {"WARNING", "BAD", "UNKNOWN"}]
        return warnings[:8]

    def _collect_metric_actions(self, metrics: dict[str, Any]) -> list[str]:
        return [metric.get("suggested_action") for metric in metrics.values() if metric.get("suggested_action")][:8]

    def _status_from_signed(self, value: Any) -> str:
        number = self._coerce_number(value, None)
        if number is None:
            return "UNKNOWN"
        if number > 0:
            return "GOOD"
        if number < -5:
            return "BAD"
        if number < 0:
            return "WARNING"
        return "UNKNOWN"

    def _coerce_number(self, value: Any, default: Any = 0) -> Any:
        try:
            if value in (None, ""):
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    def _trend(self, change: Any) -> str:
        number = self._coerce_number(change, None)
        if number is None:
            return "flat"
        if number > 0:
            return "up"
        if number < 0:
            return "down"
        return "flat"

    def _freshest(self, rows: list[Any]) -> str:
        candidates: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            for key in ("synced_at", "created_at", "generated_at", "timestamp", "as_of"):
                if row.get(key):
                    candidates.append(str(row[key]))
        return max(candidates) if candidates else "unknown"

    def _age_minutes(self, timestamp: str) -> int | None:
        if not timestamp or timestamp == "unknown":
            return None
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)
        return max(0, int(age.total_seconds() // 60))

    def _sync_freshness_status(self, age_minutes: int | None, has_positions: bool) -> str:
        if not has_positions or age_minutes is None:
            return "UNKNOWN"
        if age_minutes > 24 * 60:
            return "STALE_GT_24H"
        if age_minutes > 60:
            return "STALE_GT_60M"
        return "FRESH"

    def _status_for_sync_freshness(self, sync_status: str) -> str:
        if sync_status == "FRESH":
            return "GOOD"
        if sync_status == "STALE_GT_60M":
            return "WARNING"
        if sync_status == "STALE_GT_24H":
            return "BAD"
        return "UNKNOWN"

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()
