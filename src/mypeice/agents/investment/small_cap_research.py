"""Small-cap research pipeline: discover, score, enrich, cache."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Generator


@dataclass
class SmallCapCandidate:
    ticker: str
    market_cap: float
    momentum_score: float
    quick_take: str
    thesis: dict
    cached_at: str


class SmallCapResearchService:
    MKTCAP_THRESHOLD = 5_000_000_000  # $5B

    def __init__(
        self,
        *,
        gem_service: Any,
        db_path: str = "",
    ) -> None:
        self.gem_service = gem_service
        self._db_path = db_path or self._default_db_path()
        self._ensure_table()

    @staticmethod
    def _default_db_path() -> str:
        import os
        base = os.path.dirname(__file__)
        return os.path.join(base, "..", "..", "investment.db")

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_table(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS small_cap_candidates (
                    ticker TEXT PRIMARY KEY,
                    market_cap REAL,
                    momentum_score REAL,
                    quick_take TEXT,
                    thesis TEXT,
                    cached_at TEXT NOT NULL
                )
                """
            )

    def discover(self, max_tickers: int = 80) -> list[str]:
        """Return deduplicated small-cap tickers (mktcap < $5B)."""
        raw = self._fetch_screener_tickers()
        seen: set[str] = set()
        result: list[str] = []
        for ticker in raw:
            if ticker in seen:
                continue
            seen.add(ticker)
            cap = self._get_market_cap(ticker)
            if cap is not None and cap < self.MKTCAP_THRESHOLD:
                result.append(ticker)
            if len(result) >= max_tickers:
                break
        return result

    def _fetch_screener_tickers(self) -> list[str]:
        """Pull candidate tickers from yfinance screeners and news RSS."""
        tickers: list[str] = []
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            for screen in ("small_cap_gainers", "most_actives"):
                try:
                    screener = yf.Screener()
                    screener.set_predefined_body(screen)
                    quotes = (screener.response or {}).get("quotes") or []
                    for q in quotes[:30]:
                        sym = (q.get("symbol") or "").strip().upper()
                        if sym and 2 <= len(sym) <= 5 and sym.isalpha():
                            tickers.append(sym)
                except Exception:
                    continue
        except ImportError:
            pass

        try:
            from mypeice.agents.investment.discovery import MarketDiscoveryService
            ds = MarketDiscoveryService()
            for theme in ("small cap stocks", "micro cap stocks", "emerging growth stocks"):
                tickers.extend(ds._extract_tickers_from_news_rss(theme, days=7))
        except Exception:
            pass

        return tickers

    def _get_market_cap(self, ticker: str) -> float | None:
        """Return market cap in USD via yfinance fast_info, or None on failure."""
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            info = yf.Ticker(ticker).fast_info
            cap = getattr(info, "market_cap", None)
            return float(cap) if cap else None
        except Exception:
            return None

    def score(self, tickers: list[str]) -> list[dict[str, Any]]:
        """Score tickers using GemBacktestService momentum scoring."""
        if not tickers:
            return []
        try:
            result = self.gem_service.get_current_candidates(
                universe=tickers,
                top_n=len(tickers),
                lookback_days=126,
            )
            return result.get("candidates", [])
        except Exception:
            return []

    def get_candidates(self, top_n: int = 5) -> list[SmallCapCandidate]:
        """Return top_n small-cap candidates; use 24h SQLite cache."""
        try:
            cached = self._load_cache()
            if cached:
                return cached[:top_n]
            return self._refresh(top_n)
        except Exception:
            return []

    def _load_cache(self) -> list[SmallCapCandidate]:
        """Return non-stale cached candidates, or [] if cache is empty/stale."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM small_cap_candidates WHERE cached_at > ? ORDER BY momentum_score DESC",
                (cutoff,),
            ).fetchall()
        return [self._row_to_candidate(r) for r in rows]

    def _refresh(self, top_n: int) -> list[SmallCapCandidate]:
        """Run full pipeline: discover -> score -> enrich -> persist -> return."""
        from mypeice.agents.investment.ai_synthesis import synthesize_gem_thesis

        tickers = self.discover()
        if not tickers:
            return []

        scored = self.score(tickers)
        if not scored:
            return []

        now = datetime.now(timezone.utc).isoformat()
        candidates: list[SmallCapCandidate] = []
        for item in scored[:top_n]:
            ticker = item.get("ticker", "")
            score = float(item.get("score", 0))
            cap = self._get_market_cap(ticker) or 0.0
            thesis = synthesize_gem_thesis(ticker=ticker, score=score, market_cap=cap)
            candidate = SmallCapCandidate(
                ticker=ticker,
                market_cap=cap,
                momentum_score=score,
                quick_take=thesis.get("quick_take", ""),
                thesis=thesis,
                cached_at=now,
            )
            candidates.append(candidate)

        self._persist(candidates)
        return candidates

    def _persist(self, candidates: list[SmallCapCandidate]) -> None:
        with self._connect() as conn:
            for c in candidates:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO small_cap_candidates
                    (ticker, market_cap, momentum_score, quick_take, thesis, cached_at)
                    VALUES (?,?,?,?,?,?)
                    """,
                    (c.ticker, c.market_cap, c.momentum_score, c.quick_take,
                     json.dumps(c.thesis), c.cached_at),
                )

    def _row_to_candidate(self, row: sqlite3.Row) -> SmallCapCandidate:
        return SmallCapCandidate(
            ticker=row["ticker"],
            market_cap=row["market_cap"] or 0.0,
            momentum_score=row["momentum_score"] or 0.0,
            quick_take=row["quick_take"] or "",
            thesis=json.loads(row["thesis"] or "{}"),
            cached_at=row["cached_at"],
        )

    def get_by_ticker(self, ticker: str) -> SmallCapCandidate | None:
        """Look up a single ticker from the cache. Returns None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM small_cap_candidates WHERE ticker = ?",
                (ticker.upper(),),
            ).fetchone()
        return self._row_to_candidate(row) if row else None
