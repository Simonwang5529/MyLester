#!/usr/bin/env python3
"""Run a real one-month price/news backtest with leakage-aware checkpoints.

This is a live-data smoke backtest:
  - prices come from PriceService/yfinance historical OHLCV;
  - ticker news comes from Google News RSS date queries plus Yahoo Finance RSS;
  - regulatory events come from SEC EDGAR submissions;
  - signals only see prices/news with timestamps on or before the checkpoint.

RSS is not a complete paid historical-news archive, so the report includes
coverage counts and fetch errors instead of pretending silence means no news.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

from mypeice.agents.investment.agent_advice_ledger import AgentAdviceLedger
from mypeice.agents.investment.capital_flow_engine import (
    CapitalFlowEngine,
    apply_event_reaction,
)
from mypeice.agents.investment.entry_state_machine import (
    EntryStateInputs,
    evaluate_entry_state,
)
from mypeice.agents.investment.event_collector import (
    _edgar_items_from_recent,
    _sec_ticker_cik_map,
)
from mypeice.agents.investment.exit_engine import (
    ExitEngine,
    ExitEngineConfig,
    ExitPosition,
)
from mypeice.agents.investment.market_regime import RISK_ON
from mypeice.agents.investment.opportunity_evidence import (
    CandidateSource,
    OpportunityEvidence,
)
from mypeice.agents.investment.opportunity_grader import OpportunityGrader
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE
from mypeice.agents.investment.research import ResearchService
from mypeice.agents.investment.world_model_store import WorldModelStore

_SEC_USER_AGENT = "mypeice-agent/1.0 investment-research contact@example.com"
_GOOD_WORDS = (
    "beat",
    "beats",
    "raise",
    "raises",
    "raised",
    "upgrade",
    "upgraded",
    "growth",
    "strong",
    "surge",
    "record",
    "contract",
    "approval",
    "partnership",
    "launch",
)
_BAD_WORDS = (
    "miss",
    "misses",
    "cut",
    "cuts",
    "downgrade",
    "downgraded",
    "weak",
    "slump",
    "probe",
    "lawsuit",
    "delay",
    "guidance cut",
    "falls",
    "plunge",
)


@dataclass(frozen=True)
class PricePoint:
    day: date
    open: float
    close: float
    volume: int


class _HistoricalReplayPriceService:
    """PriceService-compatible adapter pinned to a historical as-of date."""

    def __init__(self, price_series: dict[str, list[PricePoint]], *, benchmark: str) -> None:
        self._price_series = price_series
        self._benchmark = benchmark.upper()
        self.as_of: date | None = None

    def set_as_of(self, as_of: date) -> None:
        self.as_of = as_of

    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]:
        start = date.fromisoformat(start_date)
        requested_end = date.fromisoformat(end_date)
        end = min(requested_end, self.as_of) if self.as_of else requested_end
        return [
            _price_point_row(point)
            for point in self._price_series.get(ticker.upper(), [])
            if start <= point.day <= end
        ]

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        symbol = ticker.upper()
        rows = [
            point
            for point in self._price_series.get(symbol, [])
            if self.as_of is None or point.day <= self.as_of
        ]
        if not rows:
            return {}
        latest = rows[-1]
        prev = rows[-2] if len(rows) >= 2 else latest
        avg_volume = statistics.mean(point.volume for point in rows[-20:]) if rows else 0.0
        change_pct = _return(prev.close, latest.close) * 100.0 if prev.close else 0.0
        return {
            "ticker": symbol,
            "price": latest.close,
            "open": latest.open,
            "close": latest.close,
            "high": max(latest.open, latest.close),
            "low": min(latest.open, latest.close),
            "volume": latest.volume,
            "avg_volume_20d": avg_volume,
            "change_pct": round(change_pct, 4),
            "as_of": latest.day.isoformat(),
        }

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        return {ticker.upper(): self.get_current_price(ticker) for ticker in tickers}


class _AgentReplayEngine:
    """Historical adapter for the agent's deterministic opportunity engines."""

    def __init__(
        self,
        price_series: dict[str, list[PricePoint]],
        *,
        benchmark: str,
    ) -> None:
        self.price_service = _HistoricalReplayPriceService(
            price_series,
            benchmark=benchmark,
        )
        self.capital_flow = CapitalFlowEngine(
            self.price_service,
            benchmark=benchmark,
        )
        self.opportunity_grader = OpportunityGrader()
        self.benchmark = benchmark.upper()

    def score(
        self,
        *,
        ticker: str,
        series: list[PricePoint],
        idx: int,
        visible_news: list[dict[str, Any]],
        avg_dollar_volume: float,
    ) -> dict[str, Any]:
        point = series[idx]
        base = _raw_checkpoint_signal(series, idx, visible_news)
        flow_as_of = series[idx - 1].day if idx > 0 else point.day
        previous_as_of = self.price_service.as_of
        try:
            self.price_service.set_as_of(flow_as_of)
            flow = self.capital_flow.analyze_many([ticker], as_of=flow_as_of.isoformat()).get(ticker, {})
            flow = apply_event_reaction(
                flow,
                market_interpretation=_market_interpretation_from_checkpoint(
                    base,
                    visible_news,
                ),
                events=[
                    {
                        "direction": _sentiment_from_event(item),
                        "event_type": _event_type(item),
                        "quality": _news_quality(item),
                    }
                    for item in visible_news
                ],
            )
            flow["as_of"] = flow_as_of.isoformat()
            flow["latest_daily_date"] = flow_as_of.isoformat()
            entry_result = evaluate_entry_state(
                _entry_state_inputs_from_checkpoint(
                    series=series,
                    idx=idx,
                    flow=flow,
                )
            )
            entry_decision = _entry_state_result_dict(entry_result)
            event_gate = _event_entry_gate(base, visible_news, flow, entry_decision)
            evidence = _opportunity_evidence_from_checkpoint(
                ticker=ticker,
                point=point,
                base=base,
                flow=flow,
                entry_result=entry_decision,
                event_gate=event_gate,
                visible_news=visible_news,
                avg_dollar_volume=avg_dollar_volume,
            )
            scorecard = self.opportunity_grader.grade(
                [evidence],
                {
                    "as_of": point.day.isoformat(),
                    "account_value": 100_000.0,
                    "cash_available": 10_000.0,
                },
            )
            graded = _graded_for_ticker(scorecard, ticker)
            decision = _decision_from_agent_engines(
                graded=graded,
                entry_result=entry_decision,
                event_gate=event_gate,
                flow=flow,
            )
            score = _agent_score(base, flow, entry_decision, graded, event_gate)
            return {
                **base,
                "decision": decision,
                "score": score,
                "agent_replay": {
                    "engines": [
                        "capital_flow_engine",
                        "entry_state_machine",
                        "opportunity_grader",
                        "event_chasing_gate",
                        "exit_engine",
                    ],
                    "capital_flow": flow,
                    "capital_flow_as_of": flow_as_of.isoformat(),
                    "entry_state_machine": entry_decision,
                    "opportunity_grade": graded,
                    "event_gate": event_gate,
                },
            }
        finally:
            self.price_service.set_as_of(previous_as_of if previous_as_of is not None else point.day)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a real last-month checkpoint backtest using live price/news interfaces."
    )
    today = datetime.now(timezone.utc).date()
    parser.add_argument("--start-date", default=(today - timedelta(days=31)).isoformat())
    parser.add_argument("--end-date", default=today.isoformat())
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--horizon-days", type=int, default=5)
    parser.add_argument("--news-window-days", type=int, default=3)
    parser.add_argument("--rebalance-days", type=int, default=5)
    parser.add_argument("--min-dollar-volume", type=float, default=5_000_000)
    parser.add_argument("--max-tickers", type=int, default=25)
    parser.add_argument(
        "--lifecycle-enabled",
        action="store_true",
        help=(
            "Simulate ticker-level repeated entry/exit lifecycle instead of "
            "independent checkpoint episodes."
        ),
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=3,
        help="Trading-day cooldown after a closed lifecycle trade before re-entry.",
    )
    parser.add_argument(
        "--lifecycle-max-holding-days",
        type=int,
        default=60,
        help=(
            "Maximum lifecycle holding days used as a safety cap. Rising positions "
            "are not forced out by the short horizon_days setting."
        ),
    )
    parser.add_argument(
        "--exit-engine-enabled",
        action="store_true",
        help="Use ExitEngine for buy_probe exits instead of fixed horizon exit.",
    )
    parser.add_argument(
        "--exit-engine-config-json",
        default="",
        help="Optional JSON object with ExitEngineConfig overrides.",
    )
    parser.add_argument(
        "--no-persist-ledgers",
        action="store_true",
        help="Run the backtest without writing world-model/advice-ledger rows.",
    )
    parser.add_argument(
        "--universe",
        default=",".join(DEFAULT_ALPHA_UNIVERSE),
        help="Comma-separated ticker universe. Defaults to repo alpha universe.",
    )
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    start = date.fromisoformat(args.start_date)
    end = date.fromisoformat(args.end_date)
    universe = tuple(
        dict.fromkeys(
            ticker.strip().upper()
            for ticker in args.universe.split(",")
            if ticker.strip()
        )
    )[: args.max_tickers]

    report = run_backtest(
        start_date=start,
        end_date=end,
        universe=universe,
        benchmark=args.benchmark.upper(),
        horizon_days=args.horizon_days,
        news_window_days=args.news_window_days,
        rebalance_days=args.rebalance_days,
        min_dollar_volume=args.min_dollar_volume,
        persist_ledgers=not args.no_persist_ledgers,
        exit_engine_enabled=args.exit_engine_enabled,
        exit_engine_config=(
            json.loads(args.exit_engine_config_json)
            if args.exit_engine_config_json
            else None
        ),
        lifecycle_enabled=args.lifecycle_enabled,
        cooldown_days=args.cooldown_days,
        lifecycle_max_holding_days=args.lifecycle_max_holding_days,
    )
    print_report(report)

    if args.json_out:
        out = Path(args.json_out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"\nFull report written: {out}")


