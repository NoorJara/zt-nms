#!/usr/bin/env bash
# Real-browser run of the operational assistant (desktop and mobile Chromium). Starts a throwaway
# API on 127.0.0.1:${AI_PORT:-8497} with the module `ai` on top of the development database, so
# the dev .env and the stack on :8480 stay untouched. Screenshots go to the directory given.
#   scripts/test_browser_ai.sh [shots_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-ai-shots}"
PORT="${AI_PORT:-8497}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
MODULES="about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting,ai"
mkdir -p "$SHOTS"
API_PID=""
KEEP_PID=""
cleanup() {
  [ -n "$KEEP_PID" ] && kill "$KEEP_PID" 2>/dev/null || true
  [ -n "$API_PID" ] && kill "$API_PID" 2>/dev/null || true
  .venv/bin/python -m tests.browser.ai_seed teardown >/dev/null 2>&1 || true
}
trap cleanup EXIT
read -r user password < <(.venv/bin/python -m tests.browser.ai_seed setup | tail -1)
ZTNMS_MODULES="$MODULES" ZTNMS_WEB_BIND=127.0.0.1 ZTNMS_WEB_PORT="$PORT" \
  .venv/bin/python -m ztnms run --role api >"$SHOTS/api.log" 2>&1 &
API_PID=$!
for _ in $(seq 1 40); do curl -fs "http://127.0.0.1:$PORT/login" >/dev/null && break; sleep 0.5; done
# the stack's status check marks the unreachable fixture node down: keep its readings fresh
( while true; do .venv/bin/python -m tests.browser.ai_seed refresh >/dev/null 2>&1; sleep 1; done ) &
KEEP_PID=$!
for view in escritorio movil; do
  .venv/bin/python -m tests.browser.ai_seed refresh
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
     python3 /t/ai_flow.py 'http://127.0.0.1:$PORT' '$user' '$password' /shots $view"
done
