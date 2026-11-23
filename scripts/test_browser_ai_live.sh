#!/usr/bin/env bash
# Chromium (1440 px and 390 px) against a deployed instance. The caller supplies the account.
#   scripts/test_browser_ai_live.sh <base_url> <user> <password> <shots_dir> <tag> [with_doc]
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="$1"; USER_="$2"; PASS_="$3"; SHOTS="$4"; TAG="$5"; DOC="${6:-0}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$SHOTS"
for view in escritorio movil; do
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
     python3 /t/ai_live_flow.py '$BASE' '$USER_' '$PASS_' /shots '$TAG' $view $DOC" \
    | grep -E "^(PASS|FAIL)" || true
done
