Task 5 Report: CLI Artifact Builder

Status
DONE

Summary
Implemented `scripts/build_phase13_selection_attribution.py` as an analysis-only CLI that loads selector snapshots, replay report, selection trace, and daily panel inputs, then writes the five required artifacts:
- `candidate_selection_dataset.csv`
- `winner_vs_loser_summary.json`
- `selected_vs_rejected_summary.json`
- `theme_exposure_attribution.json`
- `phase13_selection_attribution.md`

RED evidence
- Added a failing CLI test to `tests/test_phase13_selection_attribution.py`.
- Initial targeted run failed because `scripts/build_phase13_selection_attribution.py` did not exist.
- Failure command:
  `PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q`
- Failure shape:
  `CalledProcessError` from the new CLI test, with Python reporting it could not open `scripts/build_phase13_selection_attribution.py`.

GREEN evidence
- Implemented the CLI with:
  - snapshot loading from `<runtime-dir>/daily_selector_artifacts/snapshots/daily_selector_*.json`
  - fallback loading from `<runtime-dir>/daily_selector_artifacts/daily_selector_*.json`
  - replay report JSON loading
  - selection trace JSON loading
  - daily panel CSV loading for `ticker,date,open,high,low,close,volume`
  - dataset build via `build_candidate_dataset(...)`
  - summary build via existing pure attribution functions
  - required CSV / JSON / Markdown writers
- Targeted verification passed:
  `PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q`
- Result:
  `25 passed in 1.02s`

Files changed
- `scripts/build_phase13_selection_attribution.py`
- `tests/test_phase13_selection_attribution.py`
- `.superpowers/sdd/task-5-report.md`

Self-review
- Kept the new CLI read-only and analysis-only.
- Reused the existing pure attribution module instead of changing selection logic.
- The test is temp-file based and does not depend on any real runtime artifacts.
- Markdown includes the exact required warning phrase: `attribution-only, promotes nothing`.
- Artifact names match the spec exactly.

Concerns
- No additional integration helper was needed in `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`.
- The CLI accepts trace JSON as either a list or an object with `rows` / `selection_trace`; that is slightly broader than the brief, but it stays compatible and does not change attribution behavior.

Fix follow-up
- Added coverage for the fallback snapshot loader path where `runtime/daily_selector_artifacts/snapshots` has no matches and the CLI must read `runtime/daily_selector_artifacts/daily_selector_*.json` instead.
- Strengthened the CLI markdown assertion so the test now checks the required sections and table markers, not only the warning phrase.
- Verification:
  `PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q`
  Result: `26 passed in 1.44s`
