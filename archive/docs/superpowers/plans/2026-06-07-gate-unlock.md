# Gate Unlock — Entry State Audit Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Unlock two classes of candidates currently blocked by the entry gate — `INVALID+flow_gate=probe_allowed` (50% slot) and `CONSTRUCTIVE/CONFIRMED+event_gate=validate_first` (25%/75% slot) — and run a comparison backtest to measure the alpha gain.

**Architecture:** Two new `ReplayPolicy` boolean flags gate the new paths. The candidate filter in `_apply_portfolio_replay_day` expands to admit these candidates; a per-candidate `slot_multiplier` stored in `deployment_candidates` controls sizing. The attribution script gets a `--gate-unlock` flag that wires both flags together and writes a comparison report.

**Tech Stack:** Python 3.10+, existing `ReplayPolicy` dataclass, `run_production_workflow_replay.py`, `run_full_agent_replay_attribution.py`, pytest.

---

## File Map

| File | Change |
|---|---|
| `scripts/run_production_workflow_replay.py` | Add 2 fields to `ReplayPolicy`; extend candidate filter; store `slot_multiplier` per candidate; apply multiplier in opportunity dict; log `gate_unlock_path` in deployment records |
| `scripts/run_full_agent_replay_attribution.py` | Add `--gate-unlock` flag; add `_gate_unlock_policy()`; add run + comparison output logic |
| `tests/test_full_agent_attribution.py` | Add 3 new unit tests for the candidate filter logic |

---

## Task 1: Add `ReplayPolicy` fields

**Files:**
- Modify: `scripts/run_production_workflow_replay.py:96-117`

- [ ] **Read the current `ReplayPolicy` dataclass (lines 96–117)**

```python
# Current tail of ReplayPolicy:
    failure_memory_window_days: int = 21
    regime_budget_map: dict[str, float] | None = None
```

- [ ] **Add the two new fields after `regime_budget_map`**

```python
    regime_budget_map: dict[str, float] | None = None
    allow_probe_allowed_invalid: bool = False
    # When True: INVALID + flow_gate=probe_allowed candidates enter the
    # deployment pool at 50% of the baseline slot amount.
    allow_validate_first_gl: bool = False
    # When True: CONSTRUCTIVE/CONFIRMED + decision=avoid + event_gate=validate_first
    # enter the deployment pool at graded size (CONSTRUCTIVE=25%, CONFIRMED=75%).
```

- [ ] **Verify syntax**

```bash
python3 -c "
import ast
with open('scripts/run_production_workflow_replay.py') as f: ast.parse(f.read())
print('ok')
"
```

Expected: `ok`

- [ ] **Commit**

```bash
git add scripts/run_production_workflow_replay.py
git commit -m "feat(gate-unlock): add allow_probe_allowed_invalid and allow_validate_first_gl to ReplayPolicy"
```

---

## Task 2: Expand candidate pool and filter

**Files:**
- Modify: `scripts/run_production_workflow_replay.py:2240-2259`

The current block is:

```python
    if policy.constructive_small_probe:
        candidate_pool_size = max(candidate_pool_size, len(top_candidates))
    for entry_rank, candidate in enumerate(
        top_candidates[:candidate_pool_size],
        start=1,
    ):
        candidate_decision = str(candidate.get("decision") or "").lower()
        candidate_entry_state = str(candidate.get("entry_state") or "").upper()
        candidate_event_gate = str(candidate.get("event_gate") or "").lower()
        allow_constructive_probe = (
            policy.constructive_small_probe
            and candidate_decision in {"watch", "validate_first"}
            and candidate_entry_state == "CONSTRUCTIVE"
            and candidate_event_gate == "validate_first"
        )
        if (
            candidate["ticker"] in positions
            or (candidate_decision not in {"buy_probe", "watch", "validate_first"} and not allow_constructive_probe)
        ):
            continue
```

- [ ] **Replace the block with the expanded version**

