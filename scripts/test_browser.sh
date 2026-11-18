#!/usr/bin/env bash
# Real-browser check (Chromium in the official Playwright image, run with the host network) of the
# node-selection box of Inventario → Nodos against the development stack (make up first).
# Needs the image once: docker pull mcr.microsoft.com/playwright/python:v1.49.0-noble
#   scripts/test_browser.sh [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
URL="${1:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
trap '.venv/bin/python -m tests.browser.seed teardown >/dev/null 2>&1 || true' EXIT
read -r user password site < <(.venv/bin/python -m tests.browser.seed setup | tail -1)
# the image ships Chromium but not the Python package: install the matching one (needs internet).
# node_select.py only previews deletions; pop_select.py deletes the seeded data, so it goes last.
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/node_select.py '$URL' '$user' '$password' '$site' && \
   python3 /t/pop_select.py '$URL' '$user' '$password' '$site'"
