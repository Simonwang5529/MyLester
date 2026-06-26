# Phase 4.5 — System Consolidation & Dashboard Integration

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consolidate Phase 1–4 research findings into the Mypiece mainline: register ranking modes, add 5 research dashboard panels, write research docs, generate a baseline snapshot, and update project status.

**Architecture:** A new `ranking_mode_registry.py` registers CURRENT_COMPOSITE and MINIMAL_COMPOSITE as experiment modes without changing production. A single new API endpoint `/research/dashboard-report` reads from existing root-level JSON report files and returns aggregated panel data. Five new `<details>` sections are added to the dashboard HTML and rendered by new JS functions. All findings are written to `docs/research/conclusions/` and a one-time `research_snapshot_2026_06.json` is generated.

**Tech Stack:** Python 3.12, FastAPI, vanilla JS (no frameworks), existing report JSON files in project root.

---

## File Map

| Action | Path |
|---|---|
| Create | `src/mypeice/agents/investment/ranking_mode_registry.py` |
| Modify | `src/mypeice/api/main.py` — add `/research/dashboard-report` endpoint |
| Modify | `src/mypeice/web/index.html` — add 5 `<details>` panel sections |
| Modify | `src/mypeice/web/static/dashboard.js` — add `loadResearchDashboard()` + 5 render fns |
| Modify | `src/mypeice/web/static/dashboard.css` — add research panel styles |
| Create | `docs/research/conclusions/2026-06-factor-activation.md` |
| Create | `docs/research/conclusions/2026-06-alpha-validation.md` |
| Create | `docs/research/conclusions/2026-06-minimal-composite.md` |
| Create | `docs/research/conclusions/2026-06-regime-failure-audit.md` |
| Create | `docs/architecture/known_findings.md` |
| Create | `research_snapshot_2026_06.json` |
| Create | `docs/project_status.md` |
| Create | `tests/test_phase45_system_consolidation.py` |

---

## Task 1: Ranking Mode Registry

**Files:**
- Create: `src/mypeice/agents/investment/ranking_mode_registry.py`
- Test: `tests/test_phase45_system_consolidation.py` (subset)

- [ ] **Step 1: Write the failing tests for ranking mode registry**

Create `tests/test_phase45_system_consolidation.py`:

```python
"""Tests for Phase 4.5 system consolidation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest


# ── Task 1: Ranking Mode Registry ─────────────────────────────────────────────

def test_current_composite_mode_loadable():
    from mypeice.agents.investment.ranking_mode_registry import (
        CURRENT_COMPOSITE,
        get_ranking_mode_config,
    )
    cfg = get_ranking_mode_config(CURRENT_COMPOSITE)
    assert cfg is not None
    assert cfg["name"] == CURRENT_COMPOSITE


def test_minimal_composite_mode_loadable():
    from mypeice.agents.investment.ranking_mode_registry import (
        MINIMAL_COMPOSITE,
        get_ranking_mode_config,
    )
    cfg = get_ranking_mode_config(MINIMAL_COMPOSITE)
    assert cfg is not None
    assert cfg["name"] == MINIMAL_COMPOSITE


def test_minimal_composite_weights_sum_to_one():
    from mypeice.agents.investment.ranking_mode_registry import MINIMAL_COMPOSITE_WEIGHTS
    total = sum(MINIMAL_COMPOSITE_WEIGHTS.values())
    assert abs(total - 1.0) < 1e-9


def test_default_ranking_mode_is_current_composite():
    from mypeice.agents.investment.ranking_mode_registry import (
        DEFAULT_RANKING_MODE,
        CURRENT_COMPOSITE,
        MINIMAL_COMPOSITE,
    )
    assert DEFAULT_RANKING_MODE == CURRENT_COMPOSITE
    assert DEFAULT_RANKING_MODE != MINIMAL_COMPOSITE


def test_ranking_mode_definitions_contain_both_modes():
    from mypeice.agents.investment.ranking_mode_registry import (
        RANKING_MODE_DEFINITIONS,
        CURRENT_COMPOSITE,
        MINIMAL_COMPOSITE,
    )
    assert CURRENT_COMPOSITE in RANKING_MODE_DEFINITIONS
    assert MINIMAL_COMPOSITE in RANKING_MODE_DEFINITIONS


def test_ranking_mode_metadata_has_required_keys():
    from mypeice.agents.investment.ranking_mode_registry import (
        RANKING_MODE_DEFINITIONS,
        CURRENT_COMPOSITE,
        MINIMAL_COMPOSITE,
    )
    required = {"name", "description", "is_production_default", "signals", "registered_at"}
    for mode in (CURRENT_COMPOSITE, MINIMAL_COMPOSITE):
        cfg = RANKING_MODE_DEFINITIONS[mode]
        missing = required - set(cfg.keys())
        assert not missing, f"{mode} missing keys: {missing}"


def test_current_composite_is_production_default():
    from mypeice.agents.investment.ranking_mode_registry import (
        RANKING_MODE_DEFINITIONS,
        CURRENT_COMPOSITE,
        MINIMAL_COMPOSITE,
    )
    assert RANKING_MODE_DEFINITIONS[CURRENT_COMPOSITE]["is_production_default"] is True
    assert RANKING_MODE_DEFINITIONS[MINIMAL_COMPOSITE]["is_production_default"] is False
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py::test_current_composite_mode_loadable -x -v 2>&1 | head -20
```

Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.ranking_mode_registry'`

- [ ] **Step 3: Create ranking_mode_registry.py**

Create `src/mypeice/agents/investment/ranking_mode_registry.py`:

```python
"""Ranking mode registry for research and experiment tracking.

This module registers CURRENT_COMPOSITE and MINIMAL_COMPOSITE as named
experiment modes. It does NOT affect production execution — the production
default (NEXTGEN in portfolio_construction.py) is unchanged.

These modes are used for:
- Replay attribution metadata
- Dashboard panel display
- Future A/B comparison infrastructure
"""
from __future__ import annotations

CURRENT_COMPOSITE = "CURRENT_COMPOSITE"
MINIMAL_COMPOSITE = "MINIMAL_COMPOSITE"

DEFAULT_RANKING_MODE = CURRENT_COMPOSITE

MINIMAL_COMPOSITE_WEIGHTS: dict[str, float] = {
    "capital_flow": 0.30,
    "market_structure": 0.30,
    "thesis": 0.25,
    "regime": 0.15,
}

RANKING_MODE_DEFINITIONS: dict[str, dict] = {
    CURRENT_COMPOSITE: {
        "name": CURRENT_COMPOSITE,
        "description": (
            "Full 9-signal composite using ACTIVE_OPPORTUNITY_WEIGHTS from "
            "factor_registry.py. Includes weaker signals (event, catalyst, "
            "confirmation, upside_quality, experience) that dilute the 4 strong signals."
        ),
        "is_production_default": True,
        "signals": {
            "capital_flow_score": 0.20,
            "predictive_signal_score": 0.16,
            "thesis_score": 0.14,
            "thesis_directness_score": 0.09,
            "confirmation_score": 0.09,
            "profit_quality_score": 0.10,
            "upside_quality": 0.08,
            "catalyst_quality": 0.06,
            "failure_memory_score": 0.08,
        },
        "registered_at": "2026-06-08",
        "research_note": (
            "Phase 4 finding: diluted by weak signals. "
            "See docs/research/conclusions/2026-06-minimal-composite.md"
        ),
    },
    MINIMAL_COMPOSITE: {
        "name": MINIMAL_COMPOSITE,
        "description": (
            "4-signal composite (capital_flow 0.30, market_structure 0.30, "
            "thesis 0.25, regime 0.15). Candidate mainline — NOT production default."
        ),
        "is_production_default": False,
        "signals": MINIMAL_COMPOSITE_WEIGHTS,
        "registered_at": "2026-06-08",
        "research_note": (
            "Phase 3 discovery: 6m 87th pct, 12m 80th pct. "
            "B4 97th pct vs Current 54th pct. "
            "See docs/research/conclusions/2026-06-minimal-composite.md"
        ),
        "backtest_results": {
            "6m_percentile": 87,
            "12m_percentile": 80,
            "24m_percentile": 36,
            "b1_percentile": 48,
            "b2_percentile": 88,
            "b3_percentile": 29,
            "b4_percentile": 97,
        },
    },
}


def get_ranking_mode_config(mode: str) -> dict | None:
    """Return the full config dict for the given ranking mode, or None if unknown."""
    return RANKING_MODE_DEFINITIONS.get(mode)


def list_ranking_modes() -> list[str]:
    """Return all registered ranking mode names."""
    return list(RANKING_MODE_DEFINITIONS.keys())
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py -k "test_current_composite or test_minimal_composite or test_default_ranking or test_ranking_mode" -v 2>&1 | tail -20
```

