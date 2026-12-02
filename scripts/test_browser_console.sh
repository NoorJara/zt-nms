#!/usr/bin/env bash
# Chromium (1440 px and 390 px) on the SAFE console (ADR-094) against the simulated console server of the lab:
# servers, the node's line and «CPU del nodo X» in the home chat. Needs `make up`, `make lab-up` and the lab
# data (`uv run python lab/scripts/seed_lab_console.py`). Creates one temporary admin and removes it.
#   scripts/test_browser_console.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-console-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.console_seed teardown >/dev/null 2>&1 || true' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.console_seed setup | tail -1)
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/console_flow.py '$URL' '$user' '$password' /shots"
