#!/usr/bin/env bash
# Real-browser run of the OID probe from «Ver brechas» (import → discovery → brechas → probar OID → revisar → activar → verificar
# → escanear → elegir qué monitorear) against the development stack and the lab nodes (make up and
# make lab-up first). Screenshots go to the directory given (default /tmp/zt-oid-shots).
#   scripts/test_browser_excel.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-oid-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
WORK="$(mktemp -d)"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.oid_seed teardown >/dev/null 2>&1 || true; rm -rf -- "$WORK"' EXIT
read -r user password cred < <(.venv/bin/python -m tests.browser.oid_seed setup "$WORK" | tail -1)
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$WORK:/data:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/oid_flow.py '$URL' '$user' '$password' '$cred' /data/inventario.xlsx /shots"
