#!/usr/bin/env bash
# Chromium (1440 px and 390 px) on Stage 1 of the SAFE console (ADR-095) in DEVELOPMENT: the node's page, the
# alarm with its automatic diagnosis and the chat. Needs `make up`, `make lab-up` and the lab data
# (`uv run python lab/scripts/seed_lab_console.py`). Creates one temporary admin and removes it.
#   scripts/test_browser_diagnosis.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-diag-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$SHOTS"
q() { docker exec zt-db sh -c "psql -U \"\$POSTGRES_USER\" -d ztnms -qAtc \"$1\""; }
NODE="$(q "select id from node where display_name = 'C1-24-XXX'")"
alert_of() { q "select a.id from alert a join node n on n.id = a.node_id join node_diagnosis d on d.alert_id = a.id where n.display_name = '$1' and a.dedup_key like 'node:%' order by a.id desc limit 1"; }
trap '.venv/bin/python -m tests.browser.console_seed teardown >/dev/null 2>&1 || true' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.console_seed setup | tail -1)
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
   python3 /t/diag_flow.py '$URL' '$user' '$password' /shots '$NODE' '$(alert_of C1-24-XXX)' '$(alert_of D3-OTRO-EQUIPO)' '$(alert_of D4-SIN-VIAS)'"
