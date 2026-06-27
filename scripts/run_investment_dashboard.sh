#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

dotenv_value() {
  local key="$1"
  local env_file="${2:-$ROOT_DIR/.env}"
  [[ -f "$env_file" ]] || return 0
  python3 - "$key" "$env_file" <<'PY'
import sys
from pathlib import Path

key = sys.argv[1]
env_file = Path(sys.argv[2])
for raw_line in env_file.read_text().splitlines():
    line = raw_line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    current_key, value = line.split("=", 1)
    if current_key.strip() == key:
        print(value.strip().strip('"').strip("'"))
        break
PY
}

if [[ ! -x ".venv/bin/python" ]]; then
  python3 -m venv .venv
fi

PYTHON="$ROOT_DIR/.venv/bin/python"
"$PYTHON" -m pip install -e '.[dev]' >/dev/null

export MYPEICE_INVESTMENT_DB="${MYPEICE_INVESTMENT_DB:-$HOME/.mypeice/investment_agent.sqlite3}"

UVICORN_ARGS=(mypeice.api.main:app --host 127.0.0.1 --port 8000)
DASHBOARD_URL="http://127.0.0.1:8000/"
SCHWAB_CALLBACK_URL_VALUE="${SCHWAB_ACCOUNT_CALLBACK_URL:-${SCHWAB_MARKET_DATA_CALLBACK_URL:-${SCHWAB_CALLBACK_URL:-$(dotenv_value SCHWAB_ACCOUNT_CALLBACK_URL)}}}"
if [[ -z "$SCHWAB_CALLBACK_URL_VALUE" ]]; then
  SCHWAB_CALLBACK_URL_VALUE="${SCHWAB_CALLBACK_URL:-$(dotenv_value SCHWAB_CALLBACK_URL)}"
fi

if [[ "$SCHWAB_CALLBACK_URL_VALUE" == https://127.0.0.1:* ]]; then
  CERT_DIR="$ROOT_DIR/.local/certs"
  CERT_FILE="$CERT_DIR/127.0.0.1.pem"
  KEY_FILE="$CERT_DIR/127.0.0.1-key.pem"
  mkdir -p "$CERT_DIR"
  if [[ ! -f "$CERT_FILE" || ! -f "$KEY_FILE" ]]; then
    openssl req -x509 -nodes -newkey rsa:2048 \
      -keyout "$KEY_FILE" \
      -out "$CERT_FILE" \
      -days 3650 \
      -subj "/CN=127.0.0.1" \
      -addext "subjectAltName=IP:127.0.0.1,DNS:localhost" >/dev/null 2>&1
  fi
  UVICORN_ARGS+=(--ssl-keyfile "$KEY_FILE" --ssl-certfile "$CERT_FILE")
  DASHBOARD_URL="https://127.0.0.1:8000/"
fi

echo "Dashboard: $DASHBOARD_URL"
echo "Database:  $MYPEICE_INVESTMENT_DB"
echo "Config:    $ROOT_DIR/.env"
exec "$ROOT_DIR/.venv/bin/uvicorn" "${UVICORN_ARGS[@]}"
