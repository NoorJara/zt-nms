#!/usr/bin/env bash
# Real-browser run of the SSH identity by trust on first use against the interconnected lab: individual and bulk
# acceptance, credentials created from the same flow, LLDP following, and a key that changes (the lab regenerates one
# device's key: it restarts zt-lab-topo). Needs make up and the lab. Screenshots: default /tmp/zt-ssh-shots.
#   scripts/test_browser_ssh.sh [shots_dir] [base_url]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="${1:-/tmp/zt-ssh-shots}"
URL="${2:-http://127.0.0.1:8480}"
IMAGE="mcr.microsoft.com/playwright/python:v1.49.0-noble"
WORK="$(mktemp -d)"
mkdir -p "$SHOTS"
trap '.venv/bin/python -m tests.browser.ssh_seed teardown >/dev/null 2>&1 || true; rm -rf -- "$WORK"' EXIT
read -r user password < <(.venv/bin/python -m tests.browser.ssh_seed setup "$WORK" | tail -1)
run_phase() {
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$WORK:/data:ro" -v "$PWD/lab/topo/generated:/topo:ro" -v "$SHOTS:/shots" "$IMAGE" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; \
     python3 /t/ssh_flow.py $1 '$URL' '$user' '$password' /data /shots"
}
run_phase 1
echo "--- the device PE-RAN-LAB2 is replaced: its SSH key changes ---"
docker exec zt-lab-topo rm -f /keys/PE-RAN-LAB2.key
docker restart zt-lab-topo >/dev/null
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' zt-lab-topo)" = "healthy" ] && break
  sleep 3
done
run_phase 2
