#!/usr/bin/env bash
# Real-browser run of the coordinates update of Importar nodos (Excel → columns → preview
# → confirm) against the development stack with synthetic nodes (make up first).
# Screenshots go to the directory given (default /tmp/zt-coords-shots).
#   scripts/test_browser_coords.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-coords-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
WORK="$(mktemp -d)"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.coords_seed teardown >/dev/null 2>&1 || true; rm -rf -- "$WORK"' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.coords_seed setup "$WORK" | tail -1)
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$WORK:/data:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/coords_flow.py '$URL' '$user' '$password' /data/coordenadas.xlsx /shots"
