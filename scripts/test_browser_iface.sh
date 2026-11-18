#!/usr/bin/env bash
# Real-browser run of the interface selection in «Elegir qué monitorear» (UP, description include /
# exclude, review list, activation, repeat, saved policy) and of an interface that falls after being
# activated, against the development stack and the lab nodes (make up and make lab-up first).
#   scripts/test_browser_iface.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-iface-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
WORK="$(mktemp -d)"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.iface_seed teardown >/dev/null 2>&1 || true; rm -rf -- "$WORK"' EXIT
read -r user password cred < <(.venv/bin/python -m tests.browser.iface_seed setup "$WORK" | tail -1)
run_phase() {
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$WORK:/data:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
     python3 /t/iface_flow.py $1 '$URL' '$user' '$password' '$cred' /data/inventario.xlsx /shots"
}
run_phase 1
echo "--- an activated interface falls (its flag and its next sample) and the evaluator runs ---"
.venv/bin/python -m tests.browser.iface_fall 2>&1 | grep -v -i "deprec\|from starlette"
run_phase 2
