#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERVER_DIR="$ROOT/apps/server"
WEB_DIR="$ROOT/apps/web"

PYTHON_BIN="${INTERP_PYTHON:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  if command -v python3.12 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3.12)"
  elif command -v python3.13 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3.13)"
  elif command -v python3.11 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3.11)"
  else
    echo "Need Python 3.11–3.13 for WhisperLiveKit (found: $(python3 --version 2>/dev/null || true))" >&2
    exit 1
  fi
fi

if [[ ! -d "$SERVER_DIR/.venv" ]]; then
  "$PYTHON_BIN" -m venv "$SERVER_DIR/.venv"
  "$SERVER_DIR/.venv/bin/pip" install -U pip setuptools wheel
  "$SERVER_DIR/.venv/bin/pip" install -e "$SERVER_DIR"
fi

if [[ ! -d "$WEB_DIR/node_modules" ]]; then
  (cd "$WEB_DIR" && npm install)
fi

cleanup() {
  jobs -p | xargs -r kill 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting interpreting server on http://127.0.0.1:18787"
(
  cd "$SERVER_DIR"
  # shellcheck disable=SC1091
  source .venv/bin/activate
  exec uvicorn app.main:app --host 127.0.0.1 --port 18787
) &

echo "Starting web UI on http://127.0.0.1:5173"
(
  cd "$WEB_DIR"
  exec npm run dev -- --host 127.0.0.1 --port 5173
) &

wait