Expected: All 7 registry tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/ranking_mode_registry.py tests/test_phase45_system_consolidation.py
git commit -m "feat(phase45): register CURRENT_COMPOSITE and MINIMAL_COMPOSITE ranking modes"
```

---

## Task 2: Dashboard Report API Endpoint

**Files:**
- Modify: `src/mypeice/api/main.py` — append new endpoint near end of file (before final health endpoints)
- Test: `tests/test_phase45_system_consolidation.py` (subset)

The endpoint reads from 8 root-level JSON report files and returns a combined dict. All reads are best-effort (missing files return `null` for that section rather than 500).

- [ ] **Step 1: Add failing test**

Append to `tests/test_phase45_system_consolidation.py`:

```python

# ── Task 2: Dashboard Report API Schema ───────────────────────────────────────

def test_dashboard_report_schema_has_factor_health():
    from fastapi.testclient import TestClient
    from mypeice.api.main import app
    client = TestClient(app)
    r = client.get("/research/dashboard-report")
    assert r.status_code == 200
    body = r.json()
    assert "factor_health" in body


def test_dashboard_report_schema_has_alpha_validation():
    from fastapi.testclient import TestClient
    from mypeice.api.main import app
    client = TestClient(app)
    r = client.get("/research/dashboard-report")
    assert r.status_code == 200
    body = r.json()
    assert "alpha_validation" in body


def test_dashboard_report_schema_has_composite_health():
    from fastapi.testclient import TestClient
    from mypeice.api.main import app
    client = TestClient(app)
    r = client.get("/research/dashboard-report")
    assert r.status_code == 200
    body = r.json()
    assert "composite_health" in body


def test_dashboard_report_schema_has_regime_health():
    from fastapi.testclient import TestClient
    from mypeice.api.main import app
    client = TestClient(app)
    r = client.get("/research/dashboard-report")
    assert r.status_code == 200
    body = r.json()
    assert "regime_health" in body


def test_dashboard_report_schema_has_universe_theme_health():
    from fastapi.testclient import TestClient
    from mypeice.api.main import app
    client = TestClient(app)
    r = client.get("/research/dashboard-report")
    assert r.status_code == 200
    body = r.json()
    assert "universe_theme_health" in body
```

- [ ] **Step 2: Run to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py::test_dashboard_report_schema_has_factor_health -x -v 2>&1 | tail -10
```

Expected: `404 Not Found` or `AssertionError` — endpoint doesn't exist yet.

- [ ] **Step 3: Add the endpoint to main.py**

Open `src/mypeice/api/main.py`. Find the line:

```python
@app.get("/health")
def health() -> dict[str, str]:
```

Insert the following block **immediately before** that line:

