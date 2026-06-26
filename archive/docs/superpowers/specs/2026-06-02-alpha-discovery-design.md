---
name: alpha-discovery-agent
description: Alpha Discovery Agent — 6-layer theme-first market opportunity scanner integrated into the dashboard
metadata:
  type: project
---

# Alpha Discovery Agent — Design Spec

**Date:** 2026-06-02  
**Status:** implemented (commit 3c4c549)

---

## Goal

Add a new "Alpha Discovery" dashboard section that answers one question daily:

> **Where are new market themes forming over the next 6–24 months?**

Not "what's hot today" — but which *early-stage narratives* are accelerating before
the crowd arrives. The agent finds themes first, then surfaces the stocks.

Anti-pattern guard: LLM exposure bias is deliberately constrained to 10% of the
composite score. News heat alone cannot surface a candidate — fundamentals,
institutional behaviour, and price confirmation are required.

---

## Score Weights

| Signal | Weight | Source |
|--------|--------|--------|
| Narrative Velocity | 20% | Google News RSS headline counts vs prior snapshot |
| Revenue Acceleration | 25% | yfinance `revenueGrowth` |
| Institutional Accumulation | 25% | yfinance `heldPercentInstitutions`, analyst opinions |
| Price Confirmation | 20% | yfinance 52-week range position, 1-month momentum |
| LLM Theme Relevance | 10% | Supply chain confidence score from layer 3 |

---

## Architecture

### New file: `src/mypeice/agents/investment/alpha_discovery.py`

Single module, no external dependencies beyond what's already in the codebase.

### Data flow

```
POST /investment/alpha-discovery/run
  │
  ├─ Layer 1: _discover_themes()
  │     Fetch Google News RSS for 15 fixed theme queries
  │     Count headlines per theme in last 30 days
  │     Store snapshot in alpha_theme_snapshots SQLite table
  │
  ├─ Layer 2: _compute_velocity()
  │     Compare current snapshot vs previous snapshot
  │     velocity_score = (current_count / max(1, prev_count)) - 1
  │     First run: velocity_score = current_count (absolute, normalised 0–1)
  │
  ├─ Layer 3: _discover_supply_chains(top_themes)
  │     LLM call: theme → [ticker, role, description, confidence]
  │     Returns SupplyChainMap per theme
  │
  ├─ Layer 4 + 5: _score_candidates(candidate_tickers)
  │     yfinance batch: marketCap, revenueGrowth, heldPercentInstitutions,
  │                     fiftyTwoWeekHigh, fiftyTwoWeekLow, currentPrice, ret_1m
  │     Composite CandidateScore per ticker
  │
  ├─ Layer 6: _filter_pre_explosion(candidates)
  │     market_cap < $20B
  │     revenue_growth > 30%
  │     velocity_score > 1.0 (2× baseline)
  │     institutional_pct > 15%
  │     price > 40% of 52-week range
  │
  ├─ LLM: _generate_summary(top_themes, pre_explosion)
  │     Produce "Top 5 Emerging Themes" narrative paragraph
  │
  └─ Store AlphaReport JSON → alpha_reports table
     Return as API response
```

---

## Data Models

```python
@dataclass
class ThemeSnapshot:
    theme_key: str
    theme_name: str
    news_count: int          # headlines in last 30 days
    prev_count: int          # previous snapshot count (0 if first run)
    velocity_score: float    # growth rate vs previous snapshot
    top_headlines: list[str] # up to 5 representative headlines

@dataclass
class SupplyChainEntry:
    ticker: str
    role: str                # "direct" | "indirect"
    description: str         # one sentence
    confidence: float        # 0.0–1.0

@dataclass
class SupplyChainMap:
    theme_key: str
    theme_name: str
    entries: list[SupplyChainEntry]

@dataclass
class CandidateScore:
    ticker: str
    themes: list[str]        # theme keys this ticker appears in
    market_cap: float        # USD
    revenue_growth_pct: float
    institutional_pct: float
    price_vs_52w_high: float  # 0–1, where 1 = at 52-week high
    momentum_1m: float       # 1-month price return
    narrative_velocity: float
    composite_score: float   # 0–100
    rationale: str
    is_pre_explosion: bool

@dataclass
class AlphaReport:
    run_at: str              # ISO timestamp
    top_themes: list[ThemeSnapshot]   # sorted by velocity_score desc
    supply_chains: list[SupplyChainMap]
    candidates: list[CandidateScore]  # all scored, sorted by composite_score
    pre_explosion_picks: list[CandidateScore]  # layer 6 filter
    top5_summary: str        # LLM narrative paragraph
    data_quality_note: str   # e.g. "3 tickers had no yfinance data"
```

---

## SQLite Schema

Two new tables in the existing `investment.db`:

```sql
CREATE TABLE IF NOT EXISTS alpha_theme_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL,
    theme_key TEXT NOT NULL,
    news_count INTEGER NOT NULL,
    cached_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alpha_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL,
    report_json TEXT NOT NULL,
    cached_at TEXT NOT NULL
);
```

---

## Theme Catalogue (15 themes)

1. ai_infrastructure — AI Infrastructure
2. quantum_computing — Quantum Computing  
3. optical_networking — Optical Networking
4. nuclear_energy — Nuclear & SMR Energy
5. defense_tech — Defense Tech & Autonomous Systems
6. biotech_ai — AI-Driven Biotech & GLP-1
7. humanoid_robotics — Humanoid Robotics
8. space_satellite — Space & Satellite Broadband
9. energy_storage — Energy Storage & Grid
10. cybersecurity — AI Cybersecurity
11. fintech_crypto — Fintech & Digital Assets
12. longevity — Longevity & Anti-Aging
13. autonomous_vehicles — Autonomous Vehicles & Robotaxi
14. advanced_semis — Advanced Packaging & HBM Memory
15. ar_vr — AR/VR & Spatial Computing

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/investment/alpha-discovery/run` | Run full analysis (~30–60s). Returns AlphaReport JSON. |
| `GET`  | `/investment/alpha-discovery/latest` | Return latest cached report. 404 if no run yet. |

---

## Dashboard Section

New `plan-section` added below the validation section:

```
[ Alpha Discovery ]  [ Run Analysis ]  [ last run: 2 hours ago ]
├── description: score weights summary
├── LLM narrative summary (alpha-summary card)
├── Top 5 Emerging Themes
│   table: Theme | Velocity bar | 30d Headlines | Supply Chain Leaders (chips) | Sample Headline
├── Pre-Explosion Candidates  
│   table: Ticker | Themes | Mkt Cap | Rev Growth | Institutional % | 1M Momentum | Score | Rationale
└── All Scored Candidates (top 20, same columns)
```

---

## Error Handling

- `_discover_themes()`: graceful degradation per theme; failed themes get `news_count=0`
- `_score_candidates()`: yfinance failures per ticker → zero values, flagged in `data_quality_note`
- `_generate_summary()`: LLM failure → fallback plain-text from top 5 theme names
- `_discover_supply_chains()`: LLM failure → hardcoded fallback supply chain map (7 themes covered)
- Entire `run()` never raises; always returns a partial AlphaReport
