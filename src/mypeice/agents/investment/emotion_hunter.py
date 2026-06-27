from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any
from urllib.parse import quote_plus

import httpx

from mypeice.agents.investment.ai_synthesis import _call as call_llm
from mypeice.agents.investment.ai_synthesis import _llm_provider
from mypeice.agents.investment.discovery import MarketDiscoveryService, SEED_UNIVERSE
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.research import ResearchService
from mypeice.agents.investment.sentiment_universe import FULL_TRADABLE_UNIVERSE
from mypeice.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
)


FIXED_EMOTION_UNIVERSE: list[str] = [
    "TSLA",
    "PLTR",
    "COIN",
    "SMCI",
    "ARM",
    "CRDO",
    "WULF",
    "HOOD",
]

DISCOVERY_QUERIES: tuple[str, ...] = (
    "premarket biggest stock gainers today",
    "premarket stock movers today why moving",
    "stocks surging premarket today catalyst",
    "stock market biggest gainers today why moving",
    "premarket stock movers today AI semiconductor",
    "premarket biotech stock surges FDA trial data",
    "premarket pharma stock surges FDA approval",
    "premarket crypto stocks bitcoin miners surge",
    "premarket fintech stock surges retail traders",
    "premarket quantum stock surges",
    "premarket space stock surges launch contract",
    "premarket nuclear stock surges AI power demand",
    "premarket consumer stock short squeeze surges",
    "premarket cybersecurity stock surges",
    "Nvidia Jensen Huang stock surges today AI infrastructure",
    "AI infrastructure stock surges today",
    "reddit wallstreetbets trending stock today",
    "stocktwits trending stocks premarket",
    "meme stocks moving premarket",
    "retail traders chasing stock today",
    "AI stock surges retail traders today",
    "crypto stock surges retail traders today",
)

AUTHORITY_CATALYST_KEYWORDS: tuple[str, ...] = (
    "jensen huang",
    "nvidia ceo",
    "nvidia",
    "openai",
    "anthropic",
    "microsoft",
    "amazon web services",
    "aws",
    "google cloud",
    "hyperscaler",
    "strategic partnership",
    "investment",
    "trillion-dollar",
    "trillion dollar",
)

THEME_ADJACENCY_UNIVERSE: tuple[str, ...] = (
    "MRVL", "AVGO", "ANET", "ALAB", "CRDO", "SMCI", "HPE", "DELL", "VRT",
    "CLS", "ARM", "AMD", "NVDA", "SOXX", "SMH",
)

SECTOR_EMOTION_UNIVERSE: dict[str, tuple[str, ...]] = {
    "ai_semiconductors": (
        "NVDA", "AMD", "AVGO", "MRVL", "ARM", "SMCI", "ALAB", "CRDO", "ANET", "DELL", "HPE", "VRT", "CLS",
    ),
    "biotech_pharma": (
        "VKTX", "HIMS", "TEM", "TMDX", "RXRX", "SDGR", "PCVX", "CRSP", "BEAM", "EDIT", "NVAX", "MRNA",
    ),
    "crypto_blockchain": (
        "COIN", "MSTR", "MARA", "RIOT", "CLSK", "IREN", "WULF", "CIFR", "HUT", "BTDR", "CORZ",
    ),
    "fintech_retail": (
        "HOOD", "SOFI", "AFRM", "UPST", "NU", "APP", "TOST", "SQ", "PYPL",
    ),
    "quantum_space_defense": (
        "IONQ", "RGTI", "QBTS", "QUBT", "RKLB", "ASTS", "LUNR", "ACHR", "JOBY", "KTOS", "AVAV",
    ),
    "energy_power_nuclear": (
        "OKLO", "SMR", "CEG", "VST", "ETN", "PWR", "BE", "FLNC", "EOSE", "FSLR", "ENPH",
    ),
    "software_cyber_data": (
        "PLTR", "DDOG", "SNOW", "RBRK", "NET", "CRWD", "PANW", "ZS", "SOUN", "BBAI", "PATH",
    ),
    "consumer_momentum": (
        "TSLA", "ELF", "CELH", "CAVA", "SHAK", "BROS", "CHWY", "DUOL", "RDDT", "GME", "AMC",
    ),
}

SECTOR_EMOTION_TICKERS: tuple[str, ...] = tuple(
    ticker
    for tickers in SECTOR_EMOTION_UNIVERSE.values()
    for ticker in tickers
)

