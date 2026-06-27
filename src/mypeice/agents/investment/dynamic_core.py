"""DynamicCoreSelector — monthly competition for core portfolio slots.

Design:
  - QQQ is the permanent anchor (always included, not scored).
  - A LARGE_CAP_POOL of candidates competes for the remaining CORE_SLOTS (default 4).
  - Each candidate is scored on:
      1. Price momentum (1-month and 3-month return)
      2. Relative strength vs QQQ
      3. Recent news signal density (bullish / bearish ratio from EventCollector)
      4. Volume trend (rising volume = institutional interest)
  - Selection is run at most once per calendar month (cached in DB).
  - GEM_WATCHLIST (small caps) is managed separately and never enters core competition.

Usage:
    selector = DynamicCoreSelector(store=store)
    core = selector.get_core()        # returns e.g. ["QQQ", "NVDA", "MSFT", "GOOGL"]
    report = selector.get_last_report()  # scoring detail from last run
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

# ── News signal weighting tables ───────────────────────────────────────────────

SOURCE_WEIGHTS: dict[str, float] = {
    "sec edgar": 1.00, "sec_filing": 1.00,
    "earnings_call": 0.90, "company_press_release": 0.75,
    "reuters": 0.85, "bloomberg": 0.85,
    "ap": 0.80, "associated press": 0.80,
    "wsj": 0.80, "wall street journal": 0.80,
    "ft": 0.80, "financial times": 0.80,
    "analyst": 0.55,
    "zacks": 0.40, "investopedia": 0.40,
    "seeking alpha": 0.35, "seeking_alpha": 0.35,
    "yahoo": 0.30, "yahoo finance": 0.30,
    "marketbeat": 0.30, "market beat": 0.30,
    "benzinga": 0.30,
    "motley fool": 0.30, "motley_fool": 0.30,
    "stocktwits": 0.15,
    "reddit": 0.10,
    "x_twitter": 0.10, "twitter": 0.10,
}
_DEFAULT_SOURCE_WEIGHT = 0.20

# Used by event_classifier when event_type is "analyst_rating" or "analyst_price_target"
# to give finer-grained weights than the flat SOURCE_WEIGHTS["analyst"]=0.55.
ANALYST_EVENT_WEIGHTS: dict[str, float] = {
    "downgrade": 0.70,
    "upgrade": 0.65,
    "price_target_cut": 0.50,
    "initiation_buy": 0.50,
    "price_target_raise": 0.45,
    "reiterate": 0.25,
}

EVENT_WEIGHTS: dict[str, float] = {
    "earnings_beat_raise": 1.00,
    "earnings_miss_cut": 1.00,
    "guidance_raise": 0.95,
    "guidance_cut": 0.95,
    "sec_investigation": 0.90,
    "major_customer_win": 0.80,
    "product_launch": 0.55,
    "analyst_upgrade": 0.55,
    "analyst_price_target_raise": 0.35,
    "generic_article": 0.20,
}
_DEFAULT_EVENT_WEIGHT = 0.30

# Recency buckets: (max_hours_old, weight)
_RECENCY_BUCKETS: list[tuple[int, float]] = [
    (24,   1.00),
    (72,   0.70),
    (168,  0.45),
    (336,  0.25),
    (9999, 0.10),
]

# collection_source values that go to fundamental_event_score, not sentiment
_FUNDAMENTAL_SOURCES = frozenset({
    "earnings_calendar",
    "sec_8k",
    "sec_form4",
    "sec_filing",
    "company_press_release",
})

# ── Pool definition ────────────────────────────────────────────────────────────
# These are large-cap / mega-cap names that compete for core slots.
# Update this list as the market evolves — it is intentionally separate from
# GEM_WATCHLIST which covers smaller / higher-risk candidates.

LARGE_CAP_POOL: tuple[str, ...] = (
    "NVDA",   # AI infrastructure — GPU dominance
    "MSFT",   # Cloud + AI software platform
    "GOOGL",  # Search + Cloud + AI (Gemini)
    "AAPL",   # Consumer tech / services ecosystem
    "AMZN",   # Cloud (AWS) + e-commerce
    "META",   # Social AI + advertising
    "AVGO",   # Networking silicon + AI custom chips
    "TSLA",   # EV + energy + AI edge (autonomous)
    "AMD",    # AI GPU challenger + data-center CPU
    "PLTR",   # AI enterprise software + government
)

# QQQ is always anchor — excluded from scoring, always in core.
ANCHOR_TICKER = "QQQ"

# Number of non-anchor core slots (total core = ANCHOR + CORE_SLOTS)
CORE_SLOTS = 4

# Scoring weights (must sum to 1.0)
WEIGHT_MOMENTUM_1M  = 0.30
WEIGHT_MOMENTUM_3M  = 0.20
WEIGHT_RS_VS_QQQ    = 0.25   # relative strength: ticker return − QQQ return
WEIGHT_NEWS_SIGNAL  = 0.15   # net bullish news ratio
WEIGHT_VOLUME_TREND = 0.10


def _get_source_weight(source: str) -> float:
    """Return credibility weight for a news source string."""
    return SOURCE_WEIGHTS.get(source.lower().strip(), _DEFAULT_SOURCE_WEIGHT)


def _get_recency_weight(published_at: str | None) -> float:
    """Return recency weight based on age in hours from published_at ISO string."""
    if not published_at:
        return _RECENCY_BUCKETS[-1][1]
    try:
        pub = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        age_hours = (now - pub).total_seconds() / 3600.0
    except Exception:
        return _RECENCY_BUCKETS[-1][1]
    for max_h, weight in _RECENCY_BUCKETS:
        if age_hours <= max_h:
            return weight
    return _RECENCY_BUCKETS[-1][1]


class DynamicCoreSelector:
    """Select the best CORE_SLOTS tickers from LARGE_CAP_POOL each month."""

    def __init__(
        self,
        store: Any | None = None,
        pool: tuple[str, ...] = LARGE_CAP_POOL,
        core_slots: int = CORE_SLOTS,
    ) -> None:
        from mypeice.agents.investment.storage import InvestmentStore
        self.store = store or InvestmentStore()
        self.pool = pool
        self.core_slots = core_slots
        self._ensure_schema()

    # ── Public API ─────────────────────────────────────────────────────────────

    def get_core(self, force_refresh: bool = False) -> list[str]:
        """Return current core tickers. Re-runs selection if month has turned.

        Returns e.g. ["QQQ", "NVDA", "MSFT", "GOOGL", "TSLA"]
        """
        cached = self._load_cached()
        this_month = _month_key()

        if not force_refresh and cached and cached.get("month") == this_month:
            return [ANCHOR_TICKER] + cached["selected"]

        selected = self._run_selection()
        self._save(selected, this_month)
        return [ANCHOR_TICKER] + selected

    def get_last_report(self) -> dict[str, Any] | None:
        """Return the scoring detail from the most recent selection run."""
        cached = self._load_cached()
        return cached

    def score_pool(self) -> list[dict[str, Any]]:
        """Score every ticker in the pool and return ranked list (no DB write).

        Useful for inspection / debugging without triggering a cache update.
        """
        prices  = self._fetch_prices()
        signals = self._fetch_news_signals()
        volume  = self._fetch_volume_trends()
        qqq_ret_1m = _safe_return(prices.get(ANCHOR_TICKER, {}), "ret_1m")
        qqq_ret_3m = _safe_return(prices.get(ANCHOR_TICKER, {}), "ret_3m")

        scored: list[dict[str, Any]] = []
        for ticker in self.pool:
            p = prices.get(ticker, {})
            ret_1m = _safe_return(p, "ret_1m")
            ret_3m = _safe_return(p, "ret_3m")
            rs_1m  = ret_1m - qqq_ret_1m
            rs_3m  = ret_3m - qqq_ret_3m
            news   = signals.get(ticker, {})
            vol    = volume.get(ticker, {})

            # Normalise each component to [0, 1]
            mom_1m_score  = _sigmoid(ret_1m / 0.15)   # 15% monthly = "strong"
            mom_3m_score  = _sigmoid(ret_3m / 0.30)   # 30% quarterly = "strong"
            rs_score      = _sigmoid((rs_1m + rs_3m * 0.5) / 0.10)
            # Use weighted sentiment score instead of raw ratio
            news_score    = news.get("news_sentiment_score", news.get("net_bullish_ratio", 0.5))
            vol_score     = vol.get("volume_trend_score", 0.5)

            raw_score = (
                WEIGHT_MOMENTUM_1M  * mom_1m_score
                + WEIGHT_MOMENTUM_3M  * mom_3m_score
                + WEIGHT_RS_VS_QQQ    * rs_score
                + WEIGHT_NEWS_SIGNAL  * news_score
                + WEIGHT_VOLUME_TREND * vol_score
            )

            overextension_penalty = (
                0.10 * max(0.0, ret_1m - 0.25) +
                0.10 * max(0.0, ret_3m - 0.60)
            )
            final_score = max(0.0, raw_score - overextension_penalty)

            scored.append({
                "ticker":                   ticker,
                "total_score":              round(final_score, 4),
                "raw_score":                round(raw_score, 4),
                "overextension_penalty":    round(overextension_penalty, 4),
                "ret_1m":                   round(ret_1m, 4),
                "ret_3m":                   round(ret_3m, 4),
                "rs_vs_qqq_1m":             round(rs_1m, 4),
                "mom_1m_score":             round(mom_1m_score, 4),
                "mom_3m_score":             round(mom_3m_score, 4),
                "rs_score":                 round(rs_score, 4),
                "news_score":               round(news_score, 4),
                "news_bullish":             news.get("bullish", 0),
                "news_bearish":             news.get("bearish", 0),
                "fundamental_event_score":  round(news.get("fundamental_event_score", 0.5), 4),
                "vol_score":                round(vol_score, 4),
                "data_quality":             p.get("data_quality", "ok"),
            })

        scored.sort(key=lambda x: x["total_score"], reverse=True)
        return scored

    # ── Internal ───────────────────────────────────────────────────────────────

    def _run_selection(
        self,
        ticker_analyses: dict | None = None,
        filing_metrics: dict | None = None,
    ) -> list[str]:
        scored = self.score_pool()
        try:
            from mypeice.agents.investment.ai_synthesis import synthesize_core_selection
            adjustments = synthesize_core_selection(
                scored,
                ticker_analyses or {},
                filing_metrics or {},
            )
            adj_map = {a.ticker: a for a in adjustments}
            for row in scored:
                adj = adj_map.get(row["ticker"])
                if adj:
                    row["ai_adjusted_score"] = round(adj.adjusted_score, 4)
                    row["ai_adjustment_factor"] = adj.adjustment_factor
                    row["ai_rationale"] = adj.rationale
                    row["ai_flags"] = adj.flags
                else:
                    row["ai_adjusted_score"] = row["total_score"]
                    row["ai_adjustment_factor"] = 1.0
                    row["ai_rationale"] = ""
                    row["ai_flags"] = []
            scored.sort(key=lambda x: x["ai_adjusted_score"], reverse=True)
        except Exception:
            pass
        valid = [row for row in scored if row.get("data_quality") == "ok"]
        fallback = [row for row in scored if row not in valid]
        ranked = valid + fallback
        return [row["ticker"] for row in ranked[: self.core_slots]]

    def _fetch_prices(self) -> dict[str, dict[str, Any]]:
        """Fetch 1-month and 3-month price returns for pool + anchor via yfinance."""
        tickers = list(self.pool) + [ANCHOR_TICKER]
        result: dict[str, dict[str, Any]] = {}
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            data = yf.download(
                tickers, period="4mo", interval="1d",
                auto_adjust=True, progress=False, threads=False, timeout=8,
            )
            close = data["Close"] if "Close" in data.columns else data
            for t in tickers:
                try:
                    series = close[t].dropna()
                    if len(series) < 5:
                        result[t] = {"data_quality": "insufficient"}
                        continue
                    now_price  = float(series.iloc[-1])
                    ago_1m     = float(series.iloc[max(-22, -len(series))])
                    ago_3m     = float(series.iloc[max(-66, -len(series))])
                    result[t] = {
                        "ret_1m":        (now_price - ago_1m) / ago_1m if ago_1m else 0.0,
                        "ret_3m":        (now_price - ago_3m) / ago_3m if ago_3m else 0.0,
                        "current_price": now_price,
                        "data_quality":  "ok",
                    }
                except Exception:
                    result[t] = {"data_quality": "error"}
        except Exception as exc:
            logger.warning("DynamicCoreSelector: price fetch failed: %s", exc)
            for t in tickers:
                result.setdefault(t, {"data_quality": "unavailable"})
        return result

    def _fetch_news_signals(self) -> dict[str, dict[str, Any]]:
        """Count bullish/bearish news items per ticker from EventCollector (last 7 days)."""
        from mypeice.agents.investment.event_classifier import EventClassifier
        from mypeice.agents.investment.event_collector import EventCollector

        collector = EventCollector(
            core_tickers=list(self.pool),
            watchlist_tickers=[],
            days_back=7,
            max_per_source=12,
        )
        classifier = EventClassifier()
        signals: dict[str, dict[str, Any]] = {}
        try:
            raw = collector.collect_all()
            classified = classifier.classify_many(raw)
            counts: dict[str, dict[str, int]] = {}
            # Weighted accumulators: {ticker: {sent_bull, sent_bear, fund_bull, fund_bear}}
            weighted: dict[str, dict[str, float]] = {}
            # Dedup tracking: {ticker: {dedup_key: seen_count}}
            dedup_seen: dict[str, dict[str, int]] = {}

            for ev in classified:
                for t in ev.get("affected_tickers", []):
                    if t not in counts:
                        counts[t] = {"bullish": 0, "bearish": 0, "neutral": 0}
                    if t not in weighted:
                        weighted[t] = {
                            "sent_bull": 0.0, "sent_bear": 0.0,
                            "fund_bull": 0.0, "fund_bear": 0.0,
                        }
                    if t not in dedup_seen:
                        dedup_seen[t] = {}

                    direction = ev.get("direction", "neutral")
                    counts[t][direction] = counts[t].get(direction, 0) + 1

                    # Compute weights
                    source_weight = _get_source_weight(ev.get("source", ""))
                    event_weight = EVENT_WEIGHTS.get(
                        ev.get("event_type", ""), _DEFAULT_EVENT_WEIGHT
                    )
                    recency_weight = _get_recency_weight(ev.get("published_at"))
                    impact = source_weight * event_weight * recency_weight

                    # Deduplication
                    event_date = (ev.get("published_at") or "")[:10]
                    dedup_key = hashlib.md5(
                        f"{t}|{ev.get('event_type','')}|{(ev.get('title','') or '')[:60].lower()}|{event_date}".encode()
                    ).hexdigest()[:16]
                    seen_count = dedup_seen[t].get(dedup_key, 0)
                    dedup_seen[t][dedup_key] = seen_count + 1
                    if seen_count > 0:
                        impact *= 1.0 / (1 + seen_count)

                    # Determine if fundamental
                    is_fundamental = (
                        ev.get("collection_source", "") in _FUNDAMENTAL_SOURCES
                        or ev.get("event_type", "") in ("sec_filing", "insider_trade")
                    )

                    if direction == "bullish":
                        if is_fundamental:
                            weighted[t]["fund_bull"] += impact
                        else:
                            weighted[t]["sent_bull"] += impact
                    elif direction == "bearish":
                        if is_fundamental:
                            weighted[t]["fund_bear"] += impact
                        else:
                            weighted[t]["sent_bear"] += impact

            for ticker, c in counts.items():
                total = c["bullish"] + c["bearish"] + c["neutral"]
                net   = (c["bullish"] - c["bearish"]) / total if total else 0.0
                w = weighted.get(ticker, {
                    "sent_bull": 0.0, "sent_bear": 0.0,
                    "fund_bull": 0.0, "fund_bear": 0.0,
                })
                sent_total = w["sent_bull"] + w["sent_bear"]
                news_sentiment_score = (
                    (w["sent_bull"] / sent_total) if sent_total > 0 else 0.5
                )
                fund_total = w["fund_bull"] + w["fund_bear"]
                fundamental_event_score = (
                    (w["fund_bull"] / fund_total) if fund_total > 0 else 0.5
                )
                signals[ticker] = {
                    "bullish":                c["bullish"],
                    "bearish":                c["bearish"],
                    "neutral":                c["neutral"],
                    "net_bullish_ratio":      round((net + 1) / 2, 4),  # scale to [0, 1]
                    "news_sentiment_score":   round(news_sentiment_score, 4),
                    "fundamental_event_score": round(fundamental_event_score, 4),
                }
        except Exception as exc:
            logger.warning("DynamicCoreSelector: news signal fetch failed: %s", exc)

        # Fill missing with neutral 0.5
        for ticker in self.pool:
            signals.setdefault(
                ticker,
                {
                    "bullish": 0,
                    "bearish": 0,
                    "neutral": 0,
                    "net_bullish_ratio": 0.5,
                    "news_sentiment_score": 0.5,
                    "fundamental_event_score": 0.5,
                },
            )
        return signals

    def _fetch_volume_trends(self) -> dict[str, dict[str, Any]]:
        """Compute a simple volume trend score: avg(last 5d) / avg(last 20d)."""
        tickers = list(self.pool)
        result: dict[str, dict[str, Any]] = {}
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            data = yf.download(
                tickers, period="2mo", interval="1d",
                auto_adjust=True, progress=False, threads=False, timeout=8,
            )
            volume = data["Volume"] if "Volume" in data.columns else None
            if volume is None:
                raise ValueError("no Volume column")
            for t in tickers:
                try:
                    v = volume[t].dropna()
                    if len(v) < 10:
                        result[t] = {"volume_trend_score": 0.5}
                        continue
                    avg5  = float(v.iloc[-5:].mean())
                    avg20 = float(v.iloc[-20:].mean())
                    ratio = avg5 / avg20 if avg20 else 1.0
                    # ratio > 1 = rising volume; cap sigmoid at reasonable range
                    score = _sigmoid((ratio - 1.0) / 0.3)
                    result[t] = {
                        "volume_trend_score": round(score, 4),
                        "vol_ratio_5_20": round(ratio, 3),
                    }
                except Exception:
                    result[t] = {"volume_trend_score": 0.5}
        except Exception as exc:
            logger.warning("DynamicCoreSelector: volume fetch failed: %s", exc)
            for t in tickers:
                result.setdefault(t, {"volume_trend_score": 0.5})
        return result

    # ── DB ─────────────────────────────────────────────────────────────────────

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dynamic_core_selections (
                    month       TEXT PRIMARY KEY,
                    selected    TEXT NOT NULL,  -- JSON list of tickers
                    scores_json TEXT NOT NULL,  -- JSON list of score dicts
                    created_at  TEXT NOT NULL
                )
                """
            )

    def _save(self, selected: list[str], month: str) -> None:
        try:
            scored = self.score_pool()
        except Exception:
            scored = []
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO dynamic_core_selections (month, selected, scores_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(month) DO UPDATE SET
                    selected   = excluded.selected,
                    scores_json = excluded.scores_json,
                    created_at = excluded.created_at
                """,
                (month, json.dumps(selected), json.dumps(scored),
                 datetime.now(timezone.utc).isoformat()),
            )

    def _load_cached(self) -> dict[str, Any] | None:
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT month, selected, scores_json, created_at
                FROM dynamic_core_selections
                ORDER BY month DESC LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        d = self.store.row_to_dict(row)
        d["selected"]    = json.loads(d["selected"])
        d["scores_json"] = json.loads(d["scores_json"])
        return d


# ── Utility ────────────────────────────────────────────────────────────────────

def _month_key() -> str:
    """Return YYYY-MM string for the current month."""
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _safe_return(price_dict: dict[str, Any], key: str) -> float:
    v = price_dict.get(key, 0.0)
    return float(v) if v is not None else 0.0


def _sigmoid(x: float) -> float:
    """Smooth S-curve mapping any real → (0, 1). x=0 → 0.5."""
    import math
    try:
        return 1.0 / (1.0 + math.exp(-x))
    except OverflowError:
        return 0.0 if x < 0 else 1.0
