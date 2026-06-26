# filings.py — Design Spec
Date: 2026-06-01  (rev 2)

## Purpose

Add `stock_agent/filings.py` to the daily pipeline. For each watchlist ticker it fetches
the latest SEC 10-Q / 10-K / 8-K, extracts structured financial metrics
(revenue, EPS, gross margin, operating margin, YoY growth, guidance), and stores them
in SQLite so the LLM analyzer has hard numbers as context alongside news signals.

---

## Integration point

`main.py` — between step 1 (event calendar) and step 2 (news fetch):

```
[1/5] Event calendar
[1.5] SEC filings  ← new
[2/5] Fetch news
…
```

`analyze()` in `analyzer.py` receives an additional `filing_metrics: dict[str, FilingMetrics]`
argument. Metrics are serialised into the batch-analysis prompt so the LLM can compare
news claims against hard reported numbers.

---

## Public API

```python
# filings.py
def fetch_filings(
    tickers: list[str],
    lookback_days: int = 90,
) -> dict[str, FilingMetrics]:
    """
    Main entry point. Returns ONE FilingMetrics per ticker.

    Merge strategy (per ticker):
      - Find latest 10-Q or 10-K (primary financial source).
      - Find latest 8-K with Item 2.02 (earnings release).
      - If 8-K is more recent than the 10-Q/10-K AND covers the same period:
          merge guidance fields from 8-K into the 10-Q/10-K metrics object.
      - If only an 8-K is found (no 10-Q/10-K within lookback):
          return the 8-K as the primary object (guidance + regex/LLM metrics only).
    """

def get_latest_metrics(ticker: str) -> Optional[FilingMetrics]:
    """
    Read the most recently stored FilingMetrics for a ticker from SQLite.
    Used by analyzer when it wants cached results without re-fetching.
    """
```

**One object per ticker.** 10-Q/10-K is the authoritative financial source; 8-K supplements
guidance. There is no `list[FilingMetrics]` return — revision filings (10-Q/A) overwrite the
base record via `accession_no`-keyed upsert (see SQLite schema).

---

## Data model (additions to `models.py`)

```python
@dataclass
class MetricValue:
    """A single extracted financial value with provenance."""
    raw_value: float
    raw_unit: str       # "USD", "USD/shares", "pure"
    normalized: float   # millions USD for money; as-is for per_share/ratio
    kind: str           # "money" | "per_share" | "ratio"
    source: str         # "xbrl" | "regex" | "llm"
    confidence: float   # 0.0–1.0
    ambiguous: bool = False


@dataclass
class FilingMetrics:
    ticker: str
    form_type: str      # "10-Q" | "10-K" | "8-K"  (primary form)
    period_end: str     # "2026-03-31"
    filed_date: str     # "2026-04-28"
    accession_no: str   # primary filing accession number

    revenue:          Optional[MetricValue]
    revenue_yoy:      Optional[float]       # fractional, e.g. 0.78 = +78%
    eps:              Optional[MetricValue]
    eps_yoy:          Optional[float]
    gross_margin:     Optional[float]       # None if revenues <= 0
    operating_margin: Optional[float]       # None if revenues <= 0

    guidance_revenue_low:  Optional[float]  # millions USD
    guidance_revenue_high: Optional[float]
    guidance_eps_low:      Optional[float]
    guidance_eps_high:     Optional[float]
    guidance_text:         str              # raw excerpt for LLM context

    extraction_method: str  # "xbrl" | "regex" | "llm" | "hybrid" | "xbrl_only"
    flags: list[str]        # ["yoy_spike", "eps_anomaly", "period_mismatch", …]
    extracted_at: str       # ISO timestamp
```

---

## Filing selection logic

### Step 1 — CIK resolution
Reuse `_get_cik(ticker)` from `event_calendar.py` (already module-level cached).

### Step 2 — Submissions API
`GET https://data.sec.gov/submissions/CIK{cik_padded}.json`

Walk `filings.recent` in reverse-chronological order. Collect:
- **Group A**: latest single filing of type `10-Q`, `10-Q/A`, `10-K`, `10-K/A`
  (10-Q/A and 10-K/A supersede the base; whichever is most recent wins)