_COMPANY_ALIASES: dict[str, str] = {
    "MARVELL": "MRVL",
    "BROADCOM": "AVGO",
    "ARISTA": "ANET",
    "ASTERA": "ALAB",
    "CREDO": "CRDO",
    "SUPER MICRO": "SMCI",
    "SUPER MICRO COMPUTER": "SMCI",
    "HEWLETT PACKARD ENTERPRISE": "HPE",
    "HPE": "HPE",
    "DELL": "DELL",
    "VERTIV": "VRT",
    "NVIDIA": "NVDA",
    "TESLA": "TSLA",
    "PALANTIR": "PLTR",
    "COINBASE": "COIN",
    "ROBINHOOD": "HOOD",
    "VIKING THERAPEUTICS": "VKTX",
    "MODERNA": "MRNA",
    "MICROSTRATEGY": "MSTR",
    "STRATEGY": "MSTR",
    "MARA": "MARA",
    "RIOT": "RIOT",
    "IONQ": "IONQ",
    "ROCKET LAB": "RKLB",
    "OKLO": "OKLO",
    "NUSCALE": "SMR",
    "VERTEX": "VRTX",
    "REDDIT": "RDDT",
    "GAMESTOP": "GME",
}

_CASHTAG_RE = re.compile(r"\$([A-Z]{1,5})\b")
_UPPER_TICKER_RE = re.compile(r"\b([A-Z]{2,5})\b")
_COMMON_FALSE_TICKERS = {
    "CEO", "CFO", "ETF", "IPO", "USA", "SEC", "FED", "FOMC", "CPI", "PPI", "GDP",
    "AI", "API", "THE", "FOR", "AND", "ARE", "BUY", "SELL", "HOLD", "NEWS", "LIVE",
    "STOCK", "MSN", "ON", "CNN",
}


@dataclass
class EmotionInputs:
    ticker: str
    social_growth_pct: float
    social_growth_score: float
    news_growth_score: float
    news_24h_count: int
    news_7d_avg_count: float
    search_trend_score: float
    premarket_volume_ratio: float
    volume_score: float
    price_momentum_score: float
    change_pct: float
    return_30d_pct: float
    return_60d_pct: float
    distance_to_52w_high_pct: float | None
    rsi_14: float | None
    recent_headlines: list[str] = field(default_factory=list)
    authority_catalyst_score: float = 0.0
    catalyst_labels: list[str] = field(default_factory=list)
    discovery_sources: list[str] = field(default_factory=list)
    sector: str = "unknown"