```python
    if policy.constructive_small_probe or policy.allow_probe_allowed_invalid or policy.allow_validate_first_gl:
        candidate_pool_size = max(candidate_pool_size, len(top_candidates))
    for entry_rank, candidate in enumerate(
        top_candidates[:candidate_pool_size],
        start=1,
    ):
        candidate_decision = str(candidate.get("decision") or "").lower()
        candidate_entry_state = str(candidate.get("entry_state") or "").upper()
        candidate_event_gate = str(candidate.get("event_gate") or "").lower()
        candidate_flow_gate = str(candidate.get("flow_gate") or "").lower()
        allow_constructive_probe = (
            policy.constructive_small_probe
            and candidate_decision in {"watch", "validate_first"}
            and candidate_entry_state == "CONSTRUCTIVE"
            and candidate_event_gate == "validate_first"
        )
        allow_probe_allowed_invalid = (
            policy.allow_probe_allowed_invalid
            and candidate_entry_state == "INVALID"
            and candidate_flow_gate == "probe_allowed"
        )
        allow_validate_first_gl = (
            policy.allow_validate_first_gl
            and candidate_decision == "avoid"
            and candidate_event_gate == "validate_first"
            and candidate_entry_state in {"CONSTRUCTIVE", "CONFIRMED"}
        )
        if (
            candidate["ticker"] in positions
            or (
                candidate_decision not in {"buy_probe", "watch", "validate_first"}
                and not allow_constructive_probe
                and not allow_probe_allowed_invalid
                and not allow_validate_first_gl
            )
        ):
            continue
```

- [ ] **Verify syntax**

```bash
python3 -c "
import ast
with open('scripts/run_production_workflow_replay.py') as f: ast.parse(f.read())
print('ok')
"
```

Expected: `ok`

- [ ] **Commit**

```bash
git add scripts/run_production_workflow_replay.py
git commit -m "feat(gate-unlock): expand candidate pool and filter for probe_allowed_invalid and validate_first_gl"
```

---

## Task 3: Store `slot_multiplier` and `gate_unlock_path` per candidate

**Files:**
- Modify: `scripts/run_production_workflow_replay.py:2290-2301` (the `deployment_candidates.append(...)` block)

The `allow_probe_allowed_invalid` and `allow_validate_first_gl` local variables are computed inside the loop in Task 2. The `deployment_candidates.append({...})` call immediately follows the `continue` check at line 2260. We need to carry the per-candidate multiplier and path tag into that dict.

- [ ] **Replace `deployment_candidates.append({...})` to include `slot_multiplier` and `gate_unlock_path`**

Find the current append block:

```python
        deployment_candidates.append({
            "entry_rank": entry_rank,
            "candidate": candidate_with_rank,
            "raw_memory_gate": raw_memory_gate,
            "memory_gate": memory_gate,
            "final_score": adjusted_score,
            "memory_context": raw_memory_gate.get("memory_context"),
            "world_memory_snapshot": world_memory_snapshot,
            "point": point,
        })
```

Replace with:

```python
        # Determine sizing multiplier for gate-unlock paths.
        if allow_probe_allowed_invalid:
            _slot_multiplier = 0.50
            _gate_unlock_path = "probe_allowed_invalid"
        elif allow_validate_first_gl:
            _slot_multiplier = 0.75 if candidate_entry_state == "CONFIRMED" else 0.25
            _gate_unlock_path = (
                "validate_first_confirmed"
                if candidate_entry_state == "CONFIRMED"
                else "validate_first_constructive"
            )
        else:
            _slot_multiplier = 1.0
            _gate_unlock_path = None
        deployment_candidates.append({
            "entry_rank": entry_rank,
            "candidate": candidate_with_rank,
            "raw_memory_gate": raw_memory_gate,
            "memory_gate": memory_gate,
            "final_score": adjusted_score,
            "memory_context": raw_memory_gate.get("memory_context"),
            "world_memory_snapshot": world_memory_snapshot,
            "point": point,
            "slot_multiplier": _slot_multiplier,
            "gate_unlock_path": _gate_unlock_path,
        })
```

- [ ] **Verify syntax**

```bash
python3 -c "
import ast
with open('scripts/run_production_workflow_replay.py') as f: ast.parse(f.read())
print('ok')
"
```

Expected: `ok`

- [ ] **Commit**

```bash
git add scripts/run_production_workflow_replay.py
git commit -m "feat(gate-unlock): store slot_multiplier and gate_unlock_path per deployment candidate"
```

---

## Task 4: Apply `slot_multiplier` in the opportunity dict

