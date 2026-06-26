# Artifacts

This folder holds unreferenced or ad hoc generated outputs that were moved out of the repository root to keep the workspace easier to scan.

## Layout

- `artifacts/replays/` - replay-style JSON outputs
- `artifacts/reports/` - report and audit documents
- `artifacts/tables/` - CSV tables and other tabular outputs
- `artifacts/manifests/` - manifest files that describe a run set
- `artifacts/analysis/` - standalone analysis outputs that do not fit the other buckets

Tracked root-level outputs that are still referenced by scripts, tests, or docs were left in place so existing paths keep working.
