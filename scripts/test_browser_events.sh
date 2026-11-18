#!/usr/bin/env bash
# Real-browser run of «Últimos eventos» and the events screens against the development stack
# (make up first). Screenshots go to the directory given (default /tmp/zt-events-shots).
#   scripts/test_browser_events.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-events-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.events_seed teardown >/dev/null 2>&1 || true' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.events_seed setup | tail -1)
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/events_flow.py '$URL' '$user' '$password' /shots"