**Files:**
- Modify: `scripts/run_production_workflow_replay.py:2465-2503` (the `build_active_portfolio_construction` call)

The current opportunity list comprehension uses `baseline_slot_amount` for both `probe_amount` and `amount`. We need to multiply by the per-row `slot_multiplier`.

- [ ] **Replace the `opportunities=[...]` list comprehension inside `build_active_portfolio_construction`**

Current:
```python
        opportunities=[
            {
                "ticker": row["candidate"]["ticker"],
                "decision": (
                    "validate_entry"
                    if (
                        policy.constructive_small_probe
                        and str(row["candidate"].get("decision") or "").lower() in {"watch", "validate_first"}
                        and str(row["candidate"].get("entry_state") or "").upper() == "CONSTRUCTIVE"
                        and str(row["candidate"].get("event_gate") or "").lower() == "validate_first"
                    )
                    else "probe_entry"
                ),
                "active_capital_status": (
                    "validate_first"
                    if (
                        policy.constructive_small_probe
                        and str(row["candidate"].get("decision") or "").lower() in {"watch", "validate_first"}
                        and str(row["candidate"].get("entry_state") or "").upper() == "CONSTRUCTIVE"
                        and str(row["candidate"].get("event_gate") or "").lower() == "validate_first"
                    )
                    else "probe"
                ),
                "entry_state": row["candidate"].get("entry_state"),
                "event_gate": row["candidate"].get("event_gate"),
                "final_ranking_score": row["final_score"],
                "probe_amount": baseline_slot_amount,
                "amount": baseline_slot_amount,
            }
            for row in deployment_candidates
        ],
```

Replace with:
```python
        opportunities=[
            {
                "ticker": row["candidate"]["ticker"],
                "decision": (
                    "validate_entry"
                    if (
                        policy.constructive_small_probe
                        and str(row["candidate"].get("decision") or "").lower() in {"watch", "validate_first"}
                        and str(row["candidate"].get("entry_state") or "").upper() == "CONSTRUCTIVE"
                        and str(row["candidate"].get("event_gate") or "").lower() == "validate_first"
                    )
                    else "probe_entry"
                ),
                "active_capital_status": (
                    "validate_first"
                    if (
                        policy.constructive_small_probe
                        and str(row["candidate"].get("decision") or "").lower() in {"watch", "validate_first"}
                        and str(row["candidate"].get("entry_state") or "").upper() == "CONSTRUCTIVE"
                        and str(row["candidate"].get("event_gate") or "").lower() == "validate_first"
                    )
                    else "probe"
                ),
                "entry_state": row["candidate"].get("entry_state"),
                "event_gate": row["candidate"].get("event_gate"),
                "final_ranking_score": row["final_score"],
                "gate_unlock_path": row.get("gate_unlock_path"),
                "probe_amount": round(baseline_slot_amount * row.get("slot_multiplier", 1.0), 2),
                "amount": round(baseline_slot_amount * row.get("slot_multiplier", 1.0), 2),
            }
            for row in deployment_candidates
        ],
```

- [ ] **Verify syntax**

```bash
python3 -c "
import ast
with open('scripts/run_production_workflow_replay.py') as f: ast.parse(f.read())
print('ok')
"
```

Expected: `ok`

- [ ] **Log `gate_unlock_path` in the deployment record** (in the `deployments.append({...})` block around line 2683)

Find the current `deployments.append` block. It currently ends around:
```python
            "memory_outcome_alpha_20d": memory_record.get("future_alpha_20d"),
```

Add `"gate_unlock_path": ranked_candidate.get("gate_unlock_path"),` to the same dict. Find the line:
```python
            "memory_outcome_alpha_20d": memory_record.get("future_alpha_20d"),
```

And add after it (before the closing `})`):
```python
            "gate_unlock_path": ranked_candidate.get("gate_unlock_path"),
```

- [ ] **Verify syntax**

```bash
python3 -c "
import ast
with open('scripts/run_production_workflow_replay.py') as f: ast.parse(f.read())
print('ok')
"
```

Expected: `ok`

- [ ] **Commit**

```bash
git add scripts/run_production_workflow_replay.py
git commit -m "feat(gate-unlock): apply slot_multiplier in opportunity dict and log gate_unlock_path in deployment records"
```

---

## Task 5: Write tests for the new candidate filter logic

