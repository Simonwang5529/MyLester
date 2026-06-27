#!/usr/bin/env bash
# One-click daily refresh of the AI Infra Opportunity Monitor (observation-only).
#
# Chains: opportunity-state snapshot -> decision-journal append -> command-center HTML.
# Touches NOTHING in the API / shadow-live / paper-trade / email path.
# After it runs, open the printed dashboard path and fill the decision journal.
#
# Usage:  bash scripts/refresh_ai_infra_command_center.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH=".:src"
PY=".venv/bin/python"

echo "[1/3] opportunity-state snapshot ..."
"$PY" scripts/build_opportunity_state_snapshot_v0.py >/dev/null

echo "[2/3] decision-journal append (engine view captured; fill your decision yourself) ..."
"$PY" scripts/append_decision_journal_entry.py

echo "[3/3] command-center HTML ..."
DASH="$ROOT/runtime/lester_engine_backtests/ai_infra_command_center/ai_infra_command_center.html"
if [ -f "$DASH" ]; then
  PREV_HASH=$(shasum -a 256 "$DASH" | awk '{print $1}')
else
  PREV_HASH="missing"
fi

# Rebuild output and capture build metadata/signature for this run
BUILD_JSON="$("$PY" scripts/build_ai_infra_command_center.py)"
AFTER_HASH=$(shasum -a 256 "$DASH" | awk '{print $1}')
echo ""
echo "dashboard hash: $PREV_HASH -> $AFTER_HASH"
echo "build output:"
echo "$BUILD_JSON"

echo ""
echo "done. open the command center:"
echo "  $DASH"
echo "then record what you actually decided in:"
echo "  $ROOT/runtime/lester_engine_backtests/decision_journal/decision_journal.md"