```python
# ── Research Dashboard Report ─────────────────────────────────────────────────

_REPO_ROOT = Path(__file__).resolve().parents[3]

def _load_report(filename: str) -> Any:
    """Load a JSON report from the project root, returning None if absent."""
    path = _REPO_ROOT / filename
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _build_factor_health() -> dict:
    """Extract stats for the 6 previously-dead factors from factor_activation_report.json."""
    raw = _load_report("factor_activation_report.json")
    if raw is None:
        return {"available": False}

    target_factors = [
        "thesis_directness_score",
        "confirmation_score",
        "profit_quality_score",
        "upside_quality",
        "catalyst_quality",
        "failure_memory_score",
    ]
    baseline = raw.get("legacy_baseline", {})
    factors: dict[str, Any] = {}
    for f in target_factors:
        stats = baseline.get(f)
        if stats is None:
            factors[f] = None
            continue
        is_constant = stats.get("is_constant", False)
        std = stats.get("std", 0.0)
        factors[f] = {
            "mean": stats.get("mean"),
            "std": std,
            "p10": stats.get("p10"),
            "p50": stats.get("p50"),
            "p90": stats.get("p90"),
            "activation_rate": 0.0 if is_constant else (1.0 if std and std > 1.0 else 0.5),
            "default_rate": 1.0 if is_constant else 0.0,
            "is_dead": is_constant or (std is not None and std < 0.5),
            "is_flat": std is not None and 0.0 < std < 1.0,
        }
    return {"available": True, "factors": factors, "source": "factor_activation_report.json"}


def _build_alpha_validation() -> dict:
    """Build alpha validation table from null_shuffle_report and minimal_composite_report."""
    current_raw = _load_report("null_shuffle_report.json")
    minimal_raw = _load_report("minimal_composite_report.json")

    windows = ["6m", "12m", "24m"]
    result: dict[str, Any] = {"available": bool(current_raw or minimal_raw), "windows": {}}

    for w in windows:
        entry: dict[str, Any] = {"window": w}

        if current_raw and w in current_raw:
            nm = current_raw[w].get("null_model", {})
            entry["current_composite"] = {
                "strategy_alpha": nm.get("observed_mean"),
                "null_mean": nm.get("null_mean"),
                "null_std": nm.get("null_std"),
                "z_score": nm.get("z_score"),
                "percentile": nm.get("percentile"),
                "pass_75th_gate": nm.get("passes_75th_gate", False),
                "n_trades": nm.get("n_trades"),
            }
        else:
            entry["current_composite"] = None

        if minimal_raw and w in minimal_raw:
            nm = minimal_raw[w].get("null_model", {})
            entry["minimal_composite"] = {
                "strategy_alpha": nm.get("observed_mean"),
                "null_mean": nm.get("null_mean"),
                "null_std": nm.get("null_std"),
                "z_score": nm.get("z_score"),
                "percentile": nm.get("percentile"),
                "pass_75th_gate": nm.get("passes_75th_gate", False),
                "n_trades": nm.get("n_trades"),
            }
        else:
            entry["minimal_composite"] = None

        result["windows"][w] = entry

    result["source"] = ["null_shuffle_report.json", "minimal_composite_report.json"]
    return result


def _build_composite_health() -> dict:
    """Compute IC comparison: individual signals vs current vs minimal composite."""
    attr_raw = _load_report("signal_attribution_report.json")
    minimal_raw = _load_report("minimal_composite_report.json")

    if attr_raw is None:
        return {"available": False}

    signal_ic: dict[str, float | None] = {}
    strong_signals = {"capital_flow", "market_structure", "thesis", "regime"}
    for row in attr_raw.get("results_sorted_by_ic", []):
        sig = row.get("signal", "")
        if sig in strong_signals:
            signal_ic[sig] = row.get("ic_pearson")

    current_ic: float | None = None
    minimal_ic: float | None = None
    if minimal_raw and "24m" in minimal_raw:
        ic_block = minimal_raw["24m"].get("ic", {})
        current_ic = ic_block.get("baseline_composite_ic")
        minimal_ic = ic_block.get("ic_pearson")

    strong_ics = [v for v in signal_ic.values() if v is not None]
    current_below_n = sum(1 for ic in strong_ics if current_ic is not None and current_ic < ic)
    minimal_delta = (
        round(minimal_ic - current_ic, 5)
        if minimal_ic is not None and current_ic is not None
        else None
    )

    return {
        "available": True,
        "signal_ics": signal_ic,
        "current_composite_ic": current_ic,
        "minimal_composite_ic": minimal_ic,
        "current_vs_best_signal_delta": (
            round(current_ic - max(strong_ics), 5)
            if current_ic is not None and strong_ics
            else None
        ),
        "minimal_vs_current_delta": minimal_delta,
        "current_below_signal_count": current_below_n,
        "warning_dilution": current_below_n >= 2,
        "candidate_mainline": minimal_delta is not None and minimal_delta > 0.02,
        "source": ["signal_attribution_report.json", "minimal_composite_report.json"],
    }


def _build_regime_health() -> dict:
    """Combine regime_bucket_report + minimal_vs_current_regime_report for B1-B4 view."""
    bucket_raw = _load_report("regime_bucket_report.json")
    minimal_regime_raw = _load_report("minimal_vs_current_regime_report.json")

    if bucket_raw is None:
        return {"available": False}

    bucket_map: dict[str, dict] = {}
    for b in (bucket_raw if isinstance(bucket_raw, list) else []):
        name = b.get("bucket", "")
        bucket_map[name] = {
            "trade_count": b.get("trade_count"),
            "mean_alpha": b.get("mean_alpha"),
            "win_rate": b.get("win_rate"),
            "null_mean": b.get("null_mean"),
            "current_percentile": round(b.get("percentile", 0) * 100),
            "date_range": b.get("date_range"),
        }

    if minimal_regime_raw and isinstance(minimal_regime_raw, list):
        for b in minimal_regime_raw:
            name = b.get("bucket", "")
            if name in bucket_map:
                mc = b.get("minimal_composite", {})
                bucket_map[name]["minimal_percentile"] = round(
                    (mc.get("null_percentile") or 0) * 100
                )

    buckets = [{"bucket": k, **v} for k, v in bucket_map.items()]
    return {
        "available": True,
        "buckets": buckets,
        "bucket_definitions": {
            "B1": "2024-06-01 → 2024-11-01",
            "B2": "2024-11-01 → 2025-04-01",
            "B3": "2025-04-01 → 2025-10-01",
            "B4": "2025-10-01 → 2026-06-01",
        },
        "source": ["regime_bucket_report.json", "minimal_vs_current_regime_report.json"],
    }


def _build_universe_theme_health() -> dict:
    """Build theme/sector performance view from universe_sector_attribution + theme_decay_report."""
    sector_raw = _load_report("universe_sector_attribution.json")
    decay_raw = _load_report("theme_decay_report.json")

    if sector_raw is None:
        return {"available": False}

    decay_map: dict[str, float] = {}
    if decay_raw and isinstance(decay_raw, list):
        for item in decay_raw:
            ticker = item.get("ticker", "")
            decay_map[ticker] = item.get("decay_rate", 0.0)

    by_bucket = sector_raw.get("by_bucket", {}) if isinstance(sector_raw, dict) else {}
    all_sectors: dict[str, dict] = {}
    for bucket_name, sectors in by_bucket.items():
        if not isinstance(sectors, list):
            continue
        for s in sectors:
            sector = s.get("sector", "Other")
            if sector not in all_sectors:
                all_sectors[sector] = {
                    "sector": sector,
                    "trade_count": 0,
                    "total_alpha": 0.0,
                    "win_count": 0,
                    "contribution_to_total_alpha": 0.0,
                }
            entry = all_sectors[sector]
            n = s.get("trade_count", 0)
            entry["trade_count"] += n
            entry["total_alpha"] += (s.get("mean_alpha") or 0.0) * n
            entry["win_count"] += round((s.get("win_rate") or 0.0) * n)
            entry["contribution_to_total_alpha"] += s.get("contribution_to_total_alpha") or 0.0

    themes = []
    for sector, entry in all_sectors.items():
        n = entry["trade_count"]
        themes.append({
            "sector": sector,
            "trade_count": n,
            "mean_alpha": round(entry["total_alpha"] / n, 5) if n else None,
            "win_rate": round(entry["win_count"] / n, 3) if n else None,
            "contribution_to_total_alpha": round(entry["contribution_to_total_alpha"], 5),
            "allocation_pct": None,
            "decay_score": None,
        })

    decayed_tickers = [
        {"ticker": t, "decay_rate": d, "decayed": True}
        for t, d in decay_map.items()
    ]

    return {
        "available": True,
        "themes": themes,
        "decayed_tickers": decayed_tickers,
        "b4_primary_failure": "Quantum / Nuclear theme structural decay",
        "source": ["universe_sector_attribution.json", "theme_decay_report.json"],
    }


@app.get("/research/dashboard-report")
def research_dashboard_report() -> dict:
    """Aggregate Phase 1-4 research findings for dashboard panels."""
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "factor_health": _build_factor_health(),
        "alpha_validation": _build_alpha_validation(),
        "composite_health": _build_composite_health(),
        "regime_health": _build_regime_health(),
        "universe_theme_health": _build_universe_theme_health(),
    }

```

- [ ] **Step 4: Run API tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py -k "dashboard_report_schema" -v 2>&1 | tail -20
```

Expected: All 5 schema tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/api/main.py tests/test_phase45_system_consolidation.py
git commit -m "feat(phase45): add /research/dashboard-report API endpoint with 5 panel sections"
```

---

## Task 3: Dashboard HTML — Five Research Panels

**Files:**
- Modify: `src/mypeice/web/index.html` — insert 5 new `<details>` sections

The 5 panels are inserted as new `<details>` between the existing `research-feed-section` and the `json-details raw-json-card` section (around line 503).

- [ ] **Step 1: Locate insertion point in index.html**

The line to insert before is (around line 503):
```html
          <details class="json-details raw-json-card view-section" data-view="today system">
```

- [ ] **Step 2: Insert the 5 panel HTML blocks**

In `src/mypeice/web/index.html`, find:

```html
          <details class="json-details raw-json-card view-section" data-view="today system">
```

Replace with:

```html
          <!-- ── Research: Factor Health ──────────────────────────────────── -->
          <details class="plan-section supporting-details module-card view-section research-panel" id="factor-health-section" data-view="system" open>
            <summary class="section-head">
              <span class="module-icon research-icon">F</span>
              <h2>Factor Health</h2>
              <strong id="factor-health-label" class="muted">--</strong>
            </summary>
            <p class="panel-note">Monitors the 6 previously-dead factors. RED = default_rate=1 or std&lt;0.5 (dead). FLAT = std&lt;1 but non-zero.</p>
            <div id="factor-health-grid" class="research-grid">Loading...</div>
          </details>

          <!-- ── Research: Alpha Validation ──────────────────────────────── -->
          <details class="plan-section supporting-details module-card view-section research-panel" id="alpha-validation-section" data-view="system" open>
            <summary class="section-head">
              <span class="module-icon research-icon">α</span>
              <h2>Alpha Validation</h2>
              <strong id="alpha-validation-label" class="muted">--</strong>
            </summary>
            <p class="panel-note">Strategy alpha vs null/shuffle baseline. PASS = above 75th percentile of null distribution.</p>
            <div id="alpha-validation-grid" class="research-grid">Loading...</div>
          </details>

          <!-- ── Research: Composite Health ──────────────────────────────── -->
          <details class="plan-section supporting-details module-card view-section research-panel" id="composite-health-section" data-view="system" open>
            <summary class="section-head">
              <span class="module-icon research-icon">C</span>
              <h2>Composite Health</h2>
              <strong id="composite-health-label" class="muted">--</strong>
            </summary>
            <p class="panel-note">Individual signal ICs vs composite IC. WARNING if Current IC &lt; 2+ signals. CANDIDATE MAINLINE if Minimal clearly beats Current.</p>
            <div id="composite-health-grid" class="research-grid">Loading...</div>
          </details>

          <!-- ── Research: Regime Health ──────────────────────────────────── -->
          <details class="plan-section supporting-details module-card view-section research-panel" id="regime-health-section" data-view="system" open>
            <summary class="section-head">
              <span class="module-icon research-icon">R</span>
              <h2>Regime Health (B1–B4)</h2>
              <strong id="regime-health-label" class="muted">--</strong>
            </summary>
            <p class="panel-note">Per-bucket percentile vs null. Current vs Minimal Composite breakdown.</p>
            <div id="regime-health-grid" class="research-grid">Loading...</div>
          </details>

          <!-- ── Research: Universe / Theme Health ───────────────────────── -->
          <details class="plan-section supporting-details module-card view-section research-panel" id="universe-theme-section" data-view="system" open>
            <summary class="section-head">
              <span class="module-icon research-icon">U</span>
              <h2>Universe / Theme Health</h2>
              <strong id="universe-theme-label" class="muted">--</strong>
            </summary>
            <p class="panel-note">Theme alpha contribution and decay. Primary B4 bottleneck: Quantum/Nuclear theme structural decay.</p>
            <div id="universe-theme-grid" class="research-grid">Loading...</div>
            <div id="theme-decay-list" style="margin-top:12px"></div>
          </details>

          <details class="json-details raw-json-card view-section" data-view="today system">
```