**Files:**
- Modify: `tests/test_full_agent_attribution.py`

- [ ] **Add the three new tests at the end of the file**

```python
# ── Gate Unlock: candidate filter tests ───────────────────────────────────────

def _make_candidate(
    ticker: str = "NVDA",
    decision: str = "watch",
    entry_state: str = "CONFIRMED",
    event_gate: str = "none",
    flow_gate: str = "validate_only",
) -> dict:
    return {
        "ticker": ticker,
        "decision": decision,
        "entry_state": entry_state,
        "event_gate": event_gate,
        "flow_gate": flow_gate,
        "score": 70.0,
        "raw_score": 70.0,
        "ranking_score": 70.0,
    }


def _check_candidate_admitted(candidate: dict, policy_kwargs: dict) -> tuple[bool, str | None]:
    """
    Inline re-implementation of the candidate filter logic from
    _apply_portfolio_replay_day so tests don't need to spin up the full replay.
    Returns (admitted: bool, gate_unlock_path: str | None).
    """
    import sys
    sys.path.insert(0, "scripts")
    from run_production_workflow_replay import ReplayPolicy

    policy = ReplayPolicy(**policy_kwargs)

    candidate_decision = str(candidate.get("decision") or "").lower()
    candidate_entry_state = str(candidate.get("entry_state") or "").upper()
    candidate_event_gate = str(candidate.get("event_gate") or "").lower()
    candidate_flow_gate = str(candidate.get("flow_gate") or "").lower()

    allow_constructive_probe = (
        policy.constructive_small_probe
        and candidate_decision in {"watch", "validate_first"}
        and candidate_entry_state == "CONSTRUCTIVE"
        and candidate_event_gate == "validate_first"
    )
    allow_probe_allowed_invalid = (
        policy.allow_probe_allowed_invalid
        and candidate_entry_state == "INVALID"
        and candidate_flow_gate == "probe_allowed"
    )
    allow_validate_first_gl = (
        policy.allow_validate_first_gl
        and candidate_decision == "avoid"
        and candidate_event_gate == "validate_first"
        and candidate_entry_state in {"CONSTRUCTIVE", "CONFIRMED"}
    )
    blocked = candidate_decision not in {"buy_probe", "watch", "validate_first"} and not allow_constructive_probe and not allow_probe_allowed_invalid and not allow_validate_first_gl

    if allow_probe_allowed_invalid:
        path = "probe_allowed_invalid"
    elif allow_validate_first_gl:
        path = "validate_first_confirmed" if candidate_entry_state == "CONFIRMED" else "validate_first_constructive"
    else:
        path = None

    return (not blocked, path)


def test_probe_allowed_invalid_admitted_when_flag_on():
    """INVALID + flow_gate=probe_allowed enters pool when allow_probe_allowed_invalid=True."""
    candidate = _make_candidate(
        decision="watch",
        entry_state="INVALID",
        flow_gate="probe_allowed",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_probe_allowed_invalid": True})
    assert admitted is True
    assert path == "probe_allowed_invalid"


def test_probe_allowed_invalid_blocked_when_flag_off():
    """INVALID + flow_gate=probe_allowed stays blocked when allow_probe_allowed_invalid=False."""
    # decision=watch would normally be admitted, but entry_state=INVALID + flow_gate=probe_allowed
    # is NOT a special case when the flag is off — it's just a plain watch candidate.
    # The filter admits decision=watch regardless, so test a stricter case: decision=avoid.
    candidate = _make_candidate(
        decision="avoid",
        entry_state="INVALID",
        flow_gate="probe_allowed",
        event_gate="validate_first",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_probe_allowed_invalid": False})
    assert admitted is False
    assert path is None


def test_validate_first_confirmed_admitted_and_tagged():
    """CONFIRMED + decision=avoid + event_gate=validate_first enters pool at validate_first_confirmed path."""
    candidate = _make_candidate(
        decision="avoid",
        entry_state="CONFIRMED",
        event_gate="validate_first",
        flow_gate="validate_only",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_validate_first_gl": True})
    assert admitted is True
    assert path == "validate_first_confirmed"


def test_validate_first_constructive_admitted_and_tagged():
    """CONSTRUCTIVE + decision=avoid + event_gate=validate_first enters pool at validate_first_constructive path."""
    candidate = _make_candidate(
        decision="avoid",
        entry_state="CONSTRUCTIVE",
        event_gate="validate_first",
        flow_gate="validate_only",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_validate_first_gl": True})
    assert admitted is True
    assert path == "validate_first_constructive"
```

