# Alpha Stability Audit v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a report-only audit that proves whether PIT-improved returns come from real alpha rather than sample shrinkage, distribution distortion, market regime dependence, selection-vs-market drift, rank concentration, or source-family changes.

**Architecture:** Add a standalone audit script that reads existing replay reports and phase outputs, computes comparable before/after summaries, and writes both JSON and markdown. Keep it read-only: no production scoring or sizing changes, only report generation and tests.

**Tech Stack:** Python 3.10, pytest, json, csv, pathlib, statistics.

---

### Task 1: Define the report schema and baseline/PIT input contract

**Files:**
- Create: `scripts/alpha_stability_audit_v1.py`
- Modify: `tests/test_alpha_stability_audit_v1.py`

- [ ] **Step 1: Write the failing test**

```python
def test_report_schema_contains_all_audit_sections():
    report = build_alpha_stability_audit_v1(...)
    assert set(report["audits"]) == {
        "sample_integrity",
        "distribution",
        "contribution",
        "market_regime",
        "selection_vs_market",
        "rank_attribution",
        "alpha_source_decomposition",
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py -v`
Expected: FAIL because `build_alpha_stability_audit_v1` does not exist yet.

- [ ] **Step 3: Write minimal implementation**

```python
def build_alpha_stability_audit_v1(*, baseline_dir: Path, pit_dir: Path) -> dict[str, Any]:
    return {"generated_from": "alpha_stability_audit_v1", "audits": {}}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py -v`
Expected: PASS after the schema shell exists.

### Task 2: Implement sample integrity and distribution audits

**Files:**
- Modify: `scripts/alpha_stability_audit_v1.py`
- Modify: `tests/test_alpha_stability_audit_v1.py`

- [ ] **Step 1: Write the failing test**

```python
def test_sample_integrity_and_distribution_metrics_are_reported():
    report = build_alpha_stability_audit_v1(...)
    assert report["audits"]["sample_integrity"]["before"]["trade_count"] >= 0
    assert "p10" in report["audits"]["distribution"]["before"]["top1_forward_3d_alpha"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py -v`
Expected: FAIL because metrics are not computed yet.

- [ ] **Step 3: Write minimal implementation**

```python
def _percentiles(values: list[float]) -> dict[str, float | None]:
    ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py -v`
Expected: PASS.

### Task 3: Implement contribution, regime, selection-vs-market, and rank attribution audits

**Files:**
- Modify: `scripts/alpha_stability_audit_v1.py`
- Modify: `tests/test_alpha_stability_audit_v1.py`

- [ ] **Step 1: Write the failing test**

```python
def test_contribution_and_regime_sections_appear():
    report = build_alpha_stability_audit_v1(...)
    assert report["audits"]["contribution"]["top_20_share_pct"] is not None
    assert set(report["audits"]["market_regime"]) == {"bull", "bear", "sideways"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py -v`
Expected: FAIL until the per-regime and contribution computations are added.

- [ ] **Step 3: Write minimal implementation**

```python
def _market_regime_bucket(qqq_rows: list[dict[str, Any]]) -> str:
    ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py -v`
Expected: PASS.

### Task 4: Add CLI, JSON, and markdown writers and generate a real audit artifact

**Files:**
- Modify: `scripts/alpha_stability_audit_v1.py`
- Create: `tests/test_alpha_stability_audit_v1_cli.py`

- [ ] **Step 1: Write the failing test**

```python
def test_cli_writes_json_and_markdown(tmp_path):
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1_cli.py -v`
Expected: FAIL until writer functions and CLI arguments exist.

- [ ] **Step 3: Write minimal implementation**

```python
def main() -> int:
    ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_alpha_stability_audit_v1.py tests/test_alpha_stability_audit_v1_cli.py -v`
Expected: PASS.

- [ ] **Step 5: Generate the real report**

Run: `PYTHONPATH=src .venv/bin/python scripts/alpha_stability_audit_v1.py --baseline-dir outputs/reports --pit-dir /private/tmp/pit_phase_rerun --out-json /private/tmp/pit_phase_rerun/alpha_stability_audit_v1.json --out-md /private/tmp/pit_phase_rerun/alpha_stability_audit_v1.md`

---
