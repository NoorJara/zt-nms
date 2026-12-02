#!/usr/bin/env bash
# On a KEPT correlation environment (KEEP=1 scripts/test_correlation_isolated.sh): C1-24-XXX's SAFE console
# becomes Telnet on TCP 2001 of its own console server, the open alarm is closed by hand (its history
# stays) and the new episode is checked. The shared zt-lab-console is not touched. SYNTHETIC lab data.
#   scripts/test_correlation_telnet.sh [proof_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
BASE_DIR="$PWD/dist/proofs/correlacion-aislada"
OUT="$(realpath -m "${1:-dist/proofs/correlacion-telnet}")"
IMAGE=zt-nms:corr W=zt-test-corr-worker A=zt-test-corr-api G=zt-test-corr-neo4j S=zt-test-corr-seed C=zt-test-corr-console
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"; docker rm -f "$S" >/dev/null 2>&1 || true' EXIT
( umask 077; docker inspect "$W" --format '{{range .Config.Env}}{{println .}}{{end}}' | grep '^ZTNMS_' | grep -v '^ZTNMS_ROLE=' > "$WORK/env" )
run_py() {
  docker create --name "$S" --network zt-nms --env-file "$WORK/env" -v "$PWD/tests/browser:/t:ro" --entrypoint python "$IMAGE" /t/corr_telnet_env.py "$1" >/dev/null
  docker network connect zt-lab-sim "$S"
  docker start -a "$S"
  docker rm -f "$S" >/dev/null
}

docker rm -f "$C" >/dev/null 2>&1 || true
docker run -d --name "$C" --network zt-lab-sim --ip 172.31.10.140 --sysctl net.ipv4.icmp_echo_ignore_all=1 \
  --tmpfs /keys --tmpfs /var/log/zt-lab-cli -e CONSOLE_MGMT_CONF=/nonexistent \
  -v "$PWD/lab/diag/corr-telnet/console-lines.conf:/etc/zt-lab/console-lines.conf:ro" \
  -v "$PWD/lab/cli-sim/console-devices.conf:/etc/zt-lab/console-devices.conf:ro" \
  -v "$PWD/lab/cli-sim/outputs:/outputs:ro" -v "$PWD/tests/browser/corr_console.py:/corr_console.py:ro" \
  --entrypoint python zt-lab/cli-sim:1.0.0 /corr_console.py >/dev/null
for _ in $(seq 20); do docker exec "$C" test -f /tmp/zt-lab-console.ready && break; sleep 1; done
# the map: the new console server hangs from the aggregator like the other one
echo "MATCH (a:Host {name: 'zd-agg1'}) MERGE (t:Host {name: 'zd-term2'}) ON CREATE SET t.ip = '172.31.10.140', t.marca = 'HUAWEI', t.ficticio = true MERGE (a)-[:TOPOLOGY_LINK {link_types: ['FO'], source_ports: ['GigabitEthernet0/9/9'], target_ports: ['eth0'], source: 'sintetico'}]->(t);" \
  | docker exec -i "$G" cypher-shell -u neo4j -p zt-test-corr-pw
run_py point | tee "$OUT/ficha.json"
run_py observe | tee "$OUT/observacion.json"
.venv/bin/python tests/browser/corr_telnet_check.py "$OUT" http://127.0.0.1:8497 "$BASE_DIR/acceso-revision.txt" "$C" | tee "$OUT/resultado.txt"
docker logs "$W" --since 10m > "$OUT/worker.log" 2>&1