- **Group B**: latest `8-K` or `8-K/A` whose `items` field contains `2.02`
- Stop scanning when `filingDate` is older than `lookback_days`

### Step 3 — Exhibit / document selection

#### 8-K: exhibit 99.1 (earnings press release)
Parse the filing index JSON at:
`https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=8-K&dateb=&owner=include&count=1&search_text=`

Prefer the structured index at:
`https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{accession}-index.json`

Walk `documents` array; select the entry whose `type` == `EX-99.1`. Fall back to any
document with `description` containing "press release" (case-insensitive).

#### 10-Q / 10-K: primary document
From the same index JSON, select the document marked `"sequence": "1"` or
`"type": "10-Q"` / `"type": "10-K"`. Do **not** use file size as a selection criterion
(avoids picking exhibit files or inline XBRL wrappers).

Fall back to the largest `.htm` file **only** if no sequence-1 document is found.

---

## Extraction pipeline

### Pass 1 — XBRL / companyfacts  (10-Q and 10-K only)

`GET https://data.sec.gov/api/xbrl/companyfacts/CIK{cik_padded}.json`
Fetched **once per ticker per run**, cached in a module-level dict.

8-K filings skip Pass 1 entirely. XBRL is referenced for 8-K only as an optional
sanity-check after Pass 2, never as the primary source.

#### Candidate tag chains (tried in order, first non-null match wins):

| Metric | Candidate GAAP tags |
|--------|-------------------|
| Revenue | `Revenues`, `SalesRevenueNet`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `RevenueFromContractWithCustomerIncludingAssessedTax`, `SalesRevenueGoodsNet` |
| EPS diluted | `EarningsPerShareDiluted`, `EarningsPerShareBasicAndDiluted` |
| Gross profit | `GrossProfit` |
| Operating income | `OperatingIncomeLoss`, `IncomeLossFromContinuingOperationsBeforeIncomeTaxes` |

#### Period / form matching — triple filter `(form, end_date, frame_length)`:
- **10-Q**: form=`10-Q`, `end` within ±7 days of `period_end`, frame length 91 ± 7 days
- **10-K**: form=`10-K`, `end` within ±7 days of `period_end`, frame length 365 ± 14 days

EPS appears as both instant and duration in XBRL; accept either if period matches.

#### YoY pairing:
Find the prior-year value from the same tag where:
- `end` is within ±10 days of `period_end − 365 days`
- Same form type and same frame length as the current period

#### Unit normalisation:

| raw_unit | kind | normalize to |
|----------|------|-------------|
| `USD` | money | ÷ 1,000,000 → millions |
| `USD/shares` | per_share | keep as-is |
| `pure` | ratio | keep as-is |
| `shares` | — | skip |

#### Margin computation:
```
gross_margin     = GrossProfit.normalized / Revenues.normalized
operating_margin = OperatingIncomeLoss.normalized / Revenues.normalized
```
If `Revenues.normalized <= 0`: set both margins to `None`, add flag `"negative_revenue"`,
set `revenue.confidence = 0.3`.

#### XBRL confidence levels:
- `1.0` — primary tag, period matched within ±3 days, unit known
- `0.7` — fallback tag used, or period off by 4–7 days
- `0.4` — period off by 8–14 days (still stored, flagged)

---

### Pass 2 — Regex / table parser

Runs on the downloaded exhibit text (HTML stripped to plain text, whitespace collapsed).
Runs for **all form types** (primary source for 8-K; cross-check for 10-Q/10-K).

#### Revenue patterns:
```
\$\s*([\d,]+(?:\.\d+)?)\s*(billion|million|B|M)\b
revenue[^\n]{0,60}([\d,]+(?:\.\d+)?)\s*(billion|million)
```
Collect all candidate matches. If candidates diverge by >20%: `ambiguous=True`,
field left unset, LLM fallback triggered for this field.

#### EPS patterns:
```
(?:diluted\s+)?(?:eps|earnings per (?:diluted\s+)?share)[^\n]{0,40}\$?\s*([\d.]+)
```

