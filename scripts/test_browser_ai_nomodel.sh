#!/usr/bin/env bash
# Chromium (1440 px and 390 px) on the assistant when the model is unusable. Starts two throwaway APIs
# on the development database (the stack on :8480 stays untouched): one with no model configured and
# one whose model does not answer.   scripts/test_browser_ai_nomodel.sh [shots_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-ai-shots}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
MODULES="about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting,ai"
mkdir -p "$SHOTS"
PIDS=""; KEEP_PID=""
cleanup() {
  [ -n "$KEEP_PID" ] && kill "$KEEP_PID" 2>/dev/null || true
  for p in $PIDS; do kill "$p" 2>/dev/null || true; done
  .venv/bin/python -m tests.browser.ai_seed teardown >/dev/null 2>&1 || true
}
trap cleanup EXIT
read -r user password < <(.venv/bin/python -m tests.browser.ai_seed setup | tail -1)
start() {  # port, then KEY=VALUE settings
  local port="$1"; shift
  env ZTNMS_MODULES="$MODULES" ZTNMS_WEB_BIND=127.0.0.1 ZTNMS_WEB_PORT="$port" "$@" \
    .venv/bin/python -m ztnms run --role api >"$SHOTS/api-$port.log" 2>&1 &
  PIDS="$PIDS $!"
  for _ in $(seq 1 40); do curl -fs "http://127.0.0.1:$port/login" >/dev/null && return; sleep 0.5; done
  echo "API on $port did not start" >&2; exit 1
}
start 8498 ZTNMS_AI_ENABLED=false
start 8499 ZTNMS_AI_ENABLED=true ZTNMS_AI_BACKEND=ollama ZTNMS_AI_OLLAMA_URL=http://127.0.0.1:1 \
  ZTNMS_AI_MODEL=llama3.1:8b ZTNMS_AI_TIMEOUT_S=5
( while true; do .venv/bin/python -m tests.browser.ai_seed refresh >/dev/null 2>&1; sleep 1; done ) &
KEEP_PID=$!
for case in "8498 unconfigured" "8499 unreachable"; do
  set -- $case
  for view in escritorio movil; do
    docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$PWD/$SHOTS:/shots" "$IMAGE" bash -c \
      "pip install -q --break-system-packages playwright==1.49.0 >/dev/null 2>&1; \
       python3 /t/ai_nomodel_flow.py 'http://127.0.0.1:$1' '$user' '$password' /shots $view $2" \
      | grep -E "^(PASS|FAIL)|Error|BROWSER" || true
  done
done