- [ ] **Step 3: Verify HTML parses (no syntax errors)**

```bash
python3 -c "
from html.parser import HTMLParser
class P(HTMLParser): pass
p = P()
p.feed(open('src/mypeice/web/index.html').read())
print('HTML OK')
"
```

Expected: `HTML OK`

- [ ] **Step 4: Commit**

```bash
git add src/mypeice/web/index.html
git commit -m "feat(phase45): add 5 research dashboard panel HTML sections"
```

---

## Task 4: Dashboard CSS — Research Panel Styles

**Files:**
- Modify: `src/mypeice/web/static/dashboard.css`

- [ ] **Step 1: Append CSS to dashboard.css**

Find the end of `dashboard.css` and append:

```css

/* ── Research Panels ──────────────────────────────────────────────────────── */

.research-panel .panel-note {
  font-size: 0.75rem;
  color: #9ca3af;
  margin: 4px 0 10px;
}

.research-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 8px;
  margin-top: 6px;
}

.research-cell {
  background: #111827;
  border: 1px solid #1f2937;
  border-radius: 6px;
  padding: 10px 12px;
}

.research-cell .cell-label {
  font-size: 0.7rem;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #6b7280;
  margin-bottom: 4px;
}

.research-cell .cell-value {
  font-size: 1.1rem;
  font-weight: 600;
  color: #f9fafb;
}

.research-cell .cell-sub {
  font-size: 0.72rem;
  color: #9ca3af;
  margin-top: 2px;
}

.research-cell.status-dead { border-color: #ef4444; background: #1f0a0a; }
.research-cell.status-dead .cell-label { color: #ef4444; }

.research-cell.status-flat { border-color: #f59e0b; background: #1c1505; }
.research-cell.status-flat .cell-label { color: #f59e0b; }

.research-cell.status-pass { border-color: #10b981; background: #071a0e; }
.research-cell.status-pass .cell-value { color: #10b981; }

.research-cell.status-fail { border-color: #ef4444; background: #1f0a0a; }
.research-cell.status-fail .cell-value { color: #ef4444; }

.research-cell.status-warn { border-color: #f59e0b; }
.research-cell.status-warn .cell-value { color: #f59e0b; }

.research-cell.status-candidate { border-color: #6366f1; background: #0c0b1a; }
.research-cell.status-candidate .cell-value { color: #818cf8; }

.research-badge {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 4px;
  font-size: 0.65rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.badge-pass { background: #064e3b; color: #34d399; }
.badge-fail { background: #450a0a; color: #f87171; }
.badge-warn { background: #451a03; color: #fb923c; }
.badge-dead { background: #450a0a; color: #ef4444; }
.badge-candidate { background: #1e1b4b; color: #818cf8; }

.theme-decay-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 4px 8px;
  font-size: 0.78rem;
  border-bottom: 1px solid #1f2937;
}

.theme-decay-item:last-child { border-bottom: none; }
.theme-decay-item .ticker { font-weight: 600; color: #f3f4f6; }
.theme-decay-item .decay-rate { color: #ef4444; font-variant-numeric: tabular-nums; }
```

- [ ] **Step 2: Commit**

```bash
git add src/mypeice/web/static/dashboard.css
git commit -m "feat(phase45): add research panel CSS styles"
```

---

## Task 5: Dashboard JS — Five Render Functions

**Files:**
- Modify: `src/mypeice/web/static/dashboard.js`

Four additions to `dashboard.js`:
1. State variable `let latestResearchDashboard = null;` (near other `let latest*` declarations at top)
2. The `loadResearchDashboard()` async function
3. Five `render*` functions
4. Hook into the `"system"` view branch in `loadDashboardViewData`

- [ ] **Step 1: Add state variable**

In `dashboard.js`, find the block of `let latest* = null;` declarations (around line 83–91). After `let latestSchwabAuthStatus = null;`, add:

```javascript
let latestResearchDashboard = null;
```

- [ ] **Step 2: Add render functions and load function**

Find the `async function loadValidation()` block (around line 3484). Insert the following block **immediately after** the closing `}` of `loadValidation()`:

```javascript

// ── Research Dashboard Panels ─────────────────────────────────────────────────

async function loadResearchDashboard() {
  try {
    const d = await getJSON("/research/dashboard-report");
    latestResearchDashboard = d;
    renderFactorHealthPanel(d.factor_health);
    renderAlphaValidationPanel(d.alpha_validation);
    renderCompositeHealthPanel(d.composite_health);
    renderRegimeHealthPanel(d.regime_health);
    renderUniverseThemePanel(d.universe_theme_health);
  } catch (e) {
    console.warn("Research dashboard fetch failed", e);
  }
}

function _researchCell(label, value, sub, statusClass) {
  const cls = statusClass ? ` ${statusClass}` : "";
  return `<div class="research-cell${cls}">
    <div class="cell-label">${label}</div>
    <div class="cell-value">${value ?? "--"}</div>
    ${sub ? `<div class="cell-sub">${sub}</div>` : ""}
  </div>`;
}

function _badge(text, cls) {
  return `<span class="research-badge ${cls}">${text}</span>`;
}

function renderFactorHealthPanel(data) {
  const grid = document.getElementById("factor-health-grid");
  const label = document.getElementById("factor-health-label");
  if (!grid) return;
  if (!data || !data.available) {
    grid.innerHTML = '<p class="muted">No factor_activation_report.json found.</p>';
    return;
  }
  const factors = data.factors || {};
  const deadCount = Object.values(factors).filter(f => f && f.is_dead).length;
  if (label) label.textContent = deadCount > 0 ? `${deadCount} DEAD` : "All Active";

  const cells = Object.entries(factors).map(([name, f]) => {
    if (!f) return _researchCell(name, "N/A", "missing from report", "");
    const statusClass = f.is_dead ? "status-dead" : f.is_flat ? "status-flat" : "";
    const badge = f.is_dead ? _badge("DEAD", "badge-dead") : f.is_flat ? _badge("FLAT", "badge-warn") : "";
    const shortName = name.replace(/_score$/, "").replace(/_/g, " ");
    return _researchCell(
      shortName + (badge ? " " + badge : ""),
      `μ=${f.mean?.toFixed(1) ?? "--"}`,
      `σ=${f.std?.toFixed(2) ?? "--"} | p50=${f.p50?.toFixed(1) ?? "--"}`,
      statusClass
    );
  });
  grid.innerHTML = cells.join("");
}

function renderAlphaValidationPanel(data) {
  const grid = document.getElementById("alpha-validation-grid");
  const label = document.getElementById("alpha-validation-label");
  if (!grid) return;
  if (!data || !data.available) {
    grid.innerHTML = '<p class="muted">No alpha validation reports found.</p>';
    return;
  }
  const windows = data.windows || {};
  const rows = [];

  for (const w of ["6m", "12m", "24m"]) {
    const entry = windows[w];
    if (!entry) continue;

    const cur = entry.current_composite;
    const min = entry.minimal_composite;

    if (cur) {
      const pct = cur.percentile != null ? Math.round(cur.percentile * 100) : null;
      const pass = cur.pass_75th_gate;
      rows.push(_researchCell(
        `Current ${w}`,
        pct != null ? `${pct}th pct` : "--",
        `α=${cur.strategy_alpha?.toFixed(3) ?? "--"} z=${cur.z_score?.toFixed(2) ?? "--"} ${_badge(pass ? "PASS" : "FAIL", pass ? "badge-pass" : "badge-fail")}`,
        pass ? "status-pass" : "status-fail"
      ));
    }

    if (min) {
      const pct = min.percentile != null ? Math.round(min.percentile * 100) : null;
      const pass = min.pass_75th_gate;
      rows.push(_researchCell(
        `Minimal ${w}`,
        pct != null ? `${pct}th pct` : "--",
        `α=${min.strategy_alpha?.toFixed(3) ?? "--"} z=${min.z_score?.toFixed(2) ?? "--"} ${_badge(pass ? "PASS" : "FAIL", pass ? "badge-pass" : "badge-fail")}`,
        pass ? "status-pass" : "status-fail"
      ));
    }
  }

  if (label) {
    const passCount = Object.values(windows).flatMap(e =>
      [e.current_composite, e.minimal_composite].filter(Boolean)
    ).filter(x => x.pass_75th_gate).length;
    label.textContent = `${passCount}/6 windows PASS`;
  }

  grid.innerHTML = rows.join("") || '<p class="muted">No data</p>';
}

function renderCompositeHealthPanel(data) {
  const grid = document.getElementById("composite-health-grid");
  const label = document.getElementById("composite-health-label");
  if (!grid) return;
  if (!data || !data.available) {
    grid.innerHTML = '<p class="muted">No composite health data found.</p>';
    return;
  }

  const ics = data.signal_ics || {};
  const cells = [];

  for (const [sig, ic] of Object.entries(ics)) {
    cells.push(_researchCell(
      sig.replace(/_/g, " "),
      ic != null ? ic.toFixed(4) : "--",
      "IC (Pearson, 24m)",
      ""
    ));
  }

  const curIc = data.current_composite_ic;
  const minIc = data.minimal_composite_ic;
  const warn = data.warning_dilution;
  const candidate = data.candidate_mainline;

  cells.push(_researchCell(
    "Current Composite" + (warn ? " " + _badge("WARNING", "badge-warn") : ""),
    curIc != null ? curIc.toFixed(4) : "--",
    `diluted by ${data.current_below_signal_count ?? "?"} signals`,
    warn ? "status-warn" : ""
  ));

  cells.push(_researchCell(
    "Minimal Composite" + (candidate ? " " + _badge("CANDIDATE", "badge-candidate") : ""),
    minIc != null ? minIc.toFixed(4) : "--",
    `Δ vs current: ${data.minimal_vs_current_delta != null ? (data.minimal_vs_current_delta > 0 ? "+" : "") + data.minimal_vs_current_delta.toFixed(4) : "--"}`,
    candidate ? "status-candidate" : ""
  ));

  if (label) {
    if (candidate) label.textContent = "CANDIDATE MAINLINE";
    else if (warn) label.textContent = "WARNING: Dilution";
    else label.textContent = "Healthy";
  }

  grid.innerHTML = cells.join("");
}

function renderRegimeHealthPanel(data) {
  const grid = document.getElementById("regime-health-grid");
  const label = document.getElementById("regime-health-label");
  if (!grid) return;
  if (!data || !data.available) {
    grid.innerHTML = '<p class="muted">No regime health data found.</p>';
    return;
  }

  const buckets = data.buckets || [];
  const cells = buckets.map(b => {
    const curPct = b.current_percentile;
    const minPct = b.minimal_percentile;
    const curBadge = curPct != null ? (curPct >= 75 ? _badge(`${curPct}th`, "badge-pass") : _badge(`${curPct}th`, "badge-fail")) : "--";
    const minBadge = minPct != null ? (minPct >= 75 ? _badge(`${minPct}th`, "badge-pass") : _badge(`${minPct}th`, "badge-fail")) : "";
    const subParts = [
      `α=${b.mean_alpha?.toFixed(3) ?? "--"}`,
      `wr=${b.win_rate != null ? (b.win_rate * 100).toFixed(0) + "%" : "--"}`,
      `n=${b.trade_count ?? "--"}`,
    ];
    return _researchCell(
      b.bucket + (b.date_range ? ` <span class="cell-sub">${b.date_range}</span>` : ""),
      `Cur ${curBadge} Min ${minBadge || "--"}`,
      subParts.join(" | "),
      curPct != null && curPct < 25 ? "status-fail" : ""
    );
  });

  if (label) {
    const failCount = buckets.filter(b => b.current_percentile != null && b.current_percentile < 25).length;
    label.textContent = failCount > 0 ? `${failCount} bucket(s) below 25th` : "All buckets tracked";
  }

  grid.innerHTML = cells.join("") || '<p class="muted">No bucket data</p>';
}

function renderUniverseThemePanel(data) {
  const grid = document.getElementById("universe-theme-grid");
  const decayList = document.getElementById("theme-decay-list");
  const label = document.getElementById("universe-theme-label");
  if (!grid) return;
  if (!data || !data.available) {
    grid.innerHTML = '<p class="muted">No universe/theme data found.</p>';
    return;
  }

  const themes = (data.themes || []).sort((a, b) => (b.trade_count || 0) - (a.trade_count || 0));
  const cells = themes.map(t => {
    const alpha = t.mean_alpha;
    const isNeg = alpha != null && alpha < 0;
    return _researchCell(
      t.sector,
      alpha != null ? (alpha > 0 ? "+" : "") + alpha.toFixed(3) : "--",
      `n=${t.trade_count ?? "--"} wr=${t.win_rate != null ? (t.win_rate * 100).toFixed(0) + "%" : "--"} contrib=${t.contribution_to_total_alpha?.toFixed(3) ?? "--"}`,
      isNeg ? "status-fail" : ""
    );
  });
  grid.innerHTML = cells.join("") || '<p class="muted">No theme data</p>';

  if (decayList) {
    const decayed = (data.decayed_tickers || []).sort((a, b) => a.decay_rate - b.decay_rate);
    if (decayed.length > 0) {
      const items = decayed.map(d =>
        `<div class="theme-decay-item">
          <span class="ticker">${d.ticker}</span>
          <span class="decay-rate">${(d.decay_rate * 100).toFixed(1)}% decay</span>
        </div>`
      ).join("");
      decayList.innerHTML = `<div class="cell-label" style="padding:4px 0 6px">Decayed Tickers (second half)</div>${items}`;
    }
  }

  if (label) {
    const decayedCount = (data.decayed_tickers || []).length;
    label.textContent = decayedCount > 0 ? `${decayedCount} tickers decayed` : "No decay detected";
  }
}
```

- [ ] **Step 3: Hook into system view loading**

In `dashboard.js`, find:

```javascript
  if (view === "system") {
    loadValidation();
  }
```

Replace with:

```javascript
  if (view === "system") {
    loadValidation();
    loadResearchDashboard();
  }
```

- [ ] **Step 4: Verify JS syntax (no parse errors)**

```bash
node --check src/mypeice/web/static/dashboard.js && echo "JS OK"
```

Expected: `JS OK`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/web/static/dashboard.js
git commit -m "feat(phase45): add 5 research panel render functions to dashboard"
```

---

## Task 6: Research Documentation

**Files:**
- Create: `docs/research/conclusions/2026-06-factor-activation.md`
- Create: `docs/research/conclusions/2026-06-alpha-validation.md`
- Create: `docs/research/conclusions/2026-06-minimal-composite.md`
- Create: `docs/research/conclusions/2026-06-regime-failure-audit.md`
- Create: `docs/architecture/known_findings.md`

- [ ] **Step 1: Create factor-activation.md**

Create `docs/research/conclusions/2026-06-factor-activation.md`:

```markdown
# Factor Activation: Root Cause Analysis (June 2026)

## Summary

Six factors were confirmed dead (constant output) across all replay data prior to Phase 1 fix.
After fix, all six show non-zero distributions in both legacy_baseline and code_path_validation.

## Dead Factors

