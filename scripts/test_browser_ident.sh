#!/usr/bin/env bash
# Real-browser run of the node identification and table layout (Inventario → Nodos, Alertas, Eventos, Inicio)
# at 1165 px, a wide desktop and a phone, with long synthetic names, models and versions. Make up first.
#   scripts/test_browser_ident.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-ident-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
WORK="$(mktemp -d)"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.ident_seed teardown >/dev/null 2>&1 || true; rm -rf -- "$WORK"' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.ident_seed setup "$WORK" | tail -1)
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$WORK:/data:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/ident_flow.py '$URL' '$user' '$password' /data /shots"
