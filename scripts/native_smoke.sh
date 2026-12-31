#!/usr/bin/env bash
# Linux only: open the real window on a virtual display and save a screenshot.
# Usage: scripts/native_smoke.sh OUT.png [binary] [seconds]
set -uo pipefail
cd "$(dirname "$0")/.."
out=${1:-native.png}; bin=${2:-src-tauri/target/debug/localllm-companion}; secs=${3:-10}
export DISPLAY=:99
pgrep -x Xvfb >/dev/null || (setsid Xvfb :99 -screen 0 1300x900x24 >/dev/null 2>&1 &)
sleep 1
export COMPANION_DATA_DIR="${COMPANION_DATA_DIR:-$(mktemp -d)}"
dbus-run-session -- "$bin" >/tmp/native_smoke.log 2>&1 &
sleep "$secs"; import -window root "$out"
pkill -f "^$bin"; sleep 2   # anchored, so it does not match this script
if pgrep -f "companion-sidecar|-m companion" >/dev/null; then echo "FAIL: sidecar still running"; exit 1; fi
echo "ok: sidecar stopped with the window"