class EmotionHunterAgent:
    """Find 1-3 day emotion-driven dislocation candidates.

    This agent intentionally ignores user holdings. It scans a fixed emotion
    universe plus newly discovered symbols and scores early social/news/volume
    acceleration rather than long-term fundamentals.
    """

    def __init__(
        self,
        *,
        price_service: PriceService | None = None,
        research_service: ResearchService | None = None,
        fixed_universe: list[str] | None = None,
        timeout_seconds: float = 3.0,
        discovery_query_limit: int = 3,
        llm_enabled: bool = True,
        include_broad_universe: bool = True,
        max_scan_universe: int = 56,
    ) -> None:
        self.price_service = price_service or PriceService()
        self.research_service = research_service or ResearchService(timeout_seconds=timeout_seconds)
        self.discovery_service = MarketDiscoveryService(timeout_seconds=timeout_seconds)
        self.fixed_universe = fixed_universe or FIXED_EMOTION_UNIVERSE
        self.timeout_seconds = timeout_seconds
        self.discovery_query_limit = max(1, min(discovery_query_limit, len(DISCOVERY_QUERIES)))
        self.llm_enabled = llm_enabled
        self.include_broad_universe = include_broad_universe
        self.max_scan_universe = max(12, max_scan_universe)

    def run(
        self,
        *,
        as_of: str | None = None,
        max_discovered: int = 12,
        deadline_seconds: float = 12.0,
    ) -> dict[str, Any]:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        started = monotonic()
        discovered = self.discover_candidates(max_symbols=max_discovered)
        broad_universe = self._broad_universe() if self.include_broad_universe else []
        universe = _unique_tickers([*discovered, *self.fixed_universe, *broad_universe])
        if self.include_broad_universe:
            universe = universe[:self.max_scan_universe]

        remaining = max(0.1, deadline_seconds - (monotonic() - started))
        rows, timed_out = self._evaluate_universe_with_deadline(universe, today, remaining)

        leaderboard = sorted(rows, key=lambda row: row["emotion_score"], reverse=True)
        top_10 = leaderboard[:10]
        best_3 = leaderboard[:3]
        best_3, actionable, final = _reason_over_candidates(
            best_3,
            timed_out=timed_out,
            llm_enabled=self.llm_enabled,
        )
        crowded = [row for row in leaderboard if row["crowded_trade"]]
        return {
            "as_of": today,
            "objective": "Find 1-3 day emotion-driven dislocation candidates; ignores user holdings.",
            "fixed_universe": self.fixed_universe,
            "discovered_candidates": discovered,
            "scan_completed_count": len(rows),
            "scan_requested_count": len(universe),
            "timed_out_tickers": timed_out,
            "top_10_emotion_candidates": top_10,
            "best_3_opportunities": best_3,
            "actionable_candidates": actionable,
            "crowded_trades": crowded,
            "emotion_leaderboard": leaderboard,
            "opening_risk_level": _opening_risk_level(leaderboard),
            "final_recommendation": final,
            "source_note": (
                "Uses free/no-key proxies first: public RSS/news, Stocktwits/Reddit when reachable, "
                "Wikipedia pageviews, and yfinance price/volume. X/FinTwit and Google Trends require "
                "separate API connectors; current scores mark unavailable sources as limited."
            ),
        }

    def _evaluate_universe_with_deadline(
        self,
        universe: list[str],
        as_of: str,
        deadline_seconds: float,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        if not universe:
            return [], []
        executor = ThreadPoolExecutor(max_workers=max(1, min(len(universe), 10)))
        future_by_ticker = {
            executor.submit(self.evaluate_ticker, ticker, as_of): ticker
            for ticker in universe
        }
        done, pending = wait(future_by_ticker, timeout=max(0.1, deadline_seconds))
        rows = []
        failed_or_timeout = []
        for future in done:
            ticker = future_by_ticker[future]
            try:
                rows.append(future.result())
            except Exception:
                failed_or_timeout.append(ticker)
        failed_or_timeout.extend(future_by_ticker[future] for future in pending)
        for future in pending:
            future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        return rows, sorted(set(failed_or_timeout))

    def discover_candidates(self, *, max_symbols: int = 12) -> list[str]:
        counter: Counter[str] = Counter()
        cutoff = datetime.now(timezone.utc) - timedelta(days=2)
        for ticker in self._discover_from_market_movers(max_symbols=max_symbols):
            counter[ticker] += 3
        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
            for query in DISCOVERY_QUERIES[:self.discovery_query_limit]:
                url = (
                    "https://news.google.com/rss/search?"
                    f"q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
                )
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                    items = self.research_service._parse_rss(resp.text, "google_news", cutoff)  # noqa: SLF001
                except Exception:
                    continue
                for item in items[:10]:
                    text = f"{item.get('title', '')} {item.get('summary', '')}"
                    for ticker in _extract_tickers(text):
                        if ticker not in self.fixed_universe:
                            counter[ticker] += 1
                if len(counter) >= max_symbols:
                    break
        return [ticker for ticker, _ in counter.most_common(max_symbols)]

    def _broad_universe(self) -> list[str]:
        sector_round_robin = _round_robin_sector_tickers(SECTOR_EMOTION_UNIVERSE)
        return _unique_tickers([
            *FULL_TRADABLE_UNIVERSE,
            *sector_round_robin,
            *THEME_ADJACENCY_UNIVERSE,
            *SEED_UNIVERSE,
        ])

    def _discover_from_market_movers(self, *, max_symbols: int) -> list[str]:
        """Use broad market discovery before social feeds.

        MRVL-type moves often start as an authoritative news/premarket mover,
        not as a Reddit-first meme. This makes the hunter scan market movers
        and theme seeds before it waits on slower social sources.
        """
        try:
            discovered = self.discovery_service.build_universe(max_tickers=max_symbols)
        except Exception:
            discovered = []
        return _unique_tickers([
            *discovered,
            *THEME_ADJACENCY_UNIVERSE,
            *SEED_UNIVERSE,
        ])[:max_symbols]

    def evaluate_ticker(self, ticker: str, as_of: str) -> dict[str, Any]:
        inputs = self._collect_inputs(ticker)
        emotion_score = _emotion_score(inputs)
        crowded = _is_crowded(inputs)
        adjusted_score = max(0.0, emotion_score - (15.0 if crowded else 0.0))
        stage = _opportunity_stage(inputs, adjusted_score, crowded)
        category = _category(adjusted_score)
        trade_action, action_reason = _trade_action(category, stage, crowded)
        return {
            "ticker": ticker,
            "as_of": as_of,
            "emotion_score": round(adjusted_score, 1),
            "raw_emotion_score": round(emotion_score, 1),
            "category": category,
            "opportunity_stage": stage,
            "crowded_trade": crowded,
            "trade_action": trade_action,
            "action_reason": action_reason,
            "inputs": {
                "social_growth_pct": round(inputs.social_growth_pct, 1),
                "social_growth_score": round(inputs.social_growth_score, 1),
                "news_growth_score": round(inputs.news_growth_score, 1),
                "news_24h_count": inputs.news_24h_count,
                "news_7d_avg_count": round(inputs.news_7d_avg_count, 2),
                "search_trend_score": round(inputs.search_trend_score, 1),
                "premarket_volume_ratio": round(inputs.premarket_volume_ratio, 2),
                "volume_score": round(inputs.volume_score, 1),
                "price_momentum_score": round(inputs.price_momentum_score, 1),
                "change_pct": round(inputs.change_pct, 2),
                "return_30d_pct": round(inputs.return_30d_pct, 2),
                "return_60d_pct": round(inputs.return_60d_pct, 2),
                "distance_to_52w_high_pct": (
                    None if inputs.distance_to_52w_high_pct is None
                    else round(inputs.distance_to_52w_high_pct, 2)
                ),
                "rsi_14": None if inputs.rsi_14 is None else round(inputs.rsi_14, 1),
                "recent_headlines": inputs.recent_headlines[:5],
                "authority_catalyst_score": round(inputs.authority_catalyst_score, 1),
                "catalyst_labels": inputs.catalyst_labels[:5],
                "discovery_sources": inputs.discovery_sources[:5],
                "sector": inputs.sector,
            },
            "why": _why(inputs, adjusted_score, crowded, stage),
        }

    def _collect_inputs(self, ticker: str) -> EmotionInputs:
        social = self._social_growth(ticker)
        news = self._news_growth(ticker)
        trend_score = self._search_trend_score(ticker)
        technicals = self._price_volume_technicals(ticker)
        authority = _authority_catalyst_score(news["headlines"])
        return EmotionInputs(
            ticker=ticker,
            social_growth_pct=social["growth_pct"],
            social_growth_score=social["score"],
            news_growth_score=news["score"],
            news_24h_count=news["count_24h"],
            news_7d_avg_count=news["avg_7d"],
            search_trend_score=trend_score,
            premarket_volume_ratio=technicals["volume_ratio"],
            volume_score=_score_ratio(technicals["volume_ratio"], max_ratio=5.0),
            price_momentum_score=_price_momentum_score(
                technicals["change_pct"],
                technicals["return_5d_pct"],
            ),
            change_pct=technicals["change_pct"],
            return_30d_pct=technicals["return_30d_pct"],
            return_60d_pct=technicals["return_60d_pct"],
            distance_to_52w_high_pct=technicals["distance_to_52w_high_pct"],
            rsi_14=technicals["rsi_14"],
            recent_headlines=news["headlines"],
            authority_catalyst_score=authority["score"],
            catalyst_labels=authority["labels"],
            discovery_sources=news["sources"],
            sector=_sector_for_ticker(ticker),
        )

    def _social_growth(self, ticker: str) -> dict[str, float]:
        counts = []
        counts.append(self._stocktwits_counts(ticker))
        counts.append(self._reddit_counts(ticker))
        today = sum(c[0] for c in counts)
        baseline = sum(c[1] for c in counts)
        growth = _growth_pct(today, baseline)
        return {"growth_pct": growth, "score": _growth_score(growth, today)}

    def _stocktwits_counts(self, ticker: str) -> tuple[int, float]:
        url = f"https://api.stocktwits.com/api/2/streams/symbol/{ticker}.json"
        now = datetime.now(timezone.utc)
        try:
            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                messages = resp.json().get("messages", [])
        except Exception:
            return (0, 0.0)
        today = 0
        prior = 0
        for msg in messages:
            created = _parse_dt(msg.get("created_at"))
            if created is None:
                continue
            age = now - created
            if age <= timedelta(hours=24):
                today += 1
            elif age <= timedelta(hours=48):
                prior += 1
        return today, float(prior)

    def _reddit_counts(self, ticker: str) -> tuple[int, float]:
        query = f"{ticker} stock OR ${ticker}"
        url = f"https://www.reddit.com/search.rss?q={quote_plus(query)}&sort=new&t=week"
        now = datetime.now(timezone.utc)
        try:
            with httpx.Client(
                timeout=self.timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": "mypeice-emotion-hunter/1.0"},
            ) as client:
                resp = client.get(url)
                resp.raise_for_status()
                items = self.research_service._parse_rss(resp.text, "reddit_rss", now - timedelta(days=7))  # noqa: SLF001
        except Exception:
            return (0, 0.0)
        today = 0
        prior = 0
        for item in items:
            published = _parse_dt(item.get("published_at"))
            if published is None:
                continue
            age = now - published
            if age <= timedelta(hours=24):
                today += 1
            elif age <= timedelta(days=7):
                prior += 1
        return today, prior / 6.0

    def _news_growth(self, ticker: str) -> dict[str, float | int]:
        try:
            items = self.research_service.search_stock_news(ticker, days=7, max_items=50)
        except Exception:
            items = []
        now = datetime.now(timezone.utc)
        count_24h = 0
        prior = 0
        for item in items:
            published = _parse_dt(item.get("published_at"))
            if published is None:
                continue
            age = now - published
            if age <= timedelta(hours=24):
                count_24h += 1
            elif age <= timedelta(days=7):
                prior += 1
        avg_7d = prior / 6.0
        growth = _growth_pct(count_24h, avg_7d)
        headlines = [
            str(item.get("title") or item.get("summary") or "")[:180]
            for item in items[:5]
            if item.get("title") or item.get("summary")
        ]
        sources = [
            str(item.get("source") or item.get("source_type") or "")[:80]
            for item in items[:8]
            if item.get("source") or item.get("source_type")
        ]
        return {
            "count_24h": count_24h,
            "avg_7d": avg_7d,
            "score": _growth_score(growth, count_24h),
            "headlines": headlines,
            "sources": sources,
        }

    def _search_trend_score(self, ticker: str) -> float:
        # Wikipedia pageviews are a free attention proxy. Many tickers do not
        # map cleanly to company pages, so this is an auxiliary diagnostic.
        url = (
            "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
            f"en.wikipedia/all-access/user/{quote_plus(ticker)}/daily/"
            f"{(datetime.now(timezone.utc) - timedelta(days=8)).strftime('%Y%m%d')}/"
            f"{datetime.now(timezone.utc).strftime('%Y%m%d')}"
        )
        try:
            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                views = [int(x.get("views") or 0) for x in resp.json().get("items", [])]
        except Exception:
            return 0.0
        if len(views) < 2:
            return 0.0
        latest = views[-1]
        baseline = sum(views[:-1]) / max(1, len(views) - 1)
        return _growth_score(_growth_pct(latest, baseline), latest)

    def _price_volume_technicals(self, ticker: str) -> dict[str, float | None]:
        defaults: dict[str, float | None] = {
            "change_pct": 0.0,
            "return_5d_pct": 0.0,
            "return_30d_pct": 0.0,
            "return_60d_pct": 0.0,
            "volume_ratio": 1.0,
            "distance_to_52w_high_pct": None,
            "rsi_14": None,
        }
        try:
            quote = self.price_service.get_current_price(ticker)
            rows = self.price_service.get_price_range(
                ticker,
                (datetime.now(timezone.utc).date() - timedelta(days=370)).isoformat(),
                datetime.now(timezone.utc).date().isoformat(),
            )
        except Exception:
            return defaults
        if not rows:
            return defaults
        closes = [float(r["close"]) for r in rows if r.get("close")]
        volumes = [float(r["volume"]) for r in rows if r.get("volume")]
        if not closes:
            return defaults
        last = closes[-1]
        high_52w = max(closes[-252:]) if len(closes) >= 2 else last
        distance = ((high_52w - last) / high_52w * 100.0) if high_52w else None
        avg_vol = sum(volumes[-20:]) / len(volumes[-20:]) if volumes[-20:] else 0.0
        current_volume = float(quote.get("volume") or (volumes[-1] if volumes else 0.0))
        return {
            "change_pct": float(quote.get("change_pct") or 0.0),
            "return_5d_pct": _return_pct(closes, 5),
            "return_30d_pct": _return_pct(closes, 30),
            "return_60d_pct": _return_pct(closes, 60),
            "volume_ratio": current_volume / avg_vol if avg_vol > 0 else 1.0,
            "distance_to_52w_high_pct": distance,
            "rsi_14": _rsi(closes[-30:]),
        }


def _emotion_score(inputs: EmotionInputs) -> float:
    base = (
        0.40 * inputs.social_growth_score
        + 0.25 * inputs.news_growth_score
        + 0.20 * inputs.volume_score
        + 0.15 * inputs.price_momentum_score
    )
    # Authority catalysts are additive because they are a different failure
    # mode than social growth: a Jensen/NVDA/OpenAI headline can move a stock
    # before retail mention counts catch up.
    return min(100.0, base + 0.20 * inputs.authority_catalyst_score)


def _is_crowded(inputs: EmotionInputs) -> bool:
    distance = inputs.distance_to_52w_high_pct
    return bool(
        distance is not None
        and distance < 3.0
        and inputs.return_60d_pct > 80.0
    )


def _opportunity_stage(inputs: EmotionInputs, score: float, crowded: bool) -> str:
    if crowded and (inputs.rsi_14 or 0) >= 80:
        return "Exhaustion"
    if crowded or inputs.return_30d_pct > 55 or (inputs.rsi_14 or 0) >= 75:
        return "Mania"
    if inputs.authority_catalyst_score >= 75 and inputs.change_pct >= 12:
        return "Expansion"
    if score >= 70 and inputs.change_pct < 8 and inputs.return_30d_pct < 35:
        return "Early"
    if score >= 70:
        return "Expansion"
    return "Ignore"


def _category(score: float) -> str:
    if score > 85:
        return "A"
    if score >= 70:
        return "B"
    return "C"


def _opening_risk_level(rows: list[dict[str, Any]]) -> str:
    top = rows[:5]
    if not top:
        return "low"
    crowded = sum(1 for row in top if row["crowded_trade"])
    max_score = max(float(row["emotion_score"]) for row in top)
    if crowded >= 2 or max_score > 90:
        return "high"
    if max_score >= 75:
        return "medium"
    return "low"


def _reason_over_candidates(
    best_3: list[dict[str, Any]],
    *,
    timed_out: list[str],
    llm_enabled: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    if not best_3:
        return best_3, [], _final_recommendation(best_3, [], timed_out, provider="fallback")

    _apply_fallback_reasoning(best_3)
    if llm_enabled:
        raw = _ask_llm_for_emotion_decision(best_3)
        if raw:
            _merge_llm_reasoning(best_3, raw)

    actionable = [
        row for row in best_3
        if row.get("trade_action") == "trade_candidate"
        and row.get("opportunity_stage") in {"Early", "Expansion"}
        and not row.get("crowded_trade")
    ]
    provider = str(best_3[0].get("llm_provider") or "fallback")
    return best_3, actionable, _final_recommendation(best_3, actionable, timed_out, provider=provider)


def _apply_fallback_reasoning(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        action = _guarded_trade_action(row, str(row.get("trade_action") or "stand_down"))
        row["trade_action"] = action
        row["llm_provider"] = "fallback"
        row["llm_read"] = _fallback_llm_read(row)
        row["decision_reason"] = row.get("action_reason") or row["llm_read"]
        row["max_risk_dollars"] = _max_risk_dollars(row)


def _ask_llm_for_emotion_decision(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    system = (
        "You are an intraday emotion-arbitrage reasoning layer. "
        "Scores are only a ranking signal. Decide whether each ranked candidate is a real fresh "
        "emotion setup, watch-only, or stand-down. Use only provided evidence. "
        "Hard rules: do not recommend fresh buying for Mania, Exhaustion, or crowded trades. "
        "Do not invent news. Return JSON only with key candidates: an array of objects with "
        "ticker, trade_decision, llm_read, decision_reason. trade_decision must be one of "
        "trade_candidate, watch_only, stand_down."
    )
    payload = {
        "ranking_rule": "Emotion Score ranks attention; LLM decides action under hard risk guardrails.",
        "reasoning_lens": apply_reasoning_lens(
            build_shared_market_context(
                as_of=str(rows[0].get("as_of") or ""),
                emotion={
                    "top_10_emotion_candidates": rows,
                    "best_3_opportunities": rows[:3],
                    "timed_out_tickers": [],
                },
                missing_probes=["timed_out_tickers"] if any(rows) else [],
            ),
            "emotion_hunter",
        ),
        "candidates": [
            {
                "ticker": row.get("ticker"),
                "emotion_score": row.get("emotion_score"),
                "category": row.get("category"),
                "opportunity_stage": row.get("opportunity_stage"),
                "crowded_trade": row.get("crowded_trade"),
                "deterministic_action": row.get("trade_action"),
                "deterministic_reason": row.get("action_reason"),
                "why": row.get("why"),
                "inputs": row.get("inputs", {}),
            }
            for row in rows
        ],
    }
    raw = call_llm(system, json.dumps(payload, default=str)[:9000], max_tokens=700)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _merge_llm_reasoning(rows: list[dict[str, Any]], parsed: dict[str, Any]) -> None:
    by_ticker = {
        str(item.get("ticker") or "").upper(): item
        for item in parsed.get("candidates", [])
        if isinstance(item, dict)
    }
    provider = _llm_provider()
    for row in rows:
        item = by_ticker.get(str(row.get("ticker") or "").upper())
        if not item:
            continue
        requested = str(item.get("trade_decision") or row.get("trade_action") or "stand_down")
        action = _guarded_trade_action(row, requested)
        row["trade_action"] = action
        row["llm_provider"] = provider
        row["llm_read"] = str(item.get("llm_read") or row.get("llm_read") or "")
        row["decision_reason"] = str(item.get("decision_reason") or row.get("decision_reason") or "")
        row["max_risk_dollars"] = _max_risk_dollars(row)
        if action != requested:
            row["decision_reason"] = (
                f"{row['decision_reason']} Guardrail changed LLM request "
                f"from {requested} to {action}."
            ).strip()


def _guarded_trade_action(row: dict[str, Any], requested: str) -> str:
    requested = requested if requested in {"trade_candidate", "watch_only", "stand_down"} else "stand_down"
    score = float(row.get("emotion_score") or 0)
    stage = str(row.get("opportunity_stage") or "")
    category = str(row.get("category") or "C")
    if row.get("crowded_trade") or stage in {"Mania", "Exhaustion"}:
        return "stand_down"
    if requested == "trade_candidate":
        if category in {"A", "B"} and score >= 70 and stage in {"Early", "Expansion"}:
            return "trade_candidate"
        if score >= 60:
            return "watch_only"
        return "stand_down"
    if requested == "watch_only":
        return "watch_only" if score >= 60 else "stand_down"
    return "stand_down"


def _fallback_llm_read(row: dict[str, Any]) -> str:
    return (
        f"Rule fallback: score {row.get('emotion_score')} in category {row.get('category')}, "
        f"stage {row.get('opportunity_stage')}, crowded={row.get('crowded_trade')}. "
        "No live LLM synthesis was used."
    )


def _max_risk_dollars(row: dict[str, Any]) -> int:
    if row.get("trade_action") != "trade_candidate":
        return 0
    score = float(row.get("emotion_score") or 0)
    if score > 85:
        return 500
    return 250


def _trade_action(category: str, stage: str, crowded: bool) -> tuple[str, str]:
    if crowded or stage in {"Mania", "Exhaustion"}:
        return "stand_down", "Emotion is late or crowded; do not chase this as a fresh intraday setup."
    if category == "A" and stage in {"Early", "Expansion"}:
        return "trade_candidate", "High emotion score with non-crowded early/expansion setup."
    if category == "B" and stage in {"Early", "Expansion"}:
        return "watch_only", "Emotion is forming, but not strong enough for an automatic trade."
    return "stand_down", "Emotion score or stage is not strong enough; rank it, but stand down."


def _final_recommendation(
    best_3: list[dict[str, Any]],
    actionable: list[dict[str, Any]],
    timed_out: list[str],
    *,
    provider: str,
) -> dict[str, Any]:
    if actionable:
        return {
            "action": "probe_only",
            "reason": "At least one Category A early/expansion candidate passed the crowdedness filter.",
            "candidate_tickers": [row["ticker"] for row in actionable],
            "llm_provider": provider,
            "max_risk_dollars": sum(int(row.get("max_risk_dollars") or 0) for row in actionable),
        }
    if best_3:
        return {
            "action": "stand_down",
            "reason": "Top emotion names are ranked for attention, but none qualifies as a clean fresh trade.",
            "candidate_tickers": [row["ticker"] for row in best_3],
            "llm_provider": provider,
            "max_risk_dollars": 0,
        }
    return {
        "action": "stand_down",
        "reason": "No completed emotion candidates were available before the scan deadline.",
        "candidate_tickers": [],
        "timed_out_tickers": timed_out,
        "llm_provider": provider,
        "max_risk_dollars": 0,
    }


def _why(inputs: EmotionInputs, score: float, crowded: bool, stage: str) -> str:
    parts = [
        f"emotion_score={score:.1f}",
        f"sector={inputs.sector}",
        f"social_growth={inputs.social_growth_pct:.1f}%",
        f"news_24h={inputs.news_24h_count} vs 7d_avg={inputs.news_7d_avg_count:.1f}",
        f"authority_catalyst={inputs.authority_catalyst_score:.1f}",
        f"volume={inputs.premarket_volume_ratio:.1f}x",
        f"stage={stage}",
    ]
    if inputs.catalyst_labels:
        parts.append(f"catalyst={','.join(inputs.catalyst_labels[:3])}")
    if crowded:
        parts.append("crowded_trade_filter_applied")
    return "; ".join(parts)


def _round_robin_sector_tickers(sectors: dict[str, tuple[str, ...]]) -> list[str]:
    result: list[str] = []
    max_len = max((len(tickers) for tickers in sectors.values()), default=0)
    for index in range(max_len):
        for tickers in sectors.values():
            if index < len(tickers):
                result.append(tickers[index])
    return _unique_tickers(result)


def _sector_for_ticker(ticker: str) -> str:
    clean = str(ticker or "").upper()
    for sector, tickers in SECTOR_EMOTION_UNIVERSE.items():
        if clean in tickers:
            return sector
    if clean in THEME_ADJACENCY_UNIVERSE:
        return "ai_semiconductors"
    return "unknown"


def _extract_tickers(text: str) -> list[str]:
    found = []
    upper_text = str(text or "").upper()
    for alias, ticker in _COMPANY_ALIASES.items():
        if alias in upper_text:
            found.append(ticker)
    for raw in _CASHTAG_RE.findall(text):
        if raw not in _COMMON_FALSE_TICKERS and not raw.isdigit():
            found.append(raw)
    for raw in _UPPER_TICKER_RE.findall(text):
        if raw not in _COMMON_FALSE_TICKERS and not raw.isdigit():
            found.append(raw)
    return _unique_tickers(found)


def _authority_catalyst_score(headlines: list[str]) -> dict[str, Any]:
    labels: list[str] = []
    score = 0.0
    text = " ".join(headlines).lower()
    if not text.strip():
        return {"score": 0.0, "labels": []}
    if any(keyword in text for keyword in ("jensen huang", "nvidia ceo")):
        score += 75.0
        labels.append("kingmaker_endorsement")
    if "nvidia" in text:
        score += 25.0
        labels.append("nvidia_ecosystem")
    if any(keyword in text for keyword in ("trillion-dollar", "trillion dollar")):
        score += 20.0
        labels.append("valuation_reframe")
    if any(keyword in text for keyword in ("openai", "anthropic", "hyperscaler", "aws", "google cloud")):
        score += 30.0
        labels.append("hyperscaler_ai_catalyst")
    if any(keyword in text for keyword in ("strategic partnership", "investment")):
        score += 15.0
        labels.append("strategic_capital")
    return {"score": min(100.0, score), "labels": _unique_labels(labels)}


def _unique_labels(labels: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for label in labels:
        if label and label not in seen:
            seen.add(label)
            result.append(label)
    return result


def _unique_tickers(tickers: list[str]) -> list[str]:
    seen = set()
    result = []
    for ticker in tickers:
        clean = str(ticker or "").strip().upper()
        if not clean or clean in seen or clean in _COMMON_FALSE_TICKERS:
            continue
        seen.add(clean)
        result.append(clean)
    return result


def _growth_pct(today: float, baseline: float) -> float:
    if baseline <= 0:
        return 100.0 if today > 0 else 0.0
    return (today - baseline) / baseline * 100.0


def _growth_score(growth_pct: float, current_count: float) -> float:
    if current_count <= 0:
        return 0.0
    return max(0.0, min(100.0, 35.0 + growth_pct / 2.5))


def _score_ratio(value: float, *, max_ratio: float) -> float:
    return max(0.0, min(100.0, (value - 1.0) / (max_ratio - 1.0) * 100.0))


def _price_momentum_score(change_pct: float, return_5d_pct: float) -> float:
    return max(0.0, min(100.0, 45.0 + change_pct * 4.0 + return_5d_pct * 1.5))


def _return_pct(closes: list[float], lookback: int) -> float:
    if len(closes) <= lookback or closes[-lookback - 1] == 0:
        return 0.0
    return (closes[-1] - closes[-lookback - 1]) / closes[-lookback - 1] * 100.0


def _rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    gains = []
    losses = []
    for prev, curr in zip(closes[-period - 1:-1], closes[-period:]):
        delta = curr - prev
        gains.append(max(delta, 0.0))
        losses.append(abs(min(delta, 0.0)))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
