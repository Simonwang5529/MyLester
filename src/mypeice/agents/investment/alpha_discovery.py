"""Alpha Discovery Agent — 6-layer theme-first market opportunity scanner.

Answers one question: where are new market themes forming over the next 6-24 months?

Layer 1 — Theme Discovery: scan 15 fixed themes via Google News RSS
Layer 2 — Narrative Velocity: compare current snapshot vs previous (SQLite)
Layer 3 — Supply Chain Discovery: LLM maps top themes to beneficiary tickers
Layer 4 — Institutional Detection: yfinance institutional/insider signals
Layer 5 — Explosive Potential Score: composite 0-100
Layer 6 — Pre-Explosion Filter: market cap < $20B, rev growth > 30%, etc.

Score weights (guard against LLM news bias):
    20% narrative velocity   25% revenue acceleration
    25% institutional        20% price confirmation
    10% LLM theme relevance
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote_plus
from xml.etree import ElementTree

import httpx

# ── Theme catalogue ───────────────────────────────────────────────────────────

DISCOVERY_THEMES: list[dict[str, Any]] = [
    {
        "key": "ai_infrastructure",
        "name": "AI Infrastructure",
        "queries": ["AI data center investment chips", "AI infrastructure power demand"],
    },
    {
        "key": "quantum_computing",
        "name": "Quantum Computing",
        "queries": ["quantum computing breakthrough stocks", "quantum computing investment 2025"],
    },
    {
        "key": "optical_networking",
        "name": "Optical Networking",
        "queries": ["800G optical networking AI data center", "optical interconnect transceiver"],
    },
    {
        "key": "nuclear_energy",
        "name": "Nuclear & SMR Energy",
        "queries": [
            "nuclear energy small modular reactor data center",
            "SMR nuclear power investment",
        ],
    },
    {
        "key": "defense_tech",
        "name": "Defense Tech & Autonomous Systems",
        "queries": ["defense technology AI drone autonomous", "defense stocks spending"],
    },
    {
        "key": "biotech_ai",
        "name": "AI-Driven Biotech & GLP-1",
        "queries": ["AI drug discovery biotech investment", "GLP-1 weight loss obesity drug"],
    },
    {
        "key": "humanoid_robotics",
        "name": "Humanoid Robotics",
        "queries": ["humanoid robot stocks investment", "robotics automation manufacturing"],
    },
    {
        "key": "space_satellite",
        "name": "Space & Satellite Broadband",
        "queries": ["satellite internet broadband stocks", "space launch vehicle investment"],
    },
    {
        "key": "energy_storage",
        "name": "Energy Storage & Grid",
        "queries": ["grid energy storage battery investment", "power grid infrastructure spending"],
    },
    {
        "key": "cybersecurity",
        "name": "AI Cybersecurity",
        "queries": ["AI cybersecurity threat detection", "zero trust network security stocks"],
    },
    {
        "key": "fintech_crypto",
        "name": "Fintech & Digital Assets",
        "queries": [
            "cryptocurrency regulation adoption institutional",
            "fintech AI payments investment",
        ],
    },
    {
        "key": "longevity",
        "name": "Longevity & Anti-Aging",
        "queries": [
            "longevity anti-aging investment biotech",
            "life extension drugs clinical trial",
        ],
    },
    {
        "key": "autonomous_vehicles",
        "name": "Autonomous Vehicles & Robotaxi",
        "queries": [
            "self-driving cars robotaxi deployment",
            "autonomous vehicle regulation approval",
        ],
    },
    {
        "key": "advanced_semis",
        "name": "Advanced Packaging & HBM Memory",
        "queries": [
            "HBM memory chip packaging CoWoS advanced",
            "chiplet 3D packaging semiconductor",
        ],
    },
    {
        "key": "ar_vr",
        "name": "AR/VR & Spatial Computing",
        "queries": [
            "augmented reality glasses investment spatial computing",
            "AR VR headset enterprise",
        ],
    },
]

# LLM sometimes returns company names or alternative symbols.
# Map common mistakes to the correct yfinance symbol.
_TICKER_ALIASES: dict[str, str] = {
    "TSMC": "TSM",          # Taiwan Semiconductor → TSM
    "GOOGLE": "GOOGL",
    "ALPHABET": "GOOGL",
    "FACEBOOK": "META",
    "TWITTER": "X",
    "AMAZON": "AMZN",
    "TESLA": "TSLA",
    "MICROSOFT": "MSFT",
    "APPLE": "AAPL",
    "SAMSUNG": "005930.KS",
    "KLAC": "KLAC",         # KLA Corporation — KLAC, not KLA
}

# Symbols that look like tickers but are never valid US equities
_TICKER_BLOCKLIST: frozenset[str] = frozenset({
    "TSMC", "CNN", "NPR", "WSJ", "BBC", "AOL", "BNN",
    "FDA", "SEC", "FED", "GDP", "EPS", "ETF", "IPO",
    "AUM", "YTD", "MOM", "QOQ", "YOY", "EV", "AI",
    "PC", "PLC", "LP", "GP", "SK", "KLA", "SGX",
    "CHIPS", "NODX", "EMEA", "MAHA",
})

# Fallback supply chain map used when LLM is unavailable
_FALLBACK_SUPPLY_CHAINS: dict[str, list[dict[str, str]]] = {
    "ai_infrastructure": [
        {"ticker": "NVDA", "role": "direct", "description": "GPU compute — dominant AI chip"},
        {"ticker": "ALAB", "role": "direct", "description": "Custom ASIC for AI clusters"},
        {"ticker": "VRT", "role": "indirect", "description": "Data center cooling and power"},
    ],
    "quantum_computing": [
        {"ticker": "IONQ", "role": "direct", "description": "Trapped-ion quantum hardware"},
        {"ticker": "RGTI", "role": "direct", "description": "Superconducting quantum chips"},
        {"ticker": "QBTS", "role": "direct", "description": "Quantum annealing systems"},
    ],
    "optical_networking": [
        {"ticker": "AAOI", "role": "direct", "description": "400G/800G optical transceivers"},
        {"ticker": "LITE", "role": "direct", "description": "Optical components and lasers"},
        {"ticker": "CRDO", "role": "indirect", "description": "High-speed connectivity chips"},
    ],
    "nuclear_energy": [
        {"ticker": "OKLO", "role": "direct", "description": "Microreactor for data centers"},
        {"ticker": "NNE", "role": "direct", "description": "Nuclear energy developer"},
        {"ticker": "BWXT", "role": "indirect", "description": "Nuclear components manufacturer"},
    ],
    "humanoid_robotics": [
        {"ticker": "TSLA", "role": "direct", "description": "Optimus humanoid robot"},
        {"ticker": "NVDA", "role": "indirect", "description": "AI compute for robot perception"},
        {"ticker": "ISRG", "role": "indirect", "description": "Surgical robotics pioneer"},
    ],
    "space_satellite": [
        {"ticker": "RKLB", "role": "direct", "description": "Launch vehicles and satellite buses"},
        {"ticker": "ASTS", "role": "direct", "description": "Space-based cellular broadband"},
        {"ticker": "SPCE", "role": "indirect", "description": "Commercial space access"},
    ],
    "energy_storage": [
        {"ticker": "FLNC", "role": "direct", "description": "Utility-scale battery storage"},
        {"ticker": "STEM", "role": "direct", "description": "AI-driven energy storage"},
        {"ticker": "VRT", "role": "indirect", "description": "Power conversion and grid"},
    ],
}


# ── Data models ───────────────────────────────────────────────────────────────

@dataclass
class ThemeSnapshot:
    theme_key: str
    theme_name: str
    news_count: int
    prev_count: int
    velocity_score: float
    top_headlines: list[str] = field(default_factory=list)


@dataclass
class SupplyChainEntry:
    ticker: str
    role: str
    description: str
    confidence: float = 0.7


@dataclass
class SupplyChainMap:
    theme_key: str
    theme_name: str
    entries: list[SupplyChainEntry] = field(default_factory=list)


@dataclass
class CandidateScore:
    ticker: str
    themes: list[str]
    market_cap: float
    revenue_growth_pct: float
    institutional_pct: float
    price_vs_52w_high: float
    momentum_1m: float
    narrative_velocity: float
    llm_confidence: float
    composite_score: float
    early_setup_score: float
    rationale: str
    is_pre_explosion: bool = False


@dataclass
class AlphaReport:
    run_at: str
    top_themes: list[ThemeSnapshot]
    supply_chains: list[SupplyChainMap]
    candidates: list[CandidateScore]
    pre_explosion_picks: list[CandidateScore]
    top5_summary: str
    data_quality_note: str


# ── Service ───────────────────────────────────────────────────────────────────

class AlphaDiscoveryService:
    """Orchestrates all 6 discovery layers and returns an AlphaReport."""

    _MARKET_CAP_THRESHOLD = 20_000_000_000  # $20B
    _REV_GROWTH_THRESHOLD = 0.30
    _VELOCITY_THRESHOLD = 1.0
    _INSTITUTIONAL_THRESHOLD = 0.15
    _PRICE_RANGE_THRESHOLD = 0.40

    def __init__(
        self,
        db_path: str = "",
        timeout_seconds: float = 8.0,
        max_per_theme: int = 10,
        top_themes_n: int = 5,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_per_theme = max_per_theme
        self.top_themes_n = top_themes_n
        self._db_path = db_path or self._default_db_path()
        self._ensure_tables()

    @staticmethod
    def _default_db_path() -> str:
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

    def _ensure_tables(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alpha_theme_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_at TEXT NOT NULL,
                    theme_key TEXT NOT NULL,
                    news_count INTEGER NOT NULL,
                    cached_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alpha_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_at TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    cached_at TEXT NOT NULL
                )
                """
            )

    # ── Public API ─────────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        """Run the full 6-layer analysis. Returns a serialisable dict."""
        run_at = datetime.now(timezone.utc).isoformat()
        quality_notes: list[str] = []

        # Layer 1 + 2: Theme discovery and velocity
        themes = self._discover_themes(run_at, quality_notes)

        # Sort by velocity, take top N
        top_themes = sorted(
            themes, key=lambda t: t.velocity_score, reverse=True
        )[: self.top_themes_n]

        # Layer 3: Supply chain discovery via LLM
        supply_chains = self._discover_supply_chains(top_themes, quality_notes)

        # Collect candidate tickers from supply chains + a seed set
        candidate_tickers = self._collect_candidate_tickers(supply_chains)

        # Layer 4 + 5: Fetch fundamentals and score
        theme_velocity_map = {t.theme_key: t.velocity_score for t in themes}
        chain_confidence_map = self._build_confidence_map(supply_chains)
        candidates = self._score_candidates(
            candidate_tickers, theme_velocity_map, chain_confidence_map, quality_notes
        )

        # Layer 6: Pre-explosion filter
        pre_explosion = self._filter_pre_explosion(candidates)

        # LLM narrative summary
        summary = self._generate_summary(top_themes, pre_explosion, quality_notes)

        report = AlphaReport(
            run_at=run_at,
            top_themes=top_themes,
            supply_chains=supply_chains,
            candidates=sorted(candidates, key=lambda c: c.composite_score, reverse=True),
            pre_explosion_picks=pre_explosion,
            top5_summary=summary,
            data_quality_note="; ".join(quality_notes) if quality_notes else "All data sources OK",
        )

        # Persist report
        report_dict = self._report_to_dict(report)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO alpha_reports (run_at, report_json, cached_at) VALUES (?, ?, ?)",
                (run_at, json.dumps(report_dict), run_at),
            )

        return report_dict

    def get_latest(self) -> dict[str, Any] | None:
        """Return the most recent cached AlphaReport, or None if no run yet."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM alpha_reports ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["report_json"])

    # ── Layer 1 + 2: Theme discovery + velocity ────────────────────────────────

    def _discover_themes(self, run_at: str, quality_notes: list[str]) -> list[ThemeSnapshot]:
        snapshots: list[ThemeSnapshot] = []

        with self._connect() as conn:
            prev_rows = conn.execute(
                """
                SELECT theme_key, news_count
                FROM alpha_theme_snapshots
                WHERE id IN (
                    SELECT MAX(id) FROM alpha_theme_snapshots
                    WHERE run_at < ?
                    GROUP BY theme_key
                )
                """,
                (run_at,),
            ).fetchall()
        prev_counts: dict[str, int] = {r["theme_key"]: r["news_count"] for r in prev_rows}

        cutoff = datetime.now(timezone.utc) - timedelta(days=30)

        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
            for theme in DISCOVERY_THEMES:
                count, headlines = self._fetch_theme_headlines(client, theme, cutoff)
                prev = prev_counts.get(theme["key"], 0)

                if prev == 0:
                    # First run — velocity is normalised absolute count (max ~20 per theme)
                    velocity = min(count / 10.0, 3.0)
                else:
                    velocity = (count / prev) - 1.0

                snapshots.append(
                    ThemeSnapshot(
                        theme_key=theme["key"],
                        theme_name=theme["name"],
                        news_count=count,
                        prev_count=prev,
                        velocity_score=round(velocity, 3),
                        top_headlines=headlines[: 5],
                    )
                )

        # Persist snapshots
        with self._connect() as conn:
            for snap in snapshots:
                conn.execute(
                    "INSERT INTO alpha_theme_snapshots "
                    "(run_at, theme_key, news_count, cached_at) VALUES (?, ?, ?, ?)",
                    (run_at, snap.theme_key, snap.news_count, run_at),
                )

        failed = [s.theme_key for s in snapshots if s.news_count == 0]
        if failed:
            quality_notes.append(f"No headlines found for: {', '.join(failed)}")

        return snapshots

    def _fetch_theme_headlines(
        self,
        client: httpx.Client,
        theme: dict[str, Any],
        cutoff: datetime,
    ) -> tuple[int, list[str]]:
        all_headlines: list[str] = []

        for query in theme["queries"]:
            url = (
                f"https://news.google.com/rss/search?q={quote_plus(query)}"
                "&hl=en-US&gl=US&ceid=US:en"
            )
            try:
                resp = client.get(url)
                resp.raise_for_status()
                root = ElementTree.fromstring(resp.text)
                for item in root.iter("item"):
                    pub_date = item.findtext("pubDate", "")
                    title = item.findtext("title", "").strip()
                    if not title:
                        continue
                    if pub_date:
                        try:
                            from email.utils import parsedate_to_datetime
                            pub_dt = parsedate_to_datetime(pub_date)
                            if pub_dt.tzinfo is None:
                                pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                            if pub_dt < cutoff:
                                continue
                        except Exception:
                            pass
                    all_headlines.append(title)
            except Exception:
                pass

        # Deduplicate
        seen: set[str] = set()
        unique: list[str] = []
        for h in all_headlines:
            key = h.lower()[:60]
            if key not in seen:
                seen.add(key)
                unique.append(h)

        return len(unique), unique

    # ── Layer 3: Supply chain discovery ───────────────────────────────────────

    def _discover_supply_chains(
        self, top_themes: list[ThemeSnapshot], quality_notes: list[str]
    ) -> list[SupplyChainMap]:
        theme_list = [{"key": t.theme_key, "name": t.theme_name} for t in top_themes]
        llm_result = self._llm_supply_chains(theme_list)

        if llm_result is None:
            quality_notes.append("LLM unavailable for supply chain — using fallback map")
            return self._fallback_supply_chains(top_themes)

        return llm_result

    def _llm_supply_chains(
        self, themes: list[dict[str, str]]
    ) -> list[SupplyChainMap] | None:
        system = (
            "You are a supply chain analyst. Given a list of investment themes, "
            "map each theme to 3-5 publicly traded companies that would directly or "
            "indirectly benefit. Focus on smaller, less obvious beneficiaries rather "
            "than mega-caps everyone already knows. Return ONLY valid JSON, no commentary."
        )
        theme_text = "\n".join(f"- {t['key']}: {t['name']}" for t in themes)
        user = (
            f"For each of these themes, list 3-5 beneficiary companies:\n{theme_text}\n\n"
            "Return JSON array:\n"
            "[\n"
            '  {"theme_key": "...", "theme_name": "...", "entries": [\n'
            '    {"ticker": "XXXX", "role": "direct|indirect", '
            '"description": "one sentence", "confidence": 0.0-1.0}\n'
            "  ]}\n"
            "]"
        )
        raw = _call(system, user, max_tokens=1500)
        if raw is None:
            return None

        try:
            # Extract JSON from response
            start = raw.find("[")
            end = raw.rfind("]") + 1
            if start == -1 or end == 0:
                return None
            data = json.loads(raw[start:end])
            result: list[SupplyChainMap] = []
            for item in data:
                entries = [
                    SupplyChainEntry(
                        ticker=e.get("ticker", "").upper().strip(),
                        role=e.get("role", "indirect"),
                        description=e.get("description", ""),
                        confidence=float(e.get("confidence", 0.7)),
                    )
                    for e in item.get("entries", [])
                    if e.get("ticker")
                ]
                result.append(
                    SupplyChainMap(
                        theme_key=item.get("theme_key", ""),
                        theme_name=item.get("theme_name", ""),
                        entries=entries,
                    )
                )
            return result if result else None
        except Exception:
            return None

    def _fallback_supply_chains(self, top_themes: list[ThemeSnapshot]) -> list[SupplyChainMap]:
        result: list[SupplyChainMap] = []
        for t in top_themes:
            raw_entries = _FALLBACK_SUPPLY_CHAINS.get(t.theme_key, [])
            entries = [
                SupplyChainEntry(
                    ticker=e["ticker"],
                    role=e["role"],
                    description=e["description"],
                    confidence=0.6,
                )
                for e in raw_entries
            ]
            result.append(
                SupplyChainMap(
                    theme_key=t.theme_key, theme_name=t.theme_name, entries=entries
                )
            )
        return result

    # ── Layer 4 + 5: Scoring ──────────────────────────────────────────────────

    def _collect_candidate_tickers(self, supply_chains: list[SupplyChainMap]) -> set[str]:
        tickers: set[str] = set()
        for chain in supply_chains:
            for entry in chain.entries:
                raw = (entry.ticker or "").strip().upper()
                if not raw or not (2 <= len(raw) <= 5):
                    continue
                # Apply alias map (TSMC → TSM, GOOGLE → GOOGL, etc.)
                resolved = _TICKER_ALIASES.get(raw, raw)
                # Skip if in blocklist (non-equity abbreviations)
                if resolved in _TICKER_BLOCKLIST:
                    continue
                # Basic format guard: only A-Z letters
                if not re.fullmatch(r"[A-Z]{1,5}", resolved):
                    continue
                tickers.add(resolved)
        return tickers

    def _build_confidence_map(
        self, supply_chains: list[SupplyChainMap]
    ) -> dict[str, tuple[list[str], float]]:
        """Map ticker -> (list of theme_keys, max_confidence)."""
        result: dict[str, tuple[list[str], float]] = {}
        for chain in supply_chains:
            for entry in chain.entries:
                existing_themes, existing_conf = result.get(entry.ticker, ([], 0.0))
                if chain.theme_key not in existing_themes:
                    existing_themes = existing_themes + [chain.theme_key]
                result[entry.ticker] = (existing_themes, max(existing_conf, entry.confidence))
        return result

    def _score_candidates(
        self,
        tickers: set[str],
        theme_velocity_map: dict[str, float],
        chain_confidence_map: dict[str, tuple[list[str], float]],
        quality_notes: list[str],
    ) -> list[CandidateScore]:
        fundamentals = self._fetch_fundamentals(tickers, quality_notes)
        scores: list[CandidateScore] = []

        for ticker in tickers:
            fund = fundamentals.get(ticker, {})
            themes, llm_conf = chain_confidence_map.get(ticker, ([], 0.5))

            # Narrative velocity: average velocity of themes this ticker appears in
            theme_vels = [theme_velocity_map.get(k, 0.0) for k in themes]
            narrative_v = sum(theme_vels) / len(theme_vels) if theme_vels else 0.0

            market_cap = fund.get("market_cap", 0.0)
            rev_growth = fund.get("revenue_growth", 0.0)
            inst_pct = fund.get("institutional_pct", 0.0)
            price_vs_52h = fund.get("price_vs_52w_high", 0.0)
            mom_1m = fund.get("momentum_1m", 0.0)
            early_setup = self._early_setup_score(
                price_vs_52h=price_vs_52h,
                momentum_1m=mom_1m,
                narrative_v=narrative_v,
                inst_pct=inst_pct,
            )

            # Normalise each component to 0-1
            vel_norm = min(max(narrative_v + 1.0, 0.0) / 4.0, 1.0)  # -1 to 3 → 0 to 1
            rev_norm = min(max(rev_growth, 0.0), 1.5) / 1.5           # 0 to 150% → 0 to 1
            inst_norm = min(inst_pct, 1.0)                             # 0-100% → 0-1
            price_norm = early_setup
            llm_norm = min(max(llm_conf, 0.0), 1.0)

            composite = (
                0.20 * vel_norm
                + 0.25 * rev_norm
                + 0.25 * inst_norm
                + 0.20 * price_norm
                + 0.10 * llm_norm
            ) * 100.0

            rationale = self._build_rationale(
                ticker, themes, narrative_v, rev_growth, inst_pct, price_vs_52h, llm_conf
            )

            scores.append(
                CandidateScore(
                    ticker=ticker,
                    themes=themes,
                    market_cap=market_cap,
                    revenue_growth_pct=round(rev_growth * 100, 1),
                    institutional_pct=round(inst_pct * 100, 1),
                    price_vs_52w_high=round(price_vs_52h, 3),
                    momentum_1m=round(mom_1m * 100, 1),
                    narrative_velocity=round(narrative_v, 3),
                    llm_confidence=round(llm_conf, 2),
                    composite_score=round(composite, 1),
                    early_setup_score=round(early_setup * 100, 1),
                    rationale=rationale,
                )
            )

        return scores

    def _fetch_fundamentals(
        self, tickers: set[str], quality_notes: list[str]
    ) -> dict[str, dict[str, float]]:
        result: dict[str, dict[str, float]] = {}
        failed: list[str] = []

        try:
            import yfinance as yf  # type: ignore[import-untyped]
        except ImportError:
            quality_notes.append("yfinance not installed — fundamental data unavailable")
            return result

        for ticker in tickers:
            try:
                stock = yf.Ticker(ticker)
                info = getattr(stock, "info", {}) or {}
                fast = getattr(stock, "fast_info", None)

                current_price = None
                if fast is not None:
                    current_price = getattr(fast, "last_price", None)
                if current_price is None:
                    current_price = info.get("currentPrice") or info.get("regularMarketPrice")

                high_52w = info.get("fiftyTwoWeekHigh") or 0.0
                low_52w = info.get("fiftyTwoWeekLow") or 0.0
                price_vs_52h = 0.5
                if high_52w > low_52w and current_price:
                    price_vs_52h = (float(current_price) - low_52w) / (high_52w - low_52w)

                # 1-month momentum via historical
                momentum_1m = 0.0
                try:
                    hist = stock.history(period="35d", interval="1d", auto_adjust=True)
                    if hist is not None and len(hist) >= 5:
                        price_now = float(hist["Close"].iloc[-1])
                        price_1m = float(hist["Close"].iloc[0])
                        momentum_1m = (price_now - price_1m) / price_1m if price_1m else 0.0
                except Exception:
                    pass

                result[ticker] = {
                    "market_cap": float(info.get("marketCap") or 0.0),
                    "revenue_growth": float(info.get("revenueGrowth") or 0.0),
                    "institutional_pct": float(info.get("heldPercentInstitutions") or 0.0),
                    "price_vs_52w_high": price_vs_52h,
                    "momentum_1m": momentum_1m,
                }
            except Exception:
                failed.append(ticker)
                result[ticker] = {
                    "market_cap": 0.0,
                    "revenue_growth": 0.0,
                    "institutional_pct": 0.0,
                    "price_vs_52w_high": 0.5,
                    "momentum_1m": 0.0,
                }

        if failed:
            quality_notes.append(f"No yfinance data for: {', '.join(sorted(failed))}")

        return result

    def _build_rationale(
        self,
        ticker: str,
        themes: list[str],
        velocity: float,
        rev_growth: float,
        inst_pct: float,
        price_vs_52h: float,
        llm_conf: float,
    ) -> str:
        parts: list[str] = []
        if themes:
            parts.append(f"themes: {', '.join(themes[:2])}")
        if velocity > 0.5:
            parts.append(f"narrative velocity +{velocity:.0%}")
        if rev_growth > 0.20:
            parts.append(f"rev growth {rev_growth:.0%}")
        if inst_pct > 0.20:
            parts.append(f"institutional {inst_pct:.0%}")
        if 0.65 <= price_vs_52h <= 0.92:
            parts.append("tightening below breakout")
        elif price_vs_52h > 0.97:
            parts.append("already very extended")
        elif price_vs_52h < 0.30:
            parts.append("far from 52w high — potential recovery")
        return "; ".join(parts) if parts else "supply chain beneficiary"

    # ── Layer 6: Pre-explosion filter ─────────────────────────────────────────

    def _filter_pre_explosion(self, candidates: list[CandidateScore]) -> list[CandidateScore]:
        result: list[CandidateScore] = []
        for c in candidates:
            market_cap_ok = 0 < c.market_cap < self._MARKET_CAP_THRESHOLD
            rev_ok = c.revenue_growth_pct > self._REV_GROWTH_THRESHOLD * 100
            velocity_ok = c.narrative_velocity > self._VELOCITY_THRESHOLD
            inst_ok = c.institutional_pct > self._INSTITUTIONAL_THRESHOLD * 100
            price_ok = 0.55 <= c.price_vs_52w_high <= 0.94
            setup_ok = c.early_setup_score >= 55.0
            if market_cap_ok and rev_ok and velocity_ok and inst_ok and price_ok and setup_ok:
                c.is_pre_explosion = True
                result.append(c)
        return sorted(
            result,
            key=lambda x: (x.early_setup_score, x.composite_score),
            reverse=True,
        )

    @staticmethod
    def _early_setup_score(
        *,
        price_vs_52h: float,
        momentum_1m: float,
        narrative_v: float,
        inst_pct: float,
    ) -> float:
        """Prefer names tightening below highs, not already fully extended."""
        price_band = _band_score(
            price_vs_52h,
            floor=0.35,
            sweet_low=0.62,
            sweet_high=0.88,
            ceiling=0.98,
        )
        momentum_band = _band_score(
            momentum_1m,
            floor=-0.05,
            sweet_low=0.04,
            sweet_high=0.18,
            ceiling=0.35,
        )
        velocity_score = min(1.0, max(0.0, (narrative_v + 0.2) / 1.8))
        inst_score = min(1.0, max(0.0, inst_pct / 0.35))
        return (
            0.35 * price_band
            + 0.30 * momentum_band
            + 0.20 * velocity_score
            + 0.15 * inst_score
        )

    # ── LLM summary ───────────────────────────────────────────────────────────

    def _generate_summary(
        self,
        top_themes: list[ThemeSnapshot],
        pre_explosion: list[CandidateScore],
        quality_notes: list[str],
    ) -> str:
        theme_lines = "\n".join(
            f"- {t.theme_name} (velocity: {t.velocity_score:+.2f}, {t.news_count} headlines)"
            for t in top_themes[:5]
        )
        pick_lines = (
            "\n".join(f"- {c.ticker}: {c.rationale}" for c in pre_explosion[:5])
            if pre_explosion
            else "No pre-explosion candidates identified in this scan."
        )

        system = (
            "You are a theme-first investment analyst. Write a concise 3-4 sentence "
            "narrative for an investor summarising the top emerging themes and early "
            "opportunities. Focus on WHY these themes are accelerating, not just listing them. "
            "Be specific. Do not recommend buying any stock directly."
        )
        user = (
            f"Top 5 emerging themes by narrative velocity:\n{theme_lines}\n\n"
            f"Early-stage candidates passing all filters:\n{pick_lines}\n\n"
            "Write the summary narrative."
        )
        raw = _call(system, user, max_tokens=300)

        if raw:
            return raw

        # Fallback: plain text
        quality_notes.append("LLM unavailable for summary — using plain text")
        names = [t.theme_name for t in top_themes[:5]]
        picks = [c.ticker for c in pre_explosion[:3]]
        s = f"Top emerging themes: {', '.join(names)}."
        if picks:
            s += f" Early-stage candidates: {', '.join(picks)}."
        return s

    # ── Serialisation ─────────────────────────────────────────────────────────

    def _report_to_dict(self, report: AlphaReport) -> dict[str, Any]:
        def _asdict_safe(obj: Any) -> Any:
            if hasattr(obj, "__dataclass_fields__"):
                return {k: _asdict_safe(v) for k, v in asdict(obj).items()}
            if isinstance(obj, list):
                return [_asdict_safe(i) for i in obj]
            return obj

        return _asdict_safe(report)


# ── LLM helper (Anthropic-first, OpenAI fallback) ────────────────────────────
# Matches the pattern in thinking.py — untyped _client() wrapper avoids
# mypy union-attr errors on the Anthropic content block types.

_ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4.1-mini")


def _anthropic_client():  # intentionally untyped — matches thinking.py pattern
    try:
        import anthropic  # type: ignore[import-untyped]
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            return None
        return "anthropic", anthropic.Anthropic(api_key=api_key)
    except ImportError:
        return None


def _call(system: str, user: str, max_tokens: int = 512) -> str | None:
    client_info = _anthropic_client()
    try:
        if client_info is not None:
            provider, client = client_info
            if provider == "anthropic":
                msg = client.messages.create(
                    model=_ANTHROPIC_MODEL,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": user}],
                    system=system,
                )
                return msg.content[0].text.strip()
        openai_key = os.getenv("OPENAI_API_KEY")
        if not openai_key:
            return None
        from openai import OpenAI  # type: ignore[import-untyped]
        openai_client = OpenAI(api_key=openai_key)
        resp = openai_client.chat.completions.create(
            model=_OPENAI_MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
        )
        return (resp.choices[0].message.content or "").strip() or None
    except Exception:
        return None


def _band_score(
    value: float,
    *,
    floor: float,
    sweet_low: float,
    sweet_high: float,
    ceiling: float,
) -> float:
    if value <= floor or value >= ceiling:
        return 0.0
    if sweet_low <= value <= sweet_high:
        return 1.0
    if value < sweet_low:
        return (value - floor) / max(sweet_low - floor, 1e-9)
    return (ceiling - value) / max(ceiling - sweet_high, 1e-9)