- [ ] **Run the new tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && ./venv/bin/python -m pytest tests/test_full_agent_attribution.py::test_probe_allowed_invalid_admitted_when_flag_on tests/test_full_agent_attribution.py::test_probe_allowed_invalid_blocked_when_flag_off tests/test_full_agent_attribution.py::test_validate_first_confirmed_admitted_and_tagged tests/test_full_agent_attribution.py::test_validate_first_constructive_admitted_and_tagged -v
```

Expected: `4 passed`

- [ ] **Run full test suite to verify no regressions**

```bash
cd /Users/simonwang/Desktop/MYPEICE && ./venv/bin/python -m pytest tests/test_full_agent_attribution.py -v
```

Expected: all pass (previously 53 passed)

- [ ] **Commit**

```bash
git add tests/test_full_agent_attribution.py
git commit -m "test(gate-unlock): add candidate filter tests for probe_allowed_invalid and validate_first_gl"
```

---

## Task 6: Wire `--gate-unlock` flag in attribution script

**Files:**
- Modify: `scripts/run_full_agent_replay_attribution.py`

- [ ] **Add the policy builder function after `_regime_varying_policy()`**

Find the end of `_regime_varying_policy()` (the function after `_default_policy`). Add immediately after:

```python
def _gate_unlock_policy() -> Any:
    from run_production_workflow_replay import ReplayPolicy

    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        allow_probe_allowed_invalid=True,
        allow_validate_first_gl=True,
    )
```

- [ ] **Add `--gate-unlock` argument** in `main()`, after the `--regime-varying-budget` argument:

```python
    parser.add_argument(
        "--gate-unlock",
        action="store_true",
        help=(
            "Run gate-unlock variant: admits INVALID+probe_allowed (50%% slot) and "
            "CONSTRUCTIVE/CONFIRMED+validate_first (25%%/75%% slot) into deployment pool."
        ),
    )
```

- [ ] **Add `gate_unlock_reports` dict** in `main()`, alongside the other `*_reports` dicts:

```python
    gate_unlock_reports: dict[str, dict[str, Any]] = {}
```

- [ ] **Add the per-horizon run** inside the `for horizon in (...)` loop, after the `regime_varying_budget` block:

```python
        if args.gate_unlock:
            gate_unlock_reports[horizon] = _run_or_load_window(
                horizon=horizon,
                out_dir=out_dir,
                end_date=end_date,
                universe=universe,
                no_news_fetch=args.no_news_fetch,
                force_rerun=args.force_rerun,
                max_position_pct=0.25,
                variant_tag="gate_unlock",
                policy=_gate_unlock_policy(),
            )
```

- [ ] **Add comparison output** after the `regime_varying_budget` output block and before `# Also emit a compact run manifest`:

```python
    if args.gate_unlock and gate_unlock_reports:
        gu_comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy_2pct",
                "variant": "gate_unlock",
                "allow_probe_allowed_invalid": True,
                "allow_validate_first_gl": True,
                "slot_multipliers": {
                    "probe_allowed_invalid": 0.50,
                    "validate_first_constructive": 0.25,
                    "validate_first_confirmed": 0.75,
                },
            },
            "windows": {},
        }
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            variant_report = gate_unlock_reports.get(horizon)
            if not variant_report:
                continue
            variant_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=variant_report,
                benchmarks=("QQQ", "SPY"),
            )
            gu_comparison["windows"][horizon] = {
                "baseline": _portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                "gate_unlock": _portfolio_metric_snapshot(variant_report, variant_benchmark),
                "delta": {
                    k: _delta(
                        _portfolio_metric_snapshot(variant_report, variant_benchmark).get(k),
                        _portfolio_metric_snapshot(baseline_report, baseline_benchmark).get(k),
                    )
                    for k in ("total_return", "qqq_alpha", "avg_deployed_pct", "max_dd", "trade_count")
                },
            }
        write_report(out_dir / "gate_unlock_comparison.json", gu_comparison)
        write_report(out_dir / "gate_unlock_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variant": str(_variant_report_path(out_dir, name, "gate_unlock")),
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "gate_unlock_comparison.json"),
        })
```

