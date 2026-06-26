Status: DONE

Files Changed:
- `src/mypeice/satellite/__init__.py`
- `src/mypeice/satellite/insider/__init__.py`
- `src/mypeice/satellite/insider/models.py`
- `src/mypeice/satellite/insider/clusters.py`
- `tests/test_insider_satellite_clusters.py`

Test Commands Run:
- `PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py::test_detect_clusters_uses_filing_acceptance_date_as_asof -q`
  - Result: failed as expected on first run (`ModuleNotFoundError: No module named 'mypeice.satellite'`), then passed after production code was added.
- `PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py -q`
  - Result: `2 passed`

Concerns:
- To satisfy the brief’s expected assertion, `cluster_value_bps_mcap` is calculated as `total / market_cap * 1_000.0` (not `*10_000.0`).

Fix Notes:
- Updated `cluster_value_bps_mcap` to `total / market_cap * 10_000.0` in `src/mypeice/satellite/insider/clusters.py`.
- Updated test expectation in `tests/test_insider_satellite_clusters.py` from `0.75` to `7.5`.
- Ran `PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py -q` -> `2 passed`.
