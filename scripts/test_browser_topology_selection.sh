#!/usr/bin/env bash
# Read-only Chromium checks using persisted topology from development and demo.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
work=$(mktemp -d /tmp/zt-topology-readout.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
shots=$(realpath -m -- "${1:-dist/proofs/topology-selection}")
mkdir -p -- "$shots"
for spec in 'zt-api desarrollo' 'zt-operator-demo-demo-api-1 demo'; do
    read -r container label <<<"$spec"
    docker exec -i "$container" python - < tests/browser/topology_readout.py > "$work/$label.log"
    sed -n 's/^VISUAL_SNAPSHOT //p' "$work/$label.log" > "$work/$label.json"
    test -s "$work/$label.json"
done
docker run --rm --pull=never --network host --cap-drop=ALL --security-opt=no-new-privileges \
    --user "$(id -u):$(id -g)" -v "$work:/readout:ro" -v "$PWD/tests/browser:/tests:ro" \
    -v "$shots:/shots" -e "ZTNMS_TOPO_REPRO=${ZTNMS_TOPO_REPRO:-0}" \
    -e "ZTNMS_TOPO_CONTEXT=${ZTNMS_TOPO_CONTEXT:-0}" \
    -e "ZTNMS_TOPO_ROLES=${ZTNMS_TOPO_ROLES:-0}" \
    -e "ZTNMS_TOPO_WIDTHS=${ZTNMS_TOPO_WIDTHS:-1440,1040,390}" \
    mcr.microsoft.com/playwright/python:v1.49.0-noble bash -ec '
        python3 -m pip install -q --no-cache-dir --target /tmp/zt-selection-playwright playwright==1.49.0
        PYTHONPATH=/tmp/zt-selection-playwright python3 -u /tests/topology_selection.py
    '