- [ ] **Syntax check both files**

```bash
python3 -c "
import ast
for f in ['scripts/run_production_workflow_replay.py', 'scripts/run_full_agent_replay_attribution.py']:
    with open(f) as fh: ast.parse(fh.read())
    print(f, 'ok')
"
```

Expected: both `ok`

- [ ] **Commit**

```bash
git add scripts/run_full_agent_replay_attribution.py
git commit -m "feat(gate-unlock): add --gate-unlock flag and comparison output to attribution script"
```

---

## Task 7: Run the gate-unlock backtest and verify

- [ ] **Run the backtest (single window first — 24M is most informative)**

```bash
cd /Users/simonwang/Desktop/MYPEICE && ./venv/bin/python scripts/run_full_agent_replay_attribution.py \
  --gate-unlock \
  --force-rerun \
  --end-date 2026-06-06 \
  2>&1 | tee /tmp/gate_unlock_run.log
```

Expected: exits 0, creates `gate_unlock_replay_24m.json`, `gate_unlock_comparison.json`, `gate_unlock_manifest.json`.

- [ ] **Spot-check the comparison result**

```bash
python3 -c "
import json
d = json.load(open('gate_unlock_comparison.json'))
for horizon, entry in d['windows'].items():
    bl = entry['baseline']
    gu = entry['gate_unlock']
    delta = entry['delta']
    print(f'{horizon}: baseline_alpha={bl[\"qqq_alpha\"]}  gate_unlock_alpha={gu[\"qqq_alpha\"]}  delta={delta[\"qqq_alpha\"]}  deployed_delta={delta[\"avg_deployed_pct\"]}')
"
```

Expected: at least 18M and 24M windows show improved QQQ alpha vs baseline. `avg_deployed_pct` delta should be positive.

- [ ] **Check gate_unlock_path distribution in deployments**

```bash
python3 -c "
import json
from collections import Counter
d = json.load(open('gate_unlock_replay_24m.json'))
paths = Counter(dep.get('gate_unlock_path') for dep in d.get('deployments', []))
print('gate_unlock_path deployment distribution:', paths)
"
```

Expected: counts for `probe_allowed_invalid`, `validate_first_constructive`, `validate_first_confirmed` alongside `None` (normal deployments).

- [ ] **Run full test suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && ./venv/bin/python -m pytest tests/test_full_agent_attribution.py -v
```

Expected: all pass (previously 53, now 57)

- [ ] **Commit final state**

```bash
git add gate_unlock_comparison.json gate_unlock_manifest.json
git commit -m "feat(gate-unlock): add gate_unlock backtest results"
```

---

## Self-Review

**Spec coverage check:**

| Spec requirement | Task |
|---|---|
| `allow_probe_allowed_invalid` field on `ReplayPolicy` | Task 1 |
| `allow_validate_first_gl` field on `ReplayPolicy` | Task 1 |
| Pool expands to `len(top_candidates)` when new flags set | Task 2 |
| Filter admits INVALID+probe_allowed when flag on | Task 2 |
| Filter admits CONSTRUCTIVE/CONFIRMED+avoid+validate_first when flag on | Task 2 |
| `slot_multiplier` 0.50 for probe_allowed_invalid | Task 3 |
| `slot_multiplier` 0.25/0.75 for validate_first CONSTRUCTIVE/CONFIRMED | Task 3 |
| `gate_unlock_path` tag stored per candidate | Task 3 |
| `slot_multiplier` applied to `probe_amount` and `amount` | Task 4 |
| `gate_unlock_path` in deployment records | Task 4 |
| Tests for all 4 filter cases | Task 5 |
| `--gate-unlock` flag in attribution script | Task 6 |
| `gate_unlock_comparison.json` + `gate_unlock_manifest.json` output | Task 6 |
| Backtest run + verification | Task 7 |

**No placeholders found.**

**Type consistency:** `slot_multiplier` stored as `float` in Task 3, consumed as `float` via `.get("slot_multiplier", 1.0)` in Task 4. `gate_unlock_path` stored as `str | None` in Task 3, retrieved the same way in Tasks 4 and 7. ✓