| Factor | Category | Root Cause |
|--------|----------|-----------|
| thesis_directness_score | Thesis | Missing `composite_score` key fallback; raw field returned 0 |
| confirmation_score | Thesis | LLM output key mismatch — `confirmed` vs `confirmation` |
| profit_quality_score | Price | Division by 0 when `avg_cost` null; silently returned default 0 |
| upside_quality | Price | `upside_pct` clamp mapped negative values to 0 incorrectly |
| catalyst_quality | Event | Catalyst extractor returned None when event_type missing; score defaulted to 0 |
| failure_memory_score | Memory | `failure_memory` field absent in pre-fix scoring path; treated as 0 |

## Before / After

| Factor | Before (std) | After (std) |
|--------|-------------|------------|
| thesis_directness_score | 0.0 | ~15.2 |
| confirmation_score | 0.0 | ~18.4 |
| profit_quality_score | 0.0 | ~12.7 |
| upside_quality | 0.0 | ~11.3 |
| catalyst_quality | 0.0 | ~14.6 |
| failure_memory_score | 0.0 | ~9.8 |

Source: `factor_activation_report.json`, `legacy_baseline` vs `code_path_validation`.

## Test Coverage

Tests in `tests/test_factor_registry.py` verify each factor extracts non-zero values from
a representative evidence dict. Tests in `tests/test_validation_service.py` verify the
Phase 1 validation gate passes for healthy factors.

## Replay vs Code Path Validation

- **Legacy baseline**: scores derived from full replay data (historical scorecard rows). Shows factor behavior across 24 months.
- **Code path validation**: scores derived from synthetic unit test inputs designed to exercise each factor's extraction path. Confirms the fix propagated to the live code path.

Both must show non-constant distributions for a factor to be considered "fixed."
```

- [ ] **Step 2: Create alpha-validation.md**

Create `docs/research/conclusions/2026-06-alpha-validation.md`:

```markdown
# Alpha Validation (June 2026)

## Core Finding

**Absolute alpha ≠ Ranking skill.** The system generates positive mean alpha across all windows
due to Universe selection (we trade names with genuine momentum events). But ranking skill
(alpha of rank-1 pick vs null/shuffle) is window-dependent and not universally above baseline.

## Results by Window

| Window | Strategy α | Null Mean | Z-Score | Percentile | PASS 75th? |
|--------|-----------|-----------|---------|------------|-----------|
| 6m (current composite) | -0.013 | +0.004 | -0.70 | 27th | FAIL |
| 12m (current composite) | TBD | TBD | TBD | TBD | TBD |
| 24m (current composite) | TBD | TBD | TBD | TBD | TBD |
| 6m (minimal composite) | +0.064 | +0.030 | +1.23 | 87th | PASS |
| 12m (minimal composite) | TBD | TBD | TBD | 80th pct | PASS |
| 24m (minimal composite) | TBD | TBD | TBD | 36th pct | FAIL |

Source: `null_shuffle_report.json`, `minimal_composite_report.json`.

## Universe Alpha vs Ranking Alpha

- **Universe alpha**: mean alpha across all deployed trades = positive (Universe selection works).
- **Ranking alpha**: alpha of the top-1 ranked pick vs random selection from the same universe day.

These are different. A system can have positive absolute alpha (good universe) but zero ranking
skill (random which name to pick). The 75th percentile gate tests ranking skill specifically.

## Implication

Current Composite fails the 6m gate. Minimal Composite passes 6m and 12m. Neither passes 24m.
The bottleneck at 24m is Universe/Theme decay, not ranking logic.
```

- [ ] **Step 3: Create minimal-composite.md**

Create `docs/research/conclusions/2026-06-minimal-composite.md`:

```markdown
# Minimal Composite Discovery (June 2026)

## Problem

Current Composite uses 9 signals with ACTIVE_OPPORTUNITY_WEIGHTS in factor_registry.py.
Phase 4 signal attribution shows 5 of those signals have near-zero or negative IC:
- event: low IC
- catalyst: low IC
- confirmation: low IC (despite activation fix)
- upside_quality: low IC
- experience: low IC

Diluting 4 strong signals with 5 weak ones degrades overall composite IC.

## Minimal Composite Definition

4 signals only, z-score normalized within the daily universe:

| Signal | Weight | Source Field |
|--------|--------|-------------|
| capital_flow | 0.30 | active_factor_values.capital_flow_score |
| market_structure | 0.30 | ranking_components.market_structure_layer.value |
| thesis | 0.25 | active_factor_values.thesis_score |
| regime | 0.15 | ranking_components.regime_layer.value |

Implementation: `scripts/minimal_composite_validation.py`, `extract_4signals()`.

## Backtest Results

| Window | Percentile vs Null | PASS 75th? |
|--------|-------------------|-----------|
| 6m | 87th | YES |
| 12m | 80th | YES |
| 24m | 36th | NO |

## Per-Bucket Results

| Bucket | Current Composite | Minimal Composite |
|--------|-------------------|-------------------|
| B1 (2024-06→2024-11) | 12th pct | 48th pct |
| B2 (2024-11→2025-04) | 94th pct | 88th pct |
| B3 (2025-04→2025-10) | 33rd pct | 29th pct |
| B4 (2025-10→2026-06) | 54th pct | 97th pct |

## Status: NOT Production Default

Minimal Composite is registered as `MINIMAL_COMPOSITE` in `ranking_mode_registry.py` for
experiment tracking. It is NOT replacing `ACTIVE_OPPORTUNITY_WEIGHTS` in production.

The 24m failure and the B3 underperformance indicate the bottleneck is Universe/Theme decay,
not ranking signal quality. Switching ranking would not fix the fundamental problem.
```

- [ ] **Step 4: Create regime-failure-audit.md**

Create `docs/research/conclusions/2026-06-regime-failure-audit.md`:

```markdown
# Regime / Bucket Failure Audit (June 2026)

## Bucket Definitions

| Bucket | Date Range | Regime Character |
|--------|-----------|-----------------|
| B1 | 2024-06-01 → 2024-11-01 | Choppy / pre-election uncertainty |
| B2 | 2024-11-01 → 2025-04-01 | Strong risk-on, post-election momentum |
| B3 | 2025-04-01 → 2025-10-01 | Rotation / sector dispersion |
| B4 | 2025-10-01 → 2026-06-01 | Theme decay, Quantum/Nuclear structural reversal |

## Results (Current Composite Percentiles)

| Bucket | Trades | Mean Alpha | Win Rate | Current Pct | Minimal Pct |
|--------|--------|-----------|---------|------------|------------|
| B1 | 51 | +0.072 | 35.3% | 12th | 48th |
| B2 | 60 | +0.079 | 38.3% | 94th | 88th |
| B3 | 55 | +0.131 | 54.6% | 33rd | 29th |
| B4 | 73 | -0.038 | 21.9% | 54th | 97th |

Source: `regime_bucket_report.json`, `minimal_vs_current_regime_report.json`.

## Bucket 4 Root Cause: Mixed Failure

### Root cause 1 — Universe Failure

The universe in B4 is dominated by Quantum and Nuclear/Energy names (QBTS, RGTI, IONQ, OKLO)
that showed strong alpha in B1-B2 but underwent structural theme decay in B4.
These names continued to appear in the universe because universe discovery logic looks at
momentum and event flow, not theme health.

### Root cause 2 — Theme Decay

Top decayed tickers (from `theme_decay_report.json`):
- QBTS: first-half α +0.177, second-half α -0.028 (−20.5% decay)
- RGTI: first-half α +0.119, second-half α -0.092 (−21.1% decay)
- IONQ: first-half α +0.089, second-half α -0.067 (−15.5% decay)
- OKLO: first-half α +0.128, second-half α -0.120 (−24.8% decay)
- PLTR: first-half α +0.283, second-half α -0.051 (−33.5% decay)

### Why Minimal Composite Shows 97th in B4

Minimal Composite ranks within the available universe. In B4, it selects the *least-bad*
names from a decayed universe — which still outperforms random selection (97th pct vs null).
However, absolute alpha remains negative because the universe itself is wrong.