#### Guidance patterns:
```
(?:expect|guide|outlook|forecast)[^\n]{0,120}
\$\s*([\d.]+)\s*(?:to|-)\s*\$?\s*([\d.]+)\s*(billion|million)
```
Capture surrounding sentence (max 300 chars) as `guidance_text`.

#### Regex confidence:
- `0.9` — label + value on the same line, single unambiguous match
- `0.6` — value matched but label is ambiguous or multiple candidates exist

---

### Pass 3 — Haiku fallback

**Triggered when any of these conditions hold:**
1. `revenue` or `eps` is still `None` after passes 1 & 2
2. `guidance_text` is empty and form is `8-K`
3. Any field has `ambiguous=True`
4. XBRL and regex values for the same field diverge by >15%

**Input:** exhibit plain text, truncated to 4,000 tokens.

**Prompt:** asks for strict JSON matching only the fields that need filling.
Temperature 0, max_tokens 400.

**Confidence:** `0.75` for all LLM-sourced values.

---

## Validation layer (before storing)

| Check | Action |
|-------|--------|
| `period_end` ≠ filing's `reportDate` | flag `"period_mismatch"`, lower all confidences by 0.2 |
| `abs(revenue_yoy) > 3.0` (>300% swing) | flag `"yoy_spike"`, keep value |
| `abs(eps.normalized) > 100` | flag `"eps_anomaly"`, keep value |
| XBRL vs regex diverge >15% on same field | flag `"xbrl_regex_diverge"`, trigger LLM fallback |
| `Revenues.normalized <= 0` | flag `"negative_revenue"`, set margins to `None` |

---

## SQLite schema

Tables created in **`filings.py`'s own `_init_db()`** (not in DeltaTracker).

```sql
CREATE TABLE IF NOT EXISTS filing_metrics (
    ticker            TEXT NOT NULL,
    form_type         TEXT NOT NULL,
    period_end        TEXT NOT NULL,
    filed_date        TEXT,
    accession_no      TEXT NOT NULL,    -- includes /A suffix variants

    revenue_norm      REAL,
    revenue_raw       REAL,
    revenue_unit      TEXT,
    revenue_source    TEXT,
    revenue_conf      REAL,
    revenue_yoy       REAL,

    eps_norm          REAL,
    eps_raw           REAL,
    eps_unit          TEXT,
    eps_source        TEXT,
    eps_conf          REAL,
    eps_yoy           REAL,

    gross_margin      REAL,
    operating_margin  REAL,

    guidance_rev_low  REAL,
    guidance_rev_high REAL,
    guidance_eps_low  REAL,
    guidance_eps_high REAL,
    guidance_text     TEXT,

    extraction_method TEXT,
    flags             TEXT,             -- JSON array string
    extracted_at      TEXT,

    PRIMARY KEY (ticker, period_end, accession_no)  -- accession_no differentiates /A revisions
);

CREATE TABLE IF NOT EXISTS filing_log (
    ticker       TEXT,
    accession_no TEXT,
    form_type    TEXT,
    filed_date   TEXT,
    status       TEXT,    -- "ok" | "partial" | "failed"
    detail       TEXT,
    logged_at    TEXT
);
```

`INSERT OR REPLACE` is used on upsert so a 10-Q/A supersedes its parent 10-Q
(different `accession_no`, same `period_end`) without collision.
`get_latest_metrics` queries `ORDER BY filed_date DESC LIMIT 1` to always surface
the most recent revision.

---

## Error handling

- Any per-ticker failure is caught, logged to `filing_log`, pipeline continues
- HTTP timeouts: 15s for submissions/companyfacts, 20s for exhibit download
- SEC rate limit: 10 req/s ceiling; `time.sleep(0.12)` between per-ticker HTTP calls
- Exhibit download failure: attempt XBRL-only pass, set `extraction_method = "xbrl_only"`
- companyfacts fetch failure: skip Pass 1, proceed with regex/LLM only

---

## Scope — explicitly out

- No raw filing text stored
- No PDF parsing (EDGAR always provides HTM)
- No multi-quarter trend table (latest period only)
- No automatic WATCHLIST update
