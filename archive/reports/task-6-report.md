Status: DONE

Files changed:
- `scripts/run_insider_satellite.py`
- `tests/test_insider_satellite_runner.py`
- `tests/test_insider_satellite_isolation.py`

Tests run:
- `PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_runner.py tests/test_insider_satellite_isolation.py -q`
  - Result: `2 passed in 0.14s`
- `PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py tests/test_insider_satellite_ledger.py tests/test_insider_satellite_edgar.py tests/test_insider_satellite_forward.py tests/test_insider_satellite_base_rate.py tests/test_insider_satellite_runner.py tests/test_insider_satellite_isolation.py -q`
  - Result: `16 passed in 0.23s`

Concerns:
- None. The runner stays observation-only, writes only under the supplied runtime directory, and the focused insider satellite suite is green.

Task 6 note:
- Insider cluster detection is now fail-closed on universe metadata. `detect_clusters(..., metadata=None)` no longer bypasses the universe filter, and the runner smoke now covers the no-metadata path so real SEC purchases do not surface as events without market-cap/ADV context.

Follow-up fixes:
- Added runner-owned `purchase_ledger.jsonl` and `capture_state.json` under the supplied runtime directory. The runner now merges purchases idempotently, detects against the rolling 30-day store, and blocks `asof` dates earlier than the persisted go-live date before any event or purchase ledger write.
- Cluster timing now keys off the third distinct insider's earliest acceptance timestamp, not the third raw purchase row.
- EDGAR parsing now prefers `acceptanceDatetime` from XML, falls back to submissions JSON acceptance timestamps when available, and otherwise keeps the filing-date visibility fallback. Daily-index failures return `[]`, and malformed individual filings are skipped so one bad row no longer aborts the batch.