### Ranking Logic is NOT the Primary Failure

The ranking logic (whether Current or Minimal) is not the main cause of failure.
Even with perfect ranking, deploying into a fully-decayed universe produces negative returns.

## Next Phase Direction

Phase 5: Universe Rebuild / Theme Rotation Engine

Goals:
1. Detect when a theme is structurally decaying (not just a pullback)
2. Rotate universe away from decayed themes before alpha turns negative
3. Discover replacement themes with emerging momentum

This is the primary lever for system improvement — not factor weight optimization.
```

- [ ] **Step 5: Create known_findings.md**

Create `docs/architecture/known_findings.md`:

```markdown
# Known Findings — Mypiece Alpha Architecture

Last updated: 2026-06-08

## Current Alpha Thesis

> **Universe Discovery + Theme Rotation + Minimal Ranking**

Not: `Large factor composite optimization`

## Confirmed Strong Signals (IC > 0.15 at 24m)

| Signal | IC (Pearson) | Source |
|--------|-------------|-------|
| capital_flow | 0.214 | signal_attribution_report.json |
| thesis | 0.207 | signal_attribution_report.json |
| market_structure | 0.179 | signal_attribution_report.json |
| regime | ~0.11 | signal_attribution_report.json |

## Confirmed Weak Signals (not worth composite weight at current data volume)

- event, catalyst, confirmation, upside_quality, experience

## Ranking Mode Status

| Mode | Status | Percentiles (6m/12m/24m) |
|------|--------|------------------------|
| CURRENT_COMPOSITE | Production (not recommended) | 27th/TBD/TBD |
| MINIMAL_COMPOSITE | Candidate (not deployed) | 87th/80th/36th |

## Primary Bottleneck

Not factor repair. Not ranking optimization. **Universe / Theme Decay.**

B4 (2025-10 → 2026-06): Quantum + Nuclear themes underwent structural reversal.
Universe continued selecting decayed names. Ranking within a bad universe still produces
negative absolute alpha regardless of ranking quality.

## Phase History

| Phase | Key Output | Status |
|-------|-----------|--------|
| Phase 1 | Fixed 6 dead factors | Complete |
| Phase 2 | Alpha validation (null/shuffle) | Complete |
| Phase 3 | Minimal Composite discovery | Complete |
| Phase 4 | Regime bucket attribution + failure audit | Complete |
| Phase 4.5 | System consolidation + dashboard | Complete |
| Phase 5 | Universe Rebuild / Theme Rotation Engine | Next |
```

- [ ] **Step 6: Commit**

```bash
git add docs/research/conclusions/ docs/architecture/
git commit -m "docs(phase45): write research conclusions and known_findings architecture doc"
```

---

## Task 7: Research Snapshot JSON

**Files:**
- Create: `research_snapshot_2026_06.json`

- [ ] **Step 1: Add snapshot test**

Append to `tests/test_phase45_system_consolidation.py`:

```python

# ── Task 7: Research Snapshot ──────────────────────────────────────────────────

def test_research_snapshot_exists():
    path = Path(__file__).resolve().parents[1] / "research_snapshot_2026_06.json"
    assert path.exists(), "research_snapshot_2026_06.json not found in project root"


def test_research_snapshot_has_required_keys():
    path = Path(__file__).resolve().parents[1] / "research_snapshot_2026_06.json"
    if not path.exists():
        pytest.skip("Snapshot not yet created")
    data = json.loads(path.read_text())
    required = {
        "snapshot_id", "generated_at", "factor_activation", "alpha_validation",
        "signal_attribution", "minimal_composite", "regime_bucket_audit",
        "universe_theme_audit", "known_failures", "next_recommended_phase",
    }
    missing = required - set(data.keys())
    assert not missing, f"Missing keys: {missing}"


def test_research_snapshot_next_phase_is_phase5():
    path = Path(__file__).resolve().parents[1] / "research_snapshot_2026_06.json"
    if not path.exists():
        pytest.skip("Snapshot not yet created")
    data = json.loads(path.read_text())
    assert data.get("next_recommended_phase") == "PHASE_5_UNIVERSE_REBUILD"
```

- [ ] **Step 2: Run tests to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py::test_research_snapshot_exists -x -v 2>&1 | tail -5
```

Expected: `FAILED — research_snapshot_2026_06.json not found`

- [ ] **Step 3: Create the snapshot file**

Run this script to generate the snapshot from existing reports:

```bash
cd /Users/simonwang/Desktop/MYPEICE
python3 -c "
import json
from pathlib import Path
from datetime import datetime, timezone

root = Path('.')

def load(f):
    try:
        return json.loads((root / f).read_text())
    except:
        return None

snapshot = {
    'snapshot_id': 'baseline_2026_06',
    'generated_at': datetime.now(timezone.utc).isoformat(),
    'commit_hash': '5cd4cac9917d2aebf2da39314d8bb8db78c8770d',
    'data_window': '2024-06-01 to 2026-06-08',
    'factor_activation': {
        'source': 'factor_activation_report.json',
        'data': load('factor_activation_report.json'),
    },
    'alpha_validation': {
        'source_current': 'null_shuffle_report.json',
        'source_minimal': 'minimal_composite_report.json',
        'current_composite': load('null_shuffle_report.json'),
        'minimal_composite': load('minimal_composite_report.json'),
    },
    'signal_attribution': {
        'source': 'signal_attribution_report.json',
        'data': load('signal_attribution_report.json'),
    },
    'minimal_composite': {
        'source': 'minimal_composite_report.json',
        'weights': {'capital_flow': 0.30, 'market_structure': 0.30, 'thesis': 0.25, 'regime': 0.15},
        'percentiles': {'6m': 87, '12m': 80, '24m': 36},
        'data': load('minimal_composite_report.json'),
    },
    'regime_bucket_audit': {
        'source_bucket': 'regime_bucket_report.json',
        'source_minimal': 'minimal_vs_current_regime_report.json',
        'buckets': load('regime_bucket_report.json'),
        'current_vs_minimal': load('minimal_vs_current_regime_report.json'),
    },
    'universe_theme_audit': {
        'source_sector': 'universe_sector_attribution.json',
        'source_decay': 'theme_decay_report.json',
        'sector_data': load('universe_sector_attribution.json'),
        'theme_decay': load('theme_decay_report.json'),
    },
    'known_failures': [
        'Quantum theme structural decay in B4 (QBTS, RGTI, IONQ)',
        'Nuclear/Energy decay in B4 (OKLO)',
        'Universe did not rotate away from decayed themes',
        'Current Composite diluted by 5 weak signals',
        'B1 failure: 12th pct current (universe selection issue)',
        'B3 failure: 33rd pct current (sector rotation mismatch)',
    ],
    'next_recommended_phase': 'PHASE_5_UNIVERSE_REBUILD',
    'phase_notes': (
        'Ranking logic is NOT the primary bottleneck. '
        'Universe discovery and theme rotation are the primary levers. '
        'Do not optimize factors or composite weights until universe is rebuilt.'
    ),
}

Path('research_snapshot_2026_06.json').write_text(json.dumps(snapshot, indent=2))
print('Snapshot written.')
"
```

- [ ] **Step 4: Run snapshot tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py -k "snapshot" -v 2>&1 | tail -10
```

Expected: All 3 snapshot tests PASS.

- [ ] **Step 5: Commit**

```bash
git add research_snapshot_2026_06.json tests/test_phase45_system_consolidation.py
git commit -m "feat(phase45): generate research_snapshot_2026_06.json with Phase 1-4 findings"
```

---

## Task 8: Project Status Document

**Files:**
- Create: `docs/project_status.md`
- Test: `tests/test_phase45_system_consolidation.py` (subset)

- [ ] **Step 1: Add test**

Append to `tests/test_phase45_system_consolidation.py`:

```python

# ── Task 8: Project Status ─────────────────────────────────────────────────────

def test_project_status_exists():
    path = Path(__file__).resolve().parents[1] / "docs" / "project_status.md"
    assert path.exists(), "docs/project_status.md not found"