def run_backtest(
    *,
    start_date: date,
    end_date: date,
    universe: tuple[str, ...],
    benchmark: str,
    horizon_days: int,
    news_window_days: int,
    rebalance_days: int,
    min_dollar_volume: float,
    persist_ledgers: bool = True,
    exit_engine_enabled: bool = False,
    exit_engine_config: dict[str, Any] | None = None,
    lifecycle_enabled: bool = False,
    cooldown_days: int = 3,
    lifecycle_max_holding_days: int = 60,
) -> dict[str, Any]:
    price_service = PriceService(cache_ttl_seconds=300, history_timeout_seconds=12)
    warmup_start = start_date - timedelta(days=45)
    price_series: dict[str, list[PricePoint]] = {}
    fetch_errors: dict[str, str] = {}

    for ticker in (*universe, benchmark):
        try:
            price_series[ticker] = _fetch_prices(price_service, ticker, warmup_start, end_date)
        except Exception as exc:
            fetch_errors[ticker] = f"{type(exc).__name__}: {exc}"

    trade_universe = tuple(t for t in universe if t in price_series and t != benchmark)
    news_events, news_coverage = fetch_real_events(
        trade_universe,
        start_date=start_date,
        end_date=end_date,
        timeout_seconds=10.0,
    )
    persistence = {"enabled": persist_ledgers, "world_model": {}, "advice_ledger": {}}
    event_ids_by_key: dict[str, str] = {}
    if persist_ledgers:
        world_result = persist_events_to_world_model(news_events)
        persistence["world_model"] = world_result
        event_ids_by_key = world_result.get("event_ids_by_key", {})
    news_by_ticker = _events_by_ticker(news_events)
    benchmark_by_day = {point.day: point for point in price_series.get(benchmark, [])}
    replay_engine = _AgentReplayEngine(price_series, benchmark=benchmark)
    exit_engine = (
        ExitEngine(ExitEngineConfig.from_dict(exit_engine_config))
        if exit_engine_enabled else None
    )

    trades: list[dict[str, Any]] = []
    checkpoint_rows: list[dict[str, Any]] = []
    skipped = Counter()
    if lifecycle_enabled:
        lifecycle = _run_lifecycle_backtest(
            trade_universe=trade_universe,
            price_series=price_series,
            benchmark=benchmark,
            news_by_ticker=news_by_ticker,
            benchmark_by_day=benchmark_by_day,
            start_date=start_date,
            end_date=end_date,
            rebalance_days=rebalance_days,
            news_window_days=news_window_days,
            min_dollar_volume=min_dollar_volume,
            event_ids_by_key=event_ids_by_key,
            replay_engine=replay_engine,
            exit_engine=exit_engine or ExitEngine(ExitEngineConfig.from_dict(exit_engine_config)),
            cooldown_days=cooldown_days,
            lifecycle_max_holding_days=lifecycle_max_holding_days,
        )
        trades = lifecycle["trades"]
        checkpoint_rows = lifecycle["checkpoint_rows"]
        skipped.update(lifecycle["skipped"])
    else:
        for ticker in trade_universe:
            series = price_series[ticker]
            for idx, point in enumerate(series):
                if point.day < start_date or point.day > end_date:
                    continue
                if idx < 21:
                    skipped["warmup"] += 1
                    continue
                exit_idx = idx + horizon_days
                entry_idx = idx + 1
                if exit_idx >= len(series) or entry_idx >= len(series):
                    skipped["no_forward_window"] += 1
                    continue
                avg_dollar_volume = statistics.mean(
                    p.close * p.volume for p in series[max(0, idx - 20): idx + 1]
                )
                if avg_dollar_volume < min_dollar_volume:
                    skipped["low_liquidity"] += 1
                    continue

                visible_news = _visible_news(
                    news_by_ticker.get(ticker, []),
                    checkpoint=point.day,
                    window_days=news_window_days,
                )
                signal = _score_checkpoint(
                    ticker=ticker,
                    series=series,
                    idx=idx,
                    visible_news=visible_news,
                    avg_dollar_volume=avg_dollar_volume,
                    replay_engine=replay_engine,
                )

                entry = series[entry_idx]
                benchmark_entry = benchmark_by_day.get(entry.day)
                if benchmark_entry is None:
                    skipped["missing_benchmark"] += 1
                    continue

                attribution = _checkpoint_attribution(
                    ticker=ticker,
                    checkpoint=point.day,
                    signal=signal,
                    visible_news=visible_news,
                )
                exit_result = _simulate_exit(
                    ticker=ticker,
                    series=series,
                    benchmark_series=price_series.get(benchmark, []),
                    entry_idx=entry_idx,
                    max_exit_idx=exit_idx,
                    attribution=attribution,
                    exit_engine=exit_engine,
                    events=news_by_ticker.get(ticker, []),
                )
                if exit_result is None:
                    skipped["missing_exit"] += 1
                    continue
                checkpoint_row = _build_checkpoint_row(
                    ticker=ticker,
                    checkpoint=point,
                    entry=entry,
                    exit_result=exit_result,
                    signal=signal,
                    attribution=attribution,
                    visible_news=visible_news,
                    benchmark_by_day=benchmark_by_day,
                    event_ids_by_key=event_ids_by_key,
                    source="real_month_news_backtest",
                )
                if checkpoint_row is None:
                    skipped["missing_benchmark"] += 1
                    continue
                checkpoint_rows.append(checkpoint_row)
                if signal["decision"] == "buy_probe":
                    trades.append(_trade_view(checkpoint_row))
                else:
                    skipped[f"decision:{signal['decision']}"] += 1

    if persist_ledgers:
        ledger_result = AgentAdviceLedger().record_backtest_checkpoint_rows(
            checkpoint_rows,
            source="real_month_news_backtest",
            benchmark=benchmark,
        )
        persistence["advice_ledger"] = ledger_result

    return {
        "config": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "benchmark": benchmark,
            "horizon_days": horizon_days,
            "news_window_days": news_window_days,
            "rebalance_days": rebalance_days,
            "min_dollar_volume": min_dollar_volume,
            "exit_engine_enabled": exit_engine_enabled,
            "exit_engine_config": exit_engine_config or {},
            "lifecycle_enabled": lifecycle_enabled,
            "cooldown_days": cooldown_days,
            "lifecycle_max_holding_days": lifecycle_max_holding_days,
            "universe": list(universe),
        },
        "data_sources": [
            "yfinance historical OHLCV via PriceService.get_price_range",
            "Google News RSS search with after:/before: date filters",
            "Yahoo Finance ticker RSS filtered by published_at",
            "SEC EDGAR submissions API filtered by filing date",
        ],
        "coverage": {
            **news_coverage,
            "price_tickers_ok": sorted(price_series),
            "price_fetch_errors": fetch_errors,
        },
        "persistence": _public_persistence(persistence),
        "skipped_checkpoints": dict(skipped),
        "trades": trades,
        "checkpoint_count": len(checkpoint_rows),
        "attribution": _attribution_tables(checkpoint_rows),
        "metrics": _trade_metrics(trades),
        "leakage_checks": [
            "Price features use only rows at or before checkpoint_date.",
            "News evidence is filtered to published_at <= checkpoint_date 23:59:59 UTC.",
            "Entry uses the next available trading day after checkpoint_date.",
            "Exit return uses future prices only after the signal is recorded.",
            (
                "When enabled, ExitEngine decisions use only the entry-to-current "
                "price path and post-entry visible events for that day."
            ),
            (
                "RSS coverage is reported separately; missing RSS rows are not treated "
                "as proof that no news existed."
            ),
        ],
    }


