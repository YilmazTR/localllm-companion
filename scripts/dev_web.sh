#!/usr/bin/env bash
# Run the UI in a normal browser against a local sidecar. Development only.
set -euo pipefail
cd "$(dirname "$0")/.."
export COMPANION_PORT="${COMPANION_PORT:-8765}"
COMPANION_TOKEN="${COMPANION_TOKEN:-$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')}"
export COMPANION_TOKEN
PYTHONPATH=sidecar "${PYTHON:-.venv/bin/python}" -m companion &
pid=$!
trap 'kill $pid 2>/dev/null || true' EXIT
VITE_SIDECAR_URL="http://127.0.0.1:$COMPANION_PORT" VITE_SIDECAR_TOKEN="$COMPANION_TOKEN" npm run dev
