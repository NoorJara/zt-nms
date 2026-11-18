#!/usr/bin/env bash
# Real-browser run of «Actualizar nodos existentes» (second operation of Importar nodos): names,
# coordinates of a shared site, an editable parameter and a file that combines several fields, with
# empty cells, conflicts, cancelling and repeating the confirmation; then a database check that the
# nodes are the same rows with their history and monitoring. Synthetic nodes: make up first.
#   scripts/test_browser_update.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-update-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
WORK="$(mktemp -d)"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.update_seed teardown >/dev/null 2>&1 || true; rm -rf -- "$WORK"' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.update_seed setup "$WORK" | tail -1)
run_phase() {
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$WORK:/data:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
     python3 /t/update_flow.py $1 '$URL' '$user' '$password' /data /shots"
}
run_phase 1
echo "--- somebody else changes a value the combined preview was going to change ---"
.venv/bin/python -m tests.browser.update_stale 2>&1 | grep -v -i "deprec\|from starlette"
run_phase 2
echo "--- the database: same nodes, history and monitoring ---"
.venv/bin/python -m tests.browser.update_check "$WORK/ids.json" 2>&1 | grep -v -i "deprec\|from starlette"