def fetch_real_events(
    tickers: tuple[str, ...],
    *,
    start_date: date,
    end_date: date,
    timeout_seconds: float,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    research = ResearchService(timeout_seconds=timeout_seconds)
    events: list[dict[str, Any]] = []
    coverage: dict[str, dict[str, Any]] = {}
    with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
        for ticker in tickers:
            google_items, google_status = _fetch_google_news(
                client, research, ticker, start_date, end_date
            )
            events.extend(google_items)
            coverage[f"google_news:{ticker}"] = {
                "status": google_status,
                "count": len(google_items),
            }

            yahoo_items, yahoo_status = _fetch_yahoo_news(
                client, research, ticker, start_date, end_date
            )
            events.extend(yahoo_items)
            coverage[f"yahoo_finance:{ticker}"] = {
                "status": yahoo_status,
                "count": len(yahoo_items),
            }

        edgar_items, edgar_coverage = _fetch_edgar_events(
            client, tickers, start_date, end_date
        )
        events.extend(edgar_items)
        coverage.update(edgar_coverage)

    deduped = _dedupe_events(events)
    ok = [key for key, row in coverage.items() if row["status"] == "ok"]
    empty = [key for key, row in coverage.items() if row["status"] == "empty"]
    failed = [key for key, row in coverage.items() if row["status"].startswith("error")]
    return deduped, {
        "news_events_raw": len(events),
        "news_events_deduped": len(deduped),
        "news_sources_ok": len(ok),
        "news_sources_empty": len(empty),
        "news_sources_failed": len(failed),
        "failed_news_sources": [
            {"source": key, "error": coverage[key]["status"]} for key in failed
        ],
        "per_news_source": coverage,
    }


def _fetch_google_news(
    client: httpx.Client,
    research: ResearchService,
    ticker: str,
    start_date: date,
    end_date: date,
) -> tuple[list[dict[str, Any]], str]:
    before = (end_date + timedelta(days=1)).isoformat()
    query = f"{ticker} stock news after:{start_date.isoformat()} before:{before}"
    url = (
        "https://news.google.com/rss/search?"
        f"q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    )
    try:
        response = client.get(url)
        response.raise_for_status()
        items = research._parse_rss(  # noqa: SLF001
            response.text,
            "google_news",
            datetime.combine(start_date, time.min, tzinfo=timezone.utc),
        )
    except Exception as exc:
        return [], f"error:{type(exc).__name__}"
    out = []
    for item in items:
        published = _parse_any_datetime(item.get("published_at"))
        if published is not None and published.date() > end_date:
            continue
        item["primary_ticker"] = ticker
        item["collection_source"] = "google_news_historical_rss"
        out.append(item)
    return out, "ok" if out else "empty"


def _fetch_yahoo_news(
    client: httpx.Client,
    research: ResearchService,
    ticker: str,
    start_date: date,
    end_date: date,
) -> tuple[list[dict[str, Any]], str]:
    url = (
        "https://feeds.finance.yahoo.com/rss/2.0/headline?"
        f"s={quote_plus(ticker)}&region=US&lang=en-US"
    )
    try:
        response = client.get(url)
        response.raise_for_status()
        items = research._parse_rss(  # noqa: SLF001
            response.text,
            "yahoo_finance",
            datetime.combine(start_date, time.min, tzinfo=timezone.utc),
        )
    except Exception as exc:
        return [], f"error:{type(exc).__name__}"
    out = []
    for item in items:
        published = _parse_any_datetime(item.get("published_at"))
        if published is not None and published.date() > end_date:
            continue
        item["primary_ticker"] = ticker
        item["collection_source"] = "yahoo_finance_rss"
        out.append(item)
    return out, "ok" if out else "empty"


def _fetch_edgar_events(
    client: httpx.Client,
    tickers: tuple[str, ...],
    start_date: date,
    end_date: date,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    coverage: dict[str, dict[str, Any]] = {}
    try:
        headers = {"User-Agent": _SEC_USER_AGENT}
        sec_client = httpx.Client(
            timeout=client.timeout,
            follow_redirects=True,
            headers=headers,
        )
        cik_map = _sec_ticker_cik_map(sec_client)
    except Exception as exc:
        for ticker in tickers:
            coverage[f"edgar:{ticker}"] = {
                "status": f"error:{type(exc).__name__}",
                "count": 0,
            }
        return [], coverage

    try:
        for ticker in tickers:
            cik = cik_map.get(ticker)
            if cik is None:
                coverage[f"edgar:{ticker}"] = {"status": "error:CIKNotFound", "count": 0}
                continue
            try:
                response = sec_client.get(f"https://data.sec.gov/submissions/CIK{cik}.json")
                response.raise_for_status()
                recent = response.json().get("filings", {}).get("recent", {})
            except Exception as exc:
                coverage[f"edgar:{ticker}"] = {
                    "status": f"error:{type(exc).__name__}",
                    "count": 0,
                }
                continue

            ticker_items: list[dict[str, Any]] = []
            for form_type, event_type, source_label in (
                ("8-K", "sec_filing", "edgar_8k"),
                ("4", "insider_trade", "edgar_form4"),
            ):
                items, _warnings = _edgar_items_from_recent(
                    ticker=ticker,
                    cik=cik,
                    recent=recent,
                    form_type=form_type,
                    event_type=event_type,
                    source_label=source_label,
                    cutoff=start_date,
                    max_items=20,
                )
                ticker_items.extend(
                    item for item in items
                    if start_date <= date.fromisoformat(str(item["filing_date"])[:10]) <= end_date
                )
            events.extend(ticker_items)
            coverage[f"edgar:{ticker}"] = {
                "status": "ok" if ticker_items else "empty",
                "count": len(ticker_items),
            }
    finally:
        sec_client.close()

    return events, coverage


def _fetch_prices(
    price_service: PriceService,
    ticker: str,
    start_date: date,
    end_date: date,
) -> list[PricePoint]:
    rows = price_service.get_price_range(ticker, start_date.isoformat(), end_date.isoformat())
    points = [
        PricePoint(
            day=date.fromisoformat(str(row["date"])[:10]),
            open=float(row.get("open") or row["close"]),
            close=float(row["close"]),
            volume=int(row.get("volume") or 0),
        )
        for row in rows
        if row.get("date") and row.get("close")
    ]
    points.sort(key=lambda point: point.day)
    if len(points) < 10:
        raise ValueError(f"too few price rows for {ticker}: {len(points)}")
    return points


def _score_checkpoint(
    *,
    ticker: str,
    series: list[PricePoint],
    idx: int,
    visible_news: list[dict[str, Any]],
    avg_dollar_volume: float,
    replay_engine: _AgentReplayEngine,
) -> dict[str, Any]:
    return replay_engine.score(
        ticker=ticker,
        series=series,
        idx=idx,
        visible_news=visible_news,
        avg_dollar_volume=avg_dollar_volume,
    )


def _raw_checkpoint_signal(
    series: list[PricePoint],
    idx: int,
    visible_news: list[dict[str, Any]],
) -> dict[str, Any]:
    point = series[idx]
    ret_5d = _return(series[idx - 5].close, point.close) if idx >= 5 else 0.0
    ret_21d = _return(series[idx - 21].close, point.close)
    avg_vol_20d = statistics.mean(p.volume for p in series[max(0, idx - 20): idx + 1])
    vol_ratio = point.volume / avg_vol_20d if avg_vol_20d else 1.0

    bullish_news = 0
    bearish_news = 0
    regulatory = 0
    for item in visible_news:
        text = f"{item.get('title', '')} {item.get('summary', '')}".lower()
        bullish_news += int(any(word in text for word in _GOOD_WORDS))
        bearish_news += int(any(word in text for word in _BAD_WORDS))
        regulatory += int(str(item.get("collection_source", "")).startswith("edgar"))

    price_score = 0
    if ret_5d >= 0.03:
        price_score += 1
    if ret_21d >= 0.08:
        price_score += 1
    if vol_ratio >= 1.4:
        price_score += 1
    if ret_5d <= -0.04:
        price_score -= 1
    if ret_21d <= -0.10:
        price_score -= 1

    news_score = min(2, bullish_news) - min(2, bearish_news) + min(1, regulatory)
    score = price_score + news_score
    if score >= 3:
        decision = "buy_probe"
    elif score <= -2:
        decision = "avoid"
    else:
        decision = "watch"

    return {
        "decision": decision,
        "score": score,
        "raw_score": score,
        "raw_decision": decision,
        "price_features": {
            "return_5d": round(ret_5d, 6),
            "return_21d": round(ret_21d, 6),
            "volume_ratio_20d": round(vol_ratio, 4),
        },
        "news_counts": {
            "visible": len(visible_news),
            "bullish": bullish_news,
            "bearish": bearish_news,
            "regulatory": regulatory,
        },
    }


def _entry_state_result_dict(result: Any) -> dict[str, Any]:
    return {
        "state": str(result.state),
        "deployment_limit": float(result.deployment_limit),
        "action": str(result.action),
        "entry_score": float(result.entry_score),
        "downgrade_reason": result.downgrade_reason,
    }


def _market_interpretation_from_checkpoint(
    signal: dict[str, Any],
    visible_news: list[dict[str, Any]],
) -> dict[str, Any]:
    counts = signal.get("news_counts") or {}
    ret_1d = float((signal.get("price_features") or {}).get("return_5d") or 0.0)
    if counts.get("bullish", 0) and ret_1d >= 0:
        surprise = "positive_fundamental_positive_price_reaction"
    elif counts.get("bullish", 0) and ret_1d < -0.02:
        surprise = "positive_fundamental_negative_price_reaction"
    elif counts.get("bearish", 0) and ret_1d >= 0:
        surprise = "negative_fundamental_positive_price_reaction"
    else:
        surprise = "neutral_reaction"
    return {
        "surprise_profile": surprise,
        "dominant_event_type": _dominant_event_type(visible_news),
        "news_quality": _aggregate_news_quality(visible_news),
    }


def _entry_state_inputs_from_checkpoint(
    *,
    series: list[PricePoint],
    idx: int,
    flow: dict[str, Any],
) -> EntryStateInputs:
    point = series[idx]
    closes = [row.close for row in series[max(0, idx - 20):idx + 1]]
    avg_20 = statistics.mean(closes) if closes else point.close
    ret_5d = _return(series[idx - 5].close, point.close) if idx >= 5 else 0.0
    pullback_from_20d_high = 0.0
    if closes:
        high_20 = max(closes)
        pullback_from_20d_high = _return(high_20, point.close) if high_20 else 0.0
    recovery_score = max(
        0.0,
        min(
            100.0,
            50.0
            + ret_5d * 350.0
            + (20.0 if point.close >= avg_20 else -10.0)
            + max(-20.0, pullback_from_20d_high * -150.0),
        ),
    )
    components = flow.get("components") if isinstance(flow.get("components"), dict) else {}
    vwap_distance = _return(avg_20, point.close) if avg_20 else 0.0
    return EntryStateInputs(
        flow_score=float(flow.get("score") or 50.0),
        relative_strength_score=float(
            components.get("relative_strength")
            or flow.get("relative_strength_score")
            or 50.0
        ),
        relative_volume_score=float(
            components.get("relative_volume")
            or components.get("volume_confirmation")
            or flow.get("volume_score")
            or 50.0
        ),
        recovery_score=round(recovery_score, 1),
        price_above_vwap=point.close >= avg_20,
        vwap_distance_pct=vwap_distance,
        orb_breakout=ret_5d >= 0.03 and point.close >= avg_20,
        minutes_above_vwap=60.0 if point.close >= avg_20 else 0.0,
        sector_rotation_score=float(
            components.get("sector_rotation")
            or components.get("theme_rotation")
            or flow.get("theme_rotation_score")
            or 50.0
        ),
        portfolio_value=100_000.0,
    )


def _event_entry_gate(
    signal: dict[str, Any],
    visible_news: list[dict[str, Any]],
    flow: dict[str, Any],
    entry_result: dict[str, Any],
) -> dict[str, Any]:
    features = signal.get("price_features") or {}
    ret_5d = float(features.get("return_5d") or 0.0)
    ret_21d = float(features.get("return_21d") or 0.0)
    vol_ratio = float(features.get("volume_ratio_20d") or 1.0)
    flow_score = float(flow.get("score") or 50.0)
    event_type = _dominant_event_type(visible_news)
    quality = _aggregate_news_quality(visible_news)
    flow_gate = _flow_gate(flow)
    entry_state = str(entry_result.get("state") or "INVALID")
    hard_blocks: list[str] = []
    soft_blocks: list[str] = []
    if event_type == "market_chatter" and ret_5d > 0.08:
        hard_blocks.append("market_chatter_chase")
    if ret_21d > 0.30 and vol_ratio < 1.5:
        hard_blocks.append("extended_without_volume_confirmation")
    if (
        event_type == "market_chatter"
        and quality == "medium"
        and (flow_score < 80.0 or vol_ratio < 1.2)
    ):
        hard_blocks.append("medium_quality_chatter_needs_stronger_flow")
    if quality in {"none", "low"} and event_type == "market_chatter":
        soft_blocks.append("low_quality_chatter")
    if flow_gate["allowed_action"] == "validate_first":
        hard_blocks.append(flow_gate["gate"])
    if entry_state not in {"PROBE", "CONFIRMED", "SCALE"}:
        hard_blocks.append(f"entry_state_{entry_state.lower()}")
    if quality == "high" and ret_21d > 0.35 and vol_ratio >= 1.5:
        soft_blocks.append("high_quality_but_extended")
    allowed = not hard_blocks
    return {
        "allowed": allowed,
        "gate": "probe_allowed" if allowed else "validate_first",
        "allowed_action": "probe" if allowed else "watch",
        "hard_blocks": hard_blocks,
        "soft_blocks": soft_blocks,
        "chasing_penalty_bucket": _chasing_penalty_bucket(ret_5d, ret_21d, vol_ratio),
        "event_type": event_type,
        "news_quality": quality,
        "flow_gate": flow_gate,
        "reason": (
            "Agent replay gates approve probe."
            if allowed
            else "; ".join(hard_blocks[:4])
        ),
    }


def _flow_gate(flow: dict[str, Any]) -> dict[str, Any]:
    score = float(flow.get("score") or 50.0)
    verdict = str(flow.get("verdict") or "unknown")
    if flow.get("event_reaction_hard_block") is True:
        return {
            "gate": "event_rejected_by_price",
            "allowed_action": "validate_first",
            "rank": 0,
        }
    if verdict in {"distribution", "outflow"}:
        return {"gate": "blocked", "allowed_action": "validate_first", "rank": 0}
    if score >= 85.0:
        return {"gate": "scale_allowed", "allowed_action": "scale", "rank": 3}
    if score >= 70.0:
        return {"gate": "probe_allowed", "allowed_action": "probe", "rank": 2}
    if score >= 60.0:
        return {"gate": "validate_first", "allowed_action": "validate_first", "rank": 1}
    return {"gate": "validate_only", "allowed_action": "validate_first", "rank": 0}


def _chasing_penalty_bucket(ret_5d: float, ret_21d: float, vol_ratio: float) -> str:
    if ret_21d > 0.35 and vol_ratio < 1.5:
        return "severe_21d_extension_no_volume"
    if ret_5d > 0.12 and vol_ratio < 1.2:
        return "severe_5d_extension_no_volume"
    if ret_21d > 0.30:
        return "extended_21d"
    if ret_5d > 0.08:
        return "extended_5d"
    return "none"


def _opportunity_evidence_from_checkpoint(
    *,
    ticker: str,
    point: PricePoint,
    base: dict[str, Any],
    flow: dict[str, Any],
    entry_result: dict[str, Any],
    event_gate: dict[str, Any],
    visible_news: list[dict[str, Any]],
    avg_dollar_volume: float,
) -> OpportunityEvidence:
    features = base.get("price_features") or {}
    quality = _aggregate_news_quality(visible_news)
    event_type = _dominant_event_type(visible_news)
    catalyst_score = _catalyst_score(visible_news, base)
    flow_score = float(flow.get("score") or 50.0)
    rs_score = float(flow.get("relative_strength_score") or 50.0)
    rs_class = _rs_class_from_flow(flow)
    entry_state = str(entry_result.get("state") or "INVALID").lower()
    entry_price = point.close
    stop_price = entry_price * 0.92 if entry_price > 0 else None
    thesis_score = _thesis_score_from_checkpoint(
        base=base,
        flow=flow,
        entry_result=entry_result,
        event_gate=event_gate,
        visible_news=visible_news,
        catalyst_score=catalyst_score,
        rs_score=rs_score,
        flow_score=flow_score,
    )
    return OpportunityEvidence(
        ticker=ticker,
        sources=_candidate_sources_for_evidence(visible_news, quality, event_type),
        portfolio_role="new_candidate",
        holding_horizon="days",
        current_weight_pct=0.0,
        market_regime=RISK_ON if flow_score >= 70.0 else "Neutral",
        session_state="regular_intraday",
        rs_rank=1 if rs_score >= 80 else 6 if rs_score >= 65 else 20,
        rs_class=rs_class,
        rs_score=rs_score,
        trend_1w_pct=float(features.get("return_5d") or 0.0) * 100.0,
        trend_1m_pct=float(features.get("return_21d") or 0.0) * 100.0,
        planner_label="long_candidate" if event_gate.get("allowed") else "watch_only",
        entry_state=entry_state,
        alpha_score=None,
        prediction_confidence=None,
        catalyst_score=catalyst_score,
        catalyst_freshness_hours=24.0 if visible_news else None,
        catalyst_type=event_type if visible_news else "technical",
        event_ids=[],
        liquidity_score=_liquidity_score(avg_dollar_volume),
        avg_dollar_volume=avg_dollar_volume,
        volatility_score=65.0,
        entry_price=entry_price,
        stop_price=stop_price,
        sector_flow_score=float(flow.get("theme_rotation_score") or 50.0),
        adjusted_rs_score=rs_score,
        alpha_fallback_score=_alpha_fallback_score(base, flow, event_gate),
        thesis_score=thesis_score,
        thesis_confidence=_thesis_confidence(visible_news, quality, event_type, flow_score, rs_score),
        thesis_recommendation=_thesis_recommendation(thesis_score),
        rank_reason=[
            f"flow={flow.get('verdict', 'unknown')} score={flow_score:.1f}",
            f"entry_state={entry_state}",
            f"event_gate={event_gate.get('gate')}",
        ],
    )


def _candidate_sources_for_evidence(
    visible_news: list[dict[str, Any]],
    quality: str,
    event_type: str,
) -> list[CandidateSource]:
    sources = [
        CandidateSource(
            source="world_model" if visible_news else "alpha_radar",
            reason=f"{quality} {event_type} evidence in historical replay",
            confidence={"high": 0.9, "medium": 0.7, "low": 0.45, "none": 0.35}.get(quality, 0.4),
        )
    ]
    if visible_news:
        sources.append(
            CandidateSource(
                source="theme_event",
                reason="real historical news event visible at checkpoint",
                confidence=0.7,
            )
        )
    return sources


def _catalyst_score(visible_news: list[dict[str, Any]], signal: dict[str, Any]) -> float:
    quality = _aggregate_news_quality(visible_news)
    event_type = _dominant_event_type(visible_news)
    score = {"high": 55.0, "medium": 42.0, "low": 25.0, "none": 10.0}.get(quality, 20.0)
    if event_type in {"official_or_regulatory", "fundamental_revision", "commercial_catalyst"}:
        score += 15.0
    counts = signal.get("news_counts") or {}
    score += min(2, int(counts.get("bullish") or 0)) * 8.0
    score -= min(2, int(counts.get("bearish") or 0)) * 12.0
    return round(max(0.0, min(100.0, score)), 1)


def _thesis_score_from_checkpoint(
    *,
    base: dict[str, Any],
    flow: dict[str, Any],
    entry_result: dict[str, Any],
    event_gate: dict[str, Any],
    visible_news: list[dict[str, Any]],
    catalyst_score: float,
    rs_score: float,
    flow_score: float,
) -> float:
    quality = _aggregate_news_quality(visible_news)
    quality_bonus = {"high": 10.0, "medium": 6.0, "low": 2.0, "none": -6.0}.get(quality, 0.0)
    event_type = _dominant_event_type(visible_news)
    event_bonus = 6.0 if event_type in {"official_or_regulatory", "fundamental_revision", "commercial_catalyst"} else 0.0
    state = str(entry_result.get("state") or "").lower()
    state_bonus = {"confirmed": 8.0, "scale": 8.0, "constructive": 4.0, "probe": 2.0, "invalid": -10.0}.get(state, 0.0)
    gate_penalty = -8.0 if not event_gate.get("allowed") else 0.0
    score = (
        50.0
        + (flow_score - 50.0) * 0.20
        + (rs_score - 50.0) * 0.24
        + (catalyst_score - 50.0) * 0.22
        + quality_bonus
        + event_bonus
        + state_bonus
        + gate_penalty
    )
    return round(max(0.0, min(100.0, score)), 1)


def _thesis_confidence(
    visible_news: list[dict[str, Any]],
    quality: str,
    event_type: str,
    flow_score: float,
    rs_score: float,
) -> float:
    base = {"high": 0.85, "medium": 0.7, "low": 0.5, "none": 0.3}.get(quality, 0.4)
    if event_type in {"official_or_regulatory", "fundamental_revision", "commercial_catalyst"}:
        base += 0.08
    if flow_score >= 70:
        base += 0.05
    if rs_score >= 70:
        base += 0.05
    if len(visible_news) >= 3:
        base += 0.05
    return round(max(0.0, min(1.0, base)), 3)


def _thesis_recommendation(thesis_score: float) -> str:
    if thesis_score >= 70.0:
        return "promote"
    if thesis_score >= 55.0:
        return "monitor"
    return "defer"


def _rs_class_from_flow(flow: dict[str, Any]) -> str:
    verdict = str(flow.get("verdict") or "")
    score = float(flow.get("relative_strength_score") or flow.get("score") or 50.0)
    if verdict in {"distribution", "outflow"} and score <= 45.0:
        return "rejected"
    if score >= 75.0:
        return "strong"
    if score >= 58.0:
        return "neutral"
    if score >= 42.0:
        return "weak"
    return "rejected"


def _liquidity_score(avg_dollar_volume: float) -> float:
    if avg_dollar_volume >= 100_000_000:
        return 90.0
    if avg_dollar_volume >= 25_000_000:
        return 75.0
    if avg_dollar_volume >= 5_000_000:
        return 55.0
    return 25.0


def _alpha_fallback_score(
    signal: dict[str, Any],
    flow: dict[str, Any],
    event_gate: dict[str, Any],
) -> float:
    raw_score = float(signal.get("raw_score") or signal.get("score") or 0.0)
    flow_score = float(flow.get("score") or 50.0)
    penalty = 15.0 if event_gate.get("chasing_penalty_bucket") != "none" else 0.0
    score = 45.0 + raw_score * 8.0 + (flow_score - 50.0) * 0.35 - penalty
    return round(max(0.0, min(100.0, score)), 1)


def _graded_for_ticker(scorecard: Any, ticker: str) -> dict[str, Any]:
    for bucket in (
        scorecard.s_opportunities,
        scorecard.a_opportunities,
        scorecard.b_opportunities,
        scorecard.c_watch,
    ):
        for opp in bucket:
            if opp.ticker.upper() == ticker.upper():
                return {
                    "grade": opp.grade,
                    "action": opp.action,
                    "target_position_pct": opp.target_position_pct,
                    "thesis_score": opp.thesis_score,
                    "thesis_confidence": opp.thesis_confidence,
                    "thesis_recommendation": opp.thesis_recommendation,
                    "rules_fired": list(opp.rules_fired),
                    "why": list(opp.why),
                    "why_not_higher": opp.why_not_higher,
                    "missing_evidence": list(opp.missing_evidence),
                    "contra_evidence": list(opp.contra_evidence),
                }
    return {
        "grade": "C",
        "action": "watch",
        "target_position_pct": 0.0,
        "thesis_score": None,
        "thesis_confidence": None,
        "thesis_recommendation": "defer",
        "rules_fired": [],
        "why": [],
        "why_not_higher": "not surfaced by opportunity grader",
        "missing_evidence": [],
        "contra_evidence": [],
    }


def _decision_from_agent_engines(
    *,
    graded: dict[str, Any],
    entry_result: dict[str, Any],
    event_gate: dict[str, Any],
    flow: dict[str, Any],
) -> str:
    if not event_gate.get("allowed"):
        return "avoid" if "blocked" in event_gate.get("hard_blocks", []) else "watch"
    if graded.get("action") in {"deploy", "probe"} and entry_result.get("action") in {
        "deploy_probe",
        "deploy_confirmed",
        "deploy_scale",
    }:
        return "buy_probe"
    if str(flow.get("verdict") or "") in {"distribution", "outflow"}:
        return "avoid"
    return "watch"


def _agent_score(
    signal: dict[str, Any],
    flow: dict[str, Any],
    entry_result: dict[str, Any],
    graded: dict[str, Any],
    event_gate: dict[str, Any],
) -> float:
    grade_score = {"S": 4.0, "A": 3.0, "B": 2.0, "C": 0.5}.get(str(graded.get("grade")), 0.0)
    flow_component = (float(flow.get("score") or 50.0) - 50.0) / 12.5
    entry_component = (float(entry_result.get("entry_score") or 50.0) - 50.0) / 12.5
    raw_component = float(signal.get("raw_score") or 0.0)
    penalty = 2.0 if not event_gate.get("allowed") else 0.0
    return round(raw_component + grade_score + flow_component + entry_component - penalty, 3)


def _visible_news(
    events: list[dict[str, Any]],
    *,
    checkpoint: date,
    window_days: int,
) -> list[dict[str, Any]]:
    start = datetime.combine(
        checkpoint - timedelta(days=window_days),
        time.min,
        tzinfo=timezone.utc,
    )
    end = datetime.combine(checkpoint, time.max, tzinfo=timezone.utc)
    visible = []
    for event in events:
        published = _parse_any_datetime(event.get("published_at"))
        if published is None:
            continue
        if start <= published <= end:
            visible.append(event)
    visible.sort(key=lambda item: str(item.get("published_at") or ""), reverse=True)
    return visible


def _events_by_ticker(events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        ticker = str(event.get("primary_ticker") or "").upper()
        if ticker:
            out.setdefault(ticker, []).append(event)
    return out


def _run_lifecycle_backtest(
    *,
    trade_universe: tuple[str, ...],
    price_series: dict[str, list[PricePoint]],
    benchmark: str,
    news_by_ticker: dict[str, list[dict[str, Any]]],
    benchmark_by_day: dict[date, PricePoint],
    start_date: date,
    end_date: date,
    rebalance_days: int,
    news_window_days: int,
    min_dollar_volume: float,
    event_ids_by_key: dict[str, str],
    replay_engine: _AgentReplayEngine,
    exit_engine: ExitEngine,
    cooldown_days: int,
    lifecycle_max_holding_days: int,
) -> dict[str, Any]:
    trades: list[dict[str, Any]] = []
    checkpoint_rows: list[dict[str, Any]] = []
    skipped = Counter()

    for ticker in trade_universe:
        series = price_series[ticker]
        events = news_by_ticker.get(ticker, [])
        open_position: dict[str, Any] | None = None
        cooldown_until: date | None = None
        next_rebalance_offset = 0

        for idx, point in enumerate(series):
            if point.day < start_date or point.day > end_date:
                continue
            if idx < 21:
                skipped["warmup"] += 1
                continue

            if open_position is not None:
                exit_result = _evaluate_open_lifecycle_position(
                    ticker=ticker,
                    position_state=open_position,
                    current_idx=idx,
                    series=series,
                    benchmark_series=price_series.get(benchmark, []),
                    events=events,
                    exit_engine=exit_engine,
                )
                if exit_result and exit_result["exit_decision"] in {"sell", "time_exit"}:
                    checkpoint_row = _build_checkpoint_row(
                        ticker=ticker,
                        checkpoint=open_position["checkpoint"],
                        entry=open_position["entry"],
                        exit_result=exit_result,
                        signal=open_position["signal"],
                        attribution=open_position["attribution"],
                        visible_news=open_position["visible_news"],
                        benchmark_by_day=benchmark_by_day,
                        event_ids_by_key=event_ids_by_key,
                        source="real_month_news_backtest:lifecycle",
                    )
                    if checkpoint_row is not None:
                        checkpoint_rows.append(checkpoint_row)
                        trades.append(_trade_view(checkpoint_row))
                    cooldown_until = _cooldown_until(
                        series=series,
                        current_idx=idx,
                        trigger=str(exit_result.get("exit_trigger") or ""),
                        base_days=cooldown_days,
                    )
                    open_position = None
                elif exit_result and exit_result["profit_protection_hit"]:
                    open_position["profit_protection_taken"] = True
                    open_position["trim_then_final_exit"] = True
                    open_position["existing_stop"] = (
                        (exit_result.get("decision_evidence") or {}).get("new_stop")
                        or open_position.get("existing_stop")
                    )
                continue

            if cooldown_until is not None and point.day <= cooldown_until:
                skipped["cooldown"] += 1
                continue
            if idx < next_rebalance_offset:
                continue
            next_rebalance_offset = idx + max(1, rebalance_days)

            entry_idx = idx + 1
            if entry_idx >= len(series):
                skipped["no_forward_window"] += 1
                continue
            avg_dollar_volume = statistics.mean(
                p.close * p.volume for p in series[max(0, idx - 20): idx + 1]
            )
            if avg_dollar_volume < min_dollar_volume:
                skipped["low_liquidity"] += 1
                continue

            visible_news = _visible_news(
                events,
                checkpoint=point.day,
                window_days=news_window_days,
            )
            signal = _score_checkpoint(
                ticker=ticker,
                series=series,
                idx=idx,
                visible_news=visible_news,
                avg_dollar_volume=avg_dollar_volume,
                replay_engine=replay_engine,
            )
            attribution = _checkpoint_attribution(
                ticker=ticker,
                checkpoint=point.day,
                signal=signal,
                visible_news=visible_news,
            )
            if signal["decision"] != "buy_probe":
                skipped[f"decision:{signal['decision']}"] += 1
                exit_idx = min(idx + max(1, rebalance_days), len(series) - 1)
                checkpoint_row = _build_checkpoint_row(
                    ticker=ticker,
                    checkpoint=point,
                    entry=series[entry_idx],
                    exit_result=_fixed_exit_result(
                        entry=series[entry_idx],
                        exit_point=series[exit_idx],
                    ),
                    signal=signal,
                    attribution=attribution,
                    visible_news=visible_news,
                    benchmark_by_day=benchmark_by_day,
                    event_ids_by_key=event_ids_by_key,
                    source="real_month_news_backtest:lifecycle",
                )
                if checkpoint_row is not None:
                    checkpoint_rows.append(checkpoint_row)
                continue

            entry = series[entry_idx]
            benchmark_entry = benchmark_by_day.get(entry.day)
            if benchmark_entry is None:
                skipped["missing_benchmark"] += 1
                continue
            open_position = {
                "checkpoint": point,
                "checkpoint_idx": idx,
                "entry": entry,
                "entry_idx": entry_idx,
                "signal": signal,
                "attribution": attribution,
                "visible_news": visible_news,
                "existing_stop": None,
                "profit_protection_taken": False,
                "trim_then_final_exit": False,
                "max_holding_days": max(1, lifecycle_max_holding_days),
            }

        if open_position is not None:
            final_idx = min(
                len(series) - 1,
                max(i for i, row in enumerate(series) if row.day <= end_date),
            )
            exit_result = _mark_open_lifecycle_position(
                ticker=ticker,
                position_state=open_position,
                current_idx=final_idx,
                series=series,
                benchmark_series=price_series.get(benchmark, []),
                events=events,
                exit_engine=exit_engine,
            )
            checkpoint_row = _build_checkpoint_row(
                ticker=ticker,
                checkpoint=open_position["checkpoint"],
                entry=open_position["entry"],
                exit_result=exit_result,
                signal=open_position["signal"],
                attribution=open_position["attribution"],
                visible_news=open_position["visible_news"],
                benchmark_by_day=benchmark_by_day,
                event_ids_by_key=event_ids_by_key,
                source="real_month_news_backtest:lifecycle",
            )
            if checkpoint_row is not None:
                checkpoint_rows.append(checkpoint_row)
                trades.append(_trade_view(checkpoint_row))

    return {
        "trades": trades,
        "checkpoint_rows": checkpoint_rows,
        "skipped": dict(skipped),
    }


def _evaluate_open_lifecycle_position(
    *,
    ticker: str,
    position_state: dict[str, Any],
    current_idx: int,
    series: list[PricePoint],
    benchmark_series: list[PricePoint],
    events: list[dict[str, Any]],
    exit_engine: ExitEngine,
) -> dict[str, Any] | None:
    entry = position_state["entry"]
    entry_idx = int(position_state["entry_idx"])
    if current_idx < entry_idx:
        return None
    max_idx = min(
        len(series) - 1,
        entry_idx + int(position_state.get("max_holding_days") or 60),
    )
    capped_idx = min(current_idx, max_idx)
    hold_points = series[entry_idx:capped_idx + 1]
    if not hold_points:
        return None
    position = ExitPosition(
        ticker=ticker,
        entry_date=entry.day,
        entry_price=entry.open or entry.close,
        event_type=position_state["attribution"].get("event_type") or "market_chatter",
        news_quality=position_state["attribution"].get("news_quality") or "unknown",
        entry_state=position_state["attribution"].get("entry_state") or "PROBE",
        position_role="active_profit",
        max_holding_days=int(position_state.get("max_holding_days") or 60),
    )
    current = hold_points[-1]
    decision = exit_engine.evaluate(
        position,
        price_path=[_price_point_row(row) for row in hold_points],
        benchmark_path=[
            _price_point_row(row)
            for row in benchmark_series
            if entry.day <= row.day <= current.day
        ],
        events=_post_entry_events_for_exit(events, entry_date=entry.day, current_date=current.day),
        existing_stop=position_state.get("existing_stop"),
        profit_protection_taken=bool(position_state.get("profit_protection_taken")),
    )
    if decision.new_stop is not None:
        position_state["existing_stop"] = decision.new_stop
    result = _exit_engine_result(
        decision=decision.to_dict(),
        entry=entry,
        exit_point=current,
    )
    result["trim_then_final_exit"] = bool(position_state.get("trim_then_final_exit"))
    return result


def _mark_open_lifecycle_position(
    *,
    ticker: str,
    position_state: dict[str, Any],
    current_idx: int,
    series: list[PricePoint],
    benchmark_series: list[PricePoint],
    events: list[dict[str, Any]],
    exit_engine: ExitEngine,
) -> dict[str, Any]:
    result = _evaluate_open_lifecycle_position(
        ticker=ticker,
        position_state=position_state,
        current_idx=current_idx,
        series=series,
        benchmark_series=benchmark_series,
        events=events,
        exit_engine=exit_engine,
    )
    if result is None:
        return _fixed_exit_result(entry=position_state["entry"], exit_point=series[current_idx])
    result["exit_trigger"] = "end_mark"
    result["exit_decision"] = "mark_to_market"
    result["time_stop_hit"] = False
    result["decision_evidence"] = {
        **(result.get("decision_evidence") or {}),
        "trigger": "end_mark",
        "decision": "mark_to_market",
    }
    return result


def _cooldown_until(
    *,
    series: list[PricePoint],
    current_idx: int,
    trigger: str,
    base_days: int,
) -> date:
    multiplier = {
        "hard_stop": 2,
        "thesis_invalidation": 4,
        "time_stop": 1,
        "trailing_stop": 1,
        "market_failure": 2,
    }.get(trigger, 1)
    cooldown = max(1, int(base_days) * multiplier)
    target_idx = min(len(series) - 1, current_idx + cooldown)
    return series[target_idx].day


def _build_checkpoint_row(
    *,
    ticker: str,
    checkpoint: PricePoint,
    entry: PricePoint,
    exit_result: dict[str, Any],
    signal: dict[str, Any],
    attribution: dict[str, Any],
    visible_news: list[dict[str, Any]],
    benchmark_by_day: dict[date, PricePoint],
    event_ids_by_key: dict[str, str],
    source: str,
) -> dict[str, Any] | None:
    benchmark_entry = benchmark_by_day.get(entry.day)
    benchmark_exit = benchmark_by_day.get(exit_result["exit_date_obj"])
    if benchmark_entry is None or benchmark_exit is None:
        return None
    entry_price = entry.open or entry.close
    exit_price = exit_result["exit_price"]
    ret = _return(entry_price, exit_price)
    benchmark_ret = _return(benchmark_entry.close, benchmark_exit.close)
    alpha = ret - benchmark_ret
    evidence_event_ids = [
        event_ids_by_key[key]
        for key in (_event_key(item) for item in visible_news)
        if key in event_ids_by_key
    ]
    return {
        "ticker": ticker,
        "checkpoint_date": checkpoint.day.isoformat(),
        "entry_date": entry.day.isoformat(),
        "exit_date": exit_result["exit_date"],
        "entry_price": round(entry_price, 4),
        "exit_price": round(exit_price, 4),
        "return": round(ret, 6),
        "benchmark_return": round(benchmark_ret, 6),
        "alpha": round(alpha, 6),
        "score": signal["score"],
        "decision": signal["decision"],
        "action": signal["decision"],
        "entry_state": attribution["entry_state"],
        "price_features": signal["price_features"],
        "news_counts": signal["news_counts"],
        "evidence_titles": [item.get("title") for item in visible_news[:5]],
        "exit_trigger": exit_result["exit_trigger"],
        "exit_decision": exit_result["exit_decision"],
        "holding_days": exit_result["holding_days"],
        "max_favorable_excursion": exit_result["max_favorable_excursion"],
        "max_adverse_excursion": exit_result["max_adverse_excursion"],
        "gave_back_pct": exit_result["gave_back_pct"],
        "entry_event_type": attribution["event_type"],
        "exit_event_type": exit_result["exit_event_type"],
        "stop_hit": exit_result["exit_trigger"] == "hard_stop",
        "profit_protection_hit": exit_result["profit_protection_hit"],
        "time_stop_hit": exit_result["time_stop_hit"],
        "thesis_invalidated": exit_result["thesis_invalidated"],
        "trim_then_final_exit": exit_result["trim_then_final_exit"],
        "features": {
            "price_features": signal["price_features"],
            "news_counts": signal["news_counts"],
            "agent_replay": signal.get("agent_replay") or {},
            "backtest_attribution": attribution,
            "exit_engine": exit_result["decision_evidence"],
        },
        "evidence": {
            "event_ids": evidence_event_ids,
            "titles": [item.get("title") for item in visible_news[:8]],
            "sources": [item.get("source") for item in visible_news[:8]],
        },
        "raw": {
            "visible_news": visible_news[:12],
            "signal": signal,
            "entry_date": entry.day.isoformat(),
            "exit_date": exit_result["exit_date"],
        },
        "outcomes": {
            "return_5d": round(ret, 6),
            "benchmark_return_5d": round(benchmark_ret, 6),
            "alpha_5d": round(alpha, 6),
        },
        "source": source,
        "price_at_signal": checkpoint.close,
        "theme": attribution["event_type"],
        "regime": attribution["entry_state"],
        "reason": (
            f"{signal['decision']} from {attribution['candidate_source']} with "
            f"{attribution['news_quality']} news and {attribution['entry_state']} entry state."
        ),
    }


def _simulate_exit(
    *,
    ticker: str,
    series: list[PricePoint],
    benchmark_series: list[PricePoint],
    entry_idx: int,
    max_exit_idx: int,
    attribution: dict[str, Any],
    exit_engine: ExitEngine | None,
    events: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if entry_idx >= len(series):
        return None
    max_exit_idx = min(max_exit_idx, len(series) - 1)
    entry = series[entry_idx]
    if exit_engine is None:
        exit_point = series[max_exit_idx]
        return _fixed_exit_result(entry=entry, exit_point=exit_point)

    position = ExitPosition(
        ticker=ticker,
        entry_date=entry.day,
        entry_price=entry.open or entry.close,
        event_type=attribution.get("event_type") or "market_chatter",
        news_quality=attribution.get("news_quality") or "unknown",
        entry_state=attribution.get("entry_state") or "PROBE",
        position_role="active_profit",
        max_holding_days=max(1, max_exit_idx - entry_idx),
    )
    hold_points = series[entry_idx:max_exit_idx + 1]
    existing_stop: float | None = None
    profit_protection_taken = False
    trim_then_final_exit = False
    last_decision: dict[str, Any] | None = None
    for offset, point in enumerate(hold_points, start=1):
        path_so_far = [_price_point_row(row) for row in hold_points[:offset]]
        bench_so_far = [
            _price_point_row(row)
            for row in benchmark_series
            if entry.day <= row.day <= point.day
        ]
        post_entry_events = _post_entry_events_for_exit(
            events,
            entry_date=entry.day,
            current_date=point.day,
        )
        decision = exit_engine.evaluate(
            position,
            price_path=path_so_far,
            benchmark_path=bench_so_far,
            events=post_entry_events,
            existing_stop=existing_stop,
            profit_protection_taken=profit_protection_taken,
        )
        last_decision = decision.to_dict()
        if decision.new_stop is not None:
            existing_stop = decision.new_stop
        if decision.trigger == "profit_protection":
            profit_protection_taken = True
            trim_then_final_exit = True
            continue
        if decision.decision in {"sell", "time_exit"}:
            result = _exit_engine_result(
                decision=last_decision,
                entry=entry,
                exit_point=point,
            )
            result["trim_then_final_exit"] = trim_then_final_exit
            return result

    final_point = hold_points[-1]
    if last_decision is None:
        return _fixed_exit_result(entry=entry, exit_point=final_point)
    result = _exit_engine_result(
        decision={
            **last_decision,
            "decision": "time_exit",
            "trigger": "max_holding_exit",
        },
        entry=entry,
        exit_point=final_point,
    )
    result["trim_then_final_exit"] = trim_then_final_exit
    return result


def _fixed_exit_result(*, entry: PricePoint, exit_point: PricePoint) -> dict[str, Any]:
    entry_price = entry.open or entry.close
    current_return = _return(entry_price, exit_point.close)
    return {
        "exit_date": exit_point.day.isoformat(),
        "exit_date_obj": exit_point.day,
        "exit_price": exit_point.close,
        "exit_trigger": "fixed_window",
        "exit_decision": "time_exit",
        "holding_days": None,
        "max_favorable_excursion": None,
        "max_adverse_excursion": None,
        "gave_back_pct": None,
        "exit_event_type": None,
        "profit_protection_hit": False,
        "time_stop_hit": True,
        "thesis_invalidated": False,
        "trim_then_final_exit": False,
        "decision_evidence": {
            "trigger": "fixed_window",
            "decision": "time_exit",
            "evidence": {"current_return": round(current_return, 6)},
        },
    }


def _exit_engine_result(
    *,
    decision: dict[str, Any],
    entry: PricePoint,
    exit_point: PricePoint,
) -> dict[str, Any]:
    evidence = decision.get("evidence") if isinstance(decision.get("evidence"), dict) else {}
    peak_return = _float_or_zero(evidence.get("peak_return"))
    current_return = _float_or_zero(evidence.get("current_return"))
    return {
        "exit_date": exit_point.day.isoformat(),
        "exit_date_obj": exit_point.day,
        "exit_price": exit_point.close,
        "exit_trigger": decision.get("trigger") or "unknown",
        "exit_decision": decision.get("decision") or "hold",
        "holding_days": evidence.get("holding_days"),
        "max_favorable_excursion": evidence.get("max_favorable_excursion"),
        "max_adverse_excursion": evidence.get("max_adverse_excursion"),
        "gave_back_pct": round(max(0.0, peak_return - current_return) * 100, 2),
        "exit_event_type": evidence.get("exit_event_type"),
        "profit_protection_hit": decision.get("trigger") == "profit_protection",
        "time_stop_hit": decision.get("trigger") in {"time_stop", "max_holding_exit"},
        "thesis_invalidated": decision.get("trigger") == "thesis_invalidation",
        "trim_then_final_exit": False,
        "decision_evidence": decision,
    }


def _post_entry_events_for_exit(
    events: list[dict[str, Any]],
    *,
    entry_date: date,
    current_date: date,
) -> list[dict[str, Any]]:
    visible = []
    for event in events:
        published = _parse_any_datetime(event.get("published_at"))
        if published is None or not (entry_date < published.date() <= current_date):
            continue
        item = dict(event)
        sentiment = _sentiment_from_event(item)
        quality = _news_quality(item)
        event_type = _event_type(item)
        item["news_quality"] = quality
        item["event_type"] = event_type
        if sentiment == "bearish" and quality == "high":
            item["thesis_invalidated"] = True
            item["severity"] = "sell" if _source_type(item) == "official_or_regulatory" else "trim"
            item["reason"] = f"Bearish high-quality post-entry event: {item.get('title', '')}"
        visible.append(item)
    return visible


def _price_point_row(point: PricePoint) -> dict[str, Any]:
    return {
        "date": point.day.isoformat(),
        "open": point.open,
        "high": point.close,
        "low": point.close,
        "close": point.close,
        "volume": point.volume,
    }


def _trade_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {
            "trade_count": 0,
            "mean_return": None,
            "mean_alpha": None,
            "win_rate": None,
            "alpha_win_rate": None,
        }
    returns = [float(row["return"]) for row in trades]
    alphas = [float(row["alpha"]) for row in trades]
    holding_days = [
        int(row["holding_days"])
        for row in trades
        if row.get("holding_days") is not None
    ]
    return {
        "trade_count": len(trades),
        "mean_return": round(statistics.mean(returns), 6),
        "median_return": round(statistics.median(returns), 6),
        "mean_alpha": round(statistics.mean(alphas), 6),
        "median_alpha": round(statistics.median(alphas), 6),
        "win_rate": round(sum(value > 0 for value in returns) / len(returns), 4),
        "alpha_win_rate": round(sum(value > 0 for value in alphas) / len(alphas), 4),
        "exit_trigger_counts": dict(
            Counter(str(row.get("exit_trigger") or "unknown") for row in trades)
        ),
        "mean_holding_days": (
            round(statistics.mean(holding_days), 2)
            if holding_days else None
        ),
        "best_trade": max(trades, key=lambda row: row["alpha"]),
        "worst_trade": min(trades, key=lambda row: row["alpha"]),
    }


def persist_events_to_world_model(events: list[dict[str, Any]]) -> dict[str, Any]:
    store = WorldModelStore()
    observations_saved = 0
    interpreted_inserted = 0
    event_ids_by_key: dict[str, str] = {}
    for event in events:
        ticker = str(event.get("primary_ticker") or event.get("ticker") or "").upper()
        if not ticker:
            continue
        published_at = str(event.get("published_at") or "")
        title = str(event.get("title") or "")
        source_type = _source_type(event)
        quality = _news_quality(event)
        sentiment = _sentiment_from_event(event)
        try:
            obs_id = store.save_observation(
                source_type=source_type,
                ticker=ticker,
                published_at=published_at,
                source=str(event.get("source") or ""),
                title=title,
                url=str(event.get("url") or ""),
                author="",
                raw_text=str(event.get("summary") or ""),
                summary=str(event.get("summary") or "")[:500],
                tickers_mentioned=[ticker],
                credibility_score=_credibility_score(quality),
                sentiment=sentiment,
                raw_json=event,
            )
            observations_saved += 1
        except Exception:
            obs_id = ""
        event_type = _event_type(event)
        if sentiment == "bullish":
            direction = "bullish"
        elif sentiment == "bearish":
            direction = "bearish"
        else:
            direction = "neutral"
        try:
            event_id, was_inserted = store.save_interpreted_event(
                as_of=str(published_at or datetime.now(timezone.utc).isoformat())[:10],
                event_type=event_type,
                affected_tickers=[ticker],
                direction=direction,
                confidence="medium" if quality in {"high", "medium"} else "low",
                time_horizon="days",
                money_type=_theme_from_event(event),
                expected_mechanism=f"Backtest evidence from {source_type}: {title[:160]}",
                invalidators=["Price/news reaction fades in forward checkpoint outcomes."],
                source_title=title,
                source_url=str(event.get("url") or ""),
                raw_json={**event, "raw_observation_id": obs_id},
                event_family="backtest_replay",
                event_subtype=event_type,
                materiality_tier="tier1" if quality == "high" else "tier2",
                market_channel="price_news",
            )
            interpreted_inserted += int(was_inserted)
            event_ids_by_key[_event_key(event)] = event_id
        except Exception:
            continue
    return {
        "observations_saved": observations_saved,
        "interpreted_events_inserted": interpreted_inserted,
        "event_ids_by_key": event_ids_by_key,
    }


def _checkpoint_attribution(
    *,
    ticker: str,
    checkpoint: date,
    signal: dict[str, Any],
    visible_news: list[dict[str, Any]],
) -> dict[str, Any]:
    quality = _aggregate_news_quality(visible_news)
    event_type = _dominant_event_type(visible_news)
    agent = signal.get("agent_replay") if isinstance(signal.get("agent_replay"), dict) else {}
    event_gate = agent.get("event_gate") if isinstance(agent.get("event_gate"), dict) else {}
    return {
        "checkpoint_key": f"{ticker}-{checkpoint.isoformat()}",
        "candidate_source": _candidate_source(signal, visible_news),
        "news_quality": quality,
        "event_type": event_type,
        "entry_state": _entry_state_from_signal(signal),
        "news_source": _dominant_news_source(visible_news),
        "event_gate": event_gate.get("gate") or "unknown",
        "chasing_penalty_bucket": event_gate.get("chasing_penalty_bucket") or "unknown",
        "flow_gate": ((event_gate.get("flow_gate") or {}).get("gate") or "unknown"),
        "opportunity_grade": ((agent.get("opportunity_grade") or {}).get("grade") or "unknown"),
    }


def _attribution_tables(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    dims = [
        "candidate_source",
        "news_quality",
        "event_type",
        "entry_state",
        "news_source",
        "event_gate",
        "flow_gate",
        "opportunity_grade",
        "chasing_penalty_bucket",
        "exit_trigger",
    ]
    return {dim: _group_checkpoint_rows(rows, dim) for dim in dims}


def _group_checkpoint_rows(rows: list[dict[str, Any]], dim: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        attrs = ((row.get("features") or {}).get("backtest_attribution") or {})
        key = str(row.get(dim) or attrs.get(dim) or "unknown")
        groups.setdefault(key, []).append(row)
    out = []
    for key, group_rows in groups.items():
        alphas = [float(row["alpha"]) for row in group_rows if row.get("alpha") is not None]
        selected = [row for row in group_rows if row.get("decision") == "buy_probe"]
        out.append({
            "group": key,
            "sample_size": len(group_rows),
            "selected_count": len(selected),
            "avg_alpha_5d": round(statistics.mean(alphas), 6) if alphas else None,
            "median_alpha_5d": round(statistics.median(alphas), 6) if alphas else None,
            "alpha_win_rate": (
                round(sum(value > 0 for value in alphas) / len(alphas), 4)
                if alphas else None
            ),
        })
    out.sort(key=lambda row: (-row["sample_size"], -(row["avg_alpha_5d"] or -999)))
    return out


def _trade_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: row[key]
        for key in (
            "ticker",
            "checkpoint_date",
            "entry_date",
            "exit_date",
            "entry_price",
            "exit_price",
            "return",
            "benchmark_return",
            "alpha",
            "score",
            "price_features",
            "news_counts",
            "evidence_titles",
            "exit_trigger",
            "exit_decision",
            "holding_days",
            "max_favorable_excursion",
            "max_adverse_excursion",
            "gave_back_pct",
            "entry_event_type",
            "exit_event_type",
            "stop_hit",
            "profit_protection_hit",
            "time_stop_hit",
            "thesis_invalidated",
            "trim_then_final_exit",
        )
    }


def _public_persistence(persistence: dict[str, Any]) -> dict[str, Any]:
    public = dict(persistence)
    world = dict(public.get("world_model") or {})
    if "event_ids_by_key" in world:
        world["event_ids_mapped"] = len(world.pop("event_ids_by_key"))
    public["world_model"] = world
    return public


def _candidate_source(signal: dict[str, Any], visible_news: list[dict[str, Any]]) -> str:
    agent = signal.get("agent_replay") if isinstance(signal.get("agent_replay"), dict) else {}
    graded = (
        agent.get("opportunity_grade")
        if isinstance(agent.get("opportunity_grade"), dict)
        else {}
    )
    if graded.get("action") in {"deploy", "probe"}:
        return f"agent_replay_grade_{str(graded.get('grade') or 'unknown').lower()}"
    counts = signal.get("news_counts") or {}
    if counts.get("visible", 0) and _aggregate_news_quality(visible_news) == "high":
        return "news_confirmed_dynamic_universe"
    if counts.get("visible", 0):
        return "rss_dynamic_universe"
    return "price_only_dynamic_universe"


def _entry_state_from_signal(signal: dict[str, Any]) -> str:
    agent = signal.get("agent_replay") if isinstance(signal.get("agent_replay"), dict) else {}
    entry = (
        agent.get("entry_state_machine")
        if isinstance(agent.get("entry_state_machine"), dict)
        else {}
    )
    state = entry.get("state")
    if state:
        return str(state)
    decision = signal.get("decision")
    if decision == "buy_probe":
        return "PROBE"
    if decision == "avoid":
        return "INVALID"
    if signal.get("score", 0) >= 1:
        return "CONSTRUCTIVE"
    return "WATCH"


def _aggregate_news_quality(events: list[dict[str, Any]]) -> str:
    qualities = [_news_quality(event) for event in events]
    if "high" in qualities:
        return "high"
    if "medium" in qualities:
        return "medium"
    if qualities:
        return "low"
    return "none"


def _dominant_event_type(events: list[dict[str, Any]]) -> str:
    if not events:
        return "price_only"
    counts = Counter(_event_type(event) for event in events)
    return counts.most_common(1)[0][0]


def _dominant_news_source(events: list[dict[str, Any]]) -> str:
    if not events:
        return "none"
    counts = Counter(_source_type(event) for event in events)
    return counts.most_common(1)[0][0]


def _event_type(event: dict[str, Any]) -> str:
    explicit = str(event.get("event_type") or "").strip()
    if explicit:
        return explicit
    text = f"{event.get('title', '')} {event.get('summary', '')}".lower()
    if "earnings" in text or "guidance" in text or "eps" in text:
        return "earnings"
    if "upgrade" in text or "downgrade" in text or "price target" in text:
        return "analyst_rating"
    if "contract" in text or "partnership" in text or "launch" in text:
        return "commercial_catalyst"
    if "lawsuit" in text or "probe" in text or "sec" in text:
        return "regulatory"
    return "market_chatter"


def _source_type(event: dict[str, Any]) -> str:
    collection = str(event.get("collection_source") or "")
    if collection.startswith("edgar"):
        return "official_or_regulatory"
    if collection.startswith("google"):
        return "google_news_rss"
    if collection.startswith("yahoo"):
        return "yahoo_finance_rss"
    return collection or str(event.get("source_type") or "unknown")


def _news_quality(event: dict[str, Any]) -> str:
    source_type = _source_type(event)
    source = str(event.get("source") or "").lower()
    if source_type == "official_or_regulatory" or "sec edgar" in source:
        return "high"
    if any(token in source for token in ("reuters", "bloomberg", "wsj", "cnbc", "morningstar")):
        return "high"
    if source_type in {"google_news_rss", "yahoo_finance_rss"}:
        return "medium"
    return "low"


def _credibility_score(quality: str) -> float:
    return {"high": 0.9, "medium": 0.65, "low": 0.4, "none": 0.0}.get(quality, 0.5)


def _sentiment_from_event(event: dict[str, Any]) -> str:
    text = f"{event.get('title', '')} {event.get('summary', '')}".lower()
    bullish = any(word in text for word in _GOOD_WORDS)
    bearish = any(word in text for word in _BAD_WORDS)
    if bullish and not bearish:
        return "bullish"
    if bearish and not bullish:
        return "bearish"
    return str(event.get("sentiment") or "neutral")


def _theme_from_event(event: dict[str, Any]) -> str:
    text = f"{event.get('title', '')} {event.get('summary', '')}".lower()
    for token, theme in (
        ("ai", "ai"),
        ("space", "space"),
        ("quantum", "quantum"),
        ("nuclear", "nuclear"),
        ("crypto", "crypto"),
        ("bitcoin", "crypto"),
    ):
        if token in text:
            return theme
    return _event_type(event)


def _event_key(event: dict[str, Any]) -> str:
    ticker = str(event.get("primary_ticker") or event.get("ticker") or "").upper()
    title = " ".join(str(event.get("title") or "").lower().split())[:140]
    published = str(event.get("published_at") or "")[:19]
    return f"{ticker}|{published}|{title}"


def print_report(report: dict[str, Any]) -> None:
    metrics = report["metrics"]
    coverage = report["coverage"]
    print("\nREAL NEWS+PRICE BACKTEST")
    print("=" * 72)
    config = report["config"]
    print(
        f"Period: {config['start_date']} -> {config['end_date']} | "
        f"horizon={config['horizon_days']} trading days | benchmark={config['benchmark']}"
    )
    print(f"Universe: {len(config['universe'])} tickers")
    print(
        "Sources: yfinance prices, Google News RSS, Yahoo Finance RSS, SEC EDGAR"
    )
    print(
        f"News events: raw={coverage['news_events_raw']} "
        f"deduped={coverage['news_events_deduped']} | "
        f"ok={coverage['news_sources_ok']} empty={coverage['news_sources_empty']} "
        f"failed={coverage['news_sources_failed']}"
    )
    print(f"Price fetch errors: {len(coverage['price_fetch_errors'])}")
    persistence = report.get("persistence") or {}
    if persistence.get("enabled"):
        world = persistence.get("world_model") or {}
        ledger = persistence.get("advice_ledger") or {}
        print(
            "Persisted: "
            f"observations={world.get('observations_saved', 0)} "
            f"interpreted_events={world.get('interpreted_events_inserted', 0)} "
            f"opportunities={ledger.get('opportunity_count', 0)} "
            f"advice={ledger.get('advice_count', 0)}"
        )
    print(f"Checkpoint attribution samples: {report.get('checkpoint_count', 0)}")

    print("\nTrade metrics")
    if metrics["trade_count"] == 0:
        print("(no buy_probe trades passed the threshold)")
    else:
        print(
            f"trades={metrics['trade_count']} "
            f"mean_return={_pct(metrics['mean_return'])} "
            f"mean_alpha={_pct(metrics['mean_alpha'])} "
            f"win_rate={_pct(metrics['win_rate'])} "
            f"alpha_win_rate={_pct(metrics['alpha_win_rate'])}"
        )
        print(
            f"exit_triggers={metrics.get('exit_trigger_counts') or {}} "
            f"mean_holding_days={metrics.get('mean_holding_days') or '-'}"
        )
        print(
            "best="
            f"{metrics['best_trade']['ticker']} {metrics['best_trade']['checkpoint_date']} "
            f"alpha={_pct(metrics['best_trade']['alpha'])}"
        )
        print(
            "worst="
            f"{metrics['worst_trade']['ticker']} {metrics['worst_trade']['checkpoint_date']} "
            f"alpha={_pct(metrics['worst_trade']['alpha'])}"
        )

    print("\nSkipped checkpoints")
    for key, value in sorted(report["skipped_checkpoints"].items()):
        print(f"- {key}: {value}")

    print("\nAttribution by entry_state")
    for row in (report.get("attribution") or {}).get("entry_state", [])[:8]:
        print(
            f"- {row['group']}: n={row['sample_size']} selected={row['selected_count']} "
            f"avg_alpha={_pct(row['avg_alpha_5d'])} win={_pct(row['alpha_win_rate'])}"
        )

    print("\nAttribution by news_quality")
    for row in (report.get("attribution") or {}).get("news_quality", [])[:8]:
        print(
            f"- {row['group']}: n={row['sample_size']} selected={row['selected_count']} "
            f"avg_alpha={_pct(row['avg_alpha_5d'])} win={_pct(row['alpha_win_rate'])}"
        )

    failures = coverage.get("failed_news_sources", [])[:10]
    if failures:
        print("\nFirst failed news sources")
        for row in failures:
            print(f"- {row['source']}: {row['error']}")

    print("\nLeakage checks")
    for check in report["leakage_checks"]:
        print(f"- {check}")


def _parse_any_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(text)
            except Exception:
                return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _dedupe_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for event in events:
        ticker = str(event.get("primary_ticker") or "")
        title = " ".join(str(event.get("title") or "").lower().split())
        if not title:
            continue
        key = (ticker, title[:140])
        if key in seen:
            continue
        seen.add(key)
        out.append(event)
    return out


def _return(start: float, end: float) -> float:
    return (end - start) / start if start else 0.0


def _float_or_zero(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _pct(value: Any) -> str:
    if value is None:
        return "-"
    number = float(value)
    if math.isnan(number):
        return "-"
    return f"{number * 100:+.2f}%"


if __name__ == "__main__":
    main()
