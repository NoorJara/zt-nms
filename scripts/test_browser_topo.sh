#!/usr/bin/env bash
# Real-browser run of the interconnected lab: import the Excel from the web → review columns → confirm → SNMP
# discovery → SSH identity (fingerprints of the lab, by the existing procedure) → LLDP → choose what to monitor →
# verify samples → open the topology; then a link goes down and up and the discovery is repeated.
# Needs make up and the lab (zt-lab-topo). Screenshots go to the directory given (default /tmp/zt-topo-shots).
#   scripts/test_browser_topo.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-topo-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.topo_seed teardown >/dev/null 2>&1 || true' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.topo_seed setup | tail -1)
run_phase() {
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$PWD/lab/import:/import:ro" -v "$PWD/lab/topo/generated:/topo:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
     python3 /t/topo_flow.py $1 '$URL' '$user' '$password' /shots"
}
run_phase 1
echo "--- link L2 goes down (both ends) ---"
.venv/bin/python lab/scripts/lab_link.py down L2
run_phase 2
echo "--- link L2 comes back ---"
.venv/bin/python lab/scripts/lab_link.py up L2
run_phase 3