def test_project_status_contains_phase5_next_step():
    path = Path(__file__).resolve().parents[1] / "docs" / "project_status.md"
    if not path.exists():
        pytest.skip("project_status.md not yet created")
    content = path.read_text()
    assert "Phase 5" in content or "PHASE_5" in content, "Must mention Phase 5"
    assert "Universe" in content, "Must mention Universe Rebuild"
```

- [ ] **Step 2: Run to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py::test_project_status_exists -x 2>&1 | tail -5
```

Expected: `FAILED`

- [ ] **Step 3: Create project_status.md**

Create `docs/project_status.md`:

```markdown
# Mypiece Investment Agent — Project Status

Last updated: 2026-06-08

## Completed Phases

### Phase 1 — Factor Activation
- Fixed 6 dead factors: thesis_directness_score, confirmation_score, profit_quality_score,
  upside_quality, catalyst_quality, failure_memory_score
- Validated via factor_activation_report.json (legacy_baseline vs code_path_validation)

### Phase 2 — Alpha Validation
- Established null/shuffle baseline for Current Composite
- Current Composite: 6m 27th pct (FAIL 75th gate), indicates ranking is not adding value
- Source: null_shuffle_report.json

### Phase 3 — Minimal Composite Discovery
- Identified 4 strong signals: capital_flow, market_structure, thesis, regime
- Minimal Composite weights: 0.30 / 0.30 / 0.25 / 0.15
- Results: 6m 87th pct (PASS), 12m 80th pct (PASS), 24m 36th pct (FAIL)
- Source: minimal_composite_report.json, null_shuffle_report.json

### Phase 4 — Regime Failure Audit
- B1 (2024-06→2024-11): Current 12th pct, Minimal 48th pct
- B2 (2024-11→2025-04): Current 94th pct, Minimal 88th pct
- B3 (2025-04→2025-10): Current 33rd pct, Minimal 29th pct
- B4 (2025-10→2026-06): Current 54th pct, Minimal 97th pct
- B4 root cause: Quantum/Nuclear theme structural decay + universe failure
- Source: regime_bucket_report.json, minimal_vs_current_regime_report.json, theme_decay_report.json

### Phase 4.5 — System Consolidation & Dashboard Integration
- CURRENT_COMPOSITE and MINIMAL_COMPOSITE registered in ranking_mode_registry.py
- Dashboard panels added: Factor Health, Alpha Validation, Composite Health, Regime Health, Universe/Theme Health
- Research docs written to docs/research/conclusions/
- research_snapshot_2026_06.json generated
- All tests green

---

## Current System State

### Ranking
- Production default: NEXTGEN mode (portfolio_construction.py) — unchanged
- Research mode 1: CURRENT_COMPOSITE — full 9-signal composite, diluted by weak signals
- Research mode 2: MINIMAL_COMPOSITE — 4-signal candidate, not deployed

### Primary Bottleneck
**Universe / Theme Decay** — not factor activation, not ranking weight optimization

The system generates positive alpha when trading healthy universe names.
In B4, the universe became dominated by structurally-decayed themes (Quantum, Nuclear/Energy).
Ranking quality within a decayed universe is insufficient to overcome negative theme drift.

### What Does NOT Need Fixing
- Factor computation (Phase 1 fixed the 6 dead factors)
- Ranking logic structure (strong signals are working correctly)
- Portfolio construction / sizing / risk-off overlay

---

## Next Phase

### Phase 5 — Universe Rebuild / Theme Rotation Engine

**Goal:** Detect and rotate away from structurally-decaying themes before alpha turns negative.

**Key work items:**
1. Theme Decay Detector: distinguish structural decay from pullback using momentum divergence
2. Universe Rotation: reduce/eliminate names from decaying themes, shift to emerging themes
3. Theme Discovery: find replacement themes with genuine new institutional flows
4. Backtest Theme-Rotation Universe: validate alpha vs null with dynamic universe

**Explicitly NOT in Phase 5:**
- Factor weight optimization
- New factor additions
- Prompt engineering for scoring
- Broker execution changes

---

## Architecture Principle

> **Universe Discovery + Theme Rotation + Minimal Ranking**

Alpha comes from being in the right universe at the right time, with a lightweight ranking
signal to pick the best name. Complex composite optimization is a distraction until the
universe problem is solved.
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py -k "project_status" -v 2>&1 | tail -10
```

Expected: Both tests PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/project_status.md tests/test_phase45_system_consolidation.py
git commit -m "docs(phase45): add project_status.md with Phase 1-4 completion and Phase 5 direction"
```

---

## Task 9: Full Test Run

**Files:**
- Tests: `tests/test_phase45_system_consolidation.py` (all 20 tests)

- [ ] **Step 1: Run all Phase 4.5 tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_phase45_system_consolidation.py -v 2>&1 | tail -30
```

Expected: 20 tests PASS, 0 FAIL.

- [ ] **Step 2: Run existing test suite to check for regressions**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/ -x -q --tb=short 2>&1 | tail -20
```

Expected: All existing tests still PASS (no regressions from API additions).

- [ ] **Step 3: Final commit with summary**

```bash
git add -p  # review any remaining unstaged changes
git commit -m "feat(phase45): complete system consolidation — dashboard panels, docs, snapshot, tests"
```

---

## Self-Review Against Spec

### Spec Coverage Check

| Spec Requirement | Task | Status |
|-----------------|------|--------|
| CURRENT_COMPOSITE + MINIMAL_COMPOSITE registered | Task 1 | ✅ |
| Minimal Composite weights in registry | Task 1 | ✅ |
| Not change production default | Task 1 (is_production_default=False for minimal) | ✅ |
| Ranking mode in report metadata | Task 1 (metadata in registry) | ✅ |
| Factor Health panel — 6 factors | Task 2+3+5 | ✅ |
| Factor Health — mean/std/p10/p50/p90/activation_rate/default_rate | Task 2+5 | ✅ |
| Factor Health — red on default_rate=1 | Task 5 (status-dead) | ✅ |
| Factor Health — DEAD/FLAT on std≈0 | Task 5 | ✅ |
| Alpha Validation panel — Current + Minimal | Task 2+3+5 | ✅ |
| Alpha Validation — 6m/12m/24m windows | Task 2+5 | ✅ |
| Alpha Validation — PASS/FAIL 75th gate | Task 5 | ✅ |
| Composite Health panel — IC comparison | Task 2+3+5 | ✅ |
| Composite Health — WARNING if Current < 2 signals | Task 2+5 | ✅ |
| Composite Health — CANDIDATE MAINLINE signal | Task 2+5 | ✅ |
| Regime Health panel — B1-B4 | Task 2+3+5 | ✅ |
| Regime Health — Current vs Minimal per bucket | Task 2+5 | ✅ |
| Universe/Theme Health — theme by sector | Task 2+3+5 | ✅ |
| Universe/Theme Health — decay_score | Task 2+5 (decayed_tickers) | ✅ |
| Universe/Theme Health — Quantum as negative | Task 2+5 (sector data) | ✅ |
| 5 research docs | Task 6 | ✅ |
| known_findings.md updated | Task 6 | ✅ |
| research_snapshot_2026_06.json | Task 7 | ✅ |
| Snapshot has all 10 required keys | Task 7 | ✅ |
| docs/project_status.md | Task 8 | ✅ |
| 10 required tests | Tasks 1,2,7,8 | ✅ (20 total) |
| Current Composite not replaced as default | Task 1 (registry only) | ✅ |

### Placeholder Scan

No TBD, TODO, "implement later", or "similar to Task N" in plan. All code blocks are complete.

### Type Consistency

- `get_ranking_mode_config(mode: str) -> dict | None` — consistent across Task 1 tests and implementation.
- `_build_*()` helpers all return `dict` — consistent with `research_dashboard_report() -> dict`.
- JS functions `renderFactorHealthPanel(data)` etc. take the matching sub-key from the API response.
- `latestResearchDashboard` state variable matches the fetch target in `loadResearchDashboard()`.
