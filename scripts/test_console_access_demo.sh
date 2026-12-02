#!/usr/bin/env bash
# ADR-098/099 on the KEPT correlation environment (KEEP=1 scripts/test_correlation_isolated.sh, port 8497):
# upgrades it in place (its alarms and old reports stay), then walks the SAFE access of C1-24-XXX by
# Telnet: missing identity or credential, wrongly cabled line, rejected credential, two simultaneous
# requests, cancellations with a slow closing, and the valid case with two episodes of a port, and
# looks at the alarm as a reader and as an administrator in Chromium. SYNTHETIC data.
#   scripts/test_console_access_demo.sh [proof_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
BASE_DIR="$PWD/dist/proofs/correlacion-aislada"
OUT="$(realpath -m "${1:-dist/proofs/consola-acceso}")"
IMAGE=zt-nms:corr W=zt-test-corr-worker A=zt-test-corr-api S=zt-test-corr-seed C=zt-test-corr-console
BROWSER="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$OUT/capturas"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"; docker rm -f "$S" >/dev/null 2>&1 || true' EXIT
( umask 077
  docker inspect "$W" --format '{{range .Config.Env}}{{println .}}{{end}}' | grep '^ZTNMS_' | grep -v '^ZTNMS_ROLE=\|^ZTNMS_MODULES=' > "$WORK/env"
  echo "ZTNMS_MODULES=about,snmp,discovery,mibdb,cli,topology,datasources,validators,poller,alerting,ai" >> "$WORK/env"
  echo "READER_PASSWORD=Zt-$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')" >> "$WORK/env"
  printf 'usuario: lector\ncontraseña: %s\n' "$(sed -n 's/^READER_PASSWORD=//p' "$WORK/env")" > "$OUT/acceso-lector.txt" )

docker build -q -t "$IMAGE" . >/dev/null
docker rm -f "$W" "$A" "$C" >/dev/null 2>&1 || true
docker run --rm --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=migrate "$IMAGE" migrate >/dev/null
docker run -d --name "$C" --network zt-lab-sim --ip 172.31.10.140 --sysctl net.ipv4.icmp_echo_ignore_all=1 \
  --tmpfs /keys --tmpfs /var/log/zt-lab-cli -e CONSOLE_MGMT_CONF=/nonexistent -e CMD_DELAY_S=3 \
  -v "$PWD/lab/diag/corr-telnet/console-lines.conf:/etc/zt-lab/console-lines.conf:ro" \
  -v "$PWD/lab/cli-sim/console-devices.conf:/etc/zt-lab/console-devices.conf:ro" \
  -v "$PWD/lab/cli-sim/fake_console.py:/opt/zt-lab/fake_console.py:ro" \
  -v "$PWD/lab/cli-sim/outputs:/outputs:ro" -v "$PWD/tests/browser/corr_console.py:/corr_console.py:ro" \
  --entrypoint python zt-lab/cli-sim:1.0.0 /corr_console.py >/dev/null
for _ in $(seq 20); do docker exec "$C" test -f /tmp/zt-lab-console.ready && break; sleep 1; done
docker create --name "$W" --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=worker --tmpfs /tmp "$IMAGE" run >/dev/null
docker network connect zt-lab-sim "$W"
docker start "$W" >/dev/null
docker create --name "$A" --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=api -p 8497:8480 --tmpfs /tmp "$IMAGE" run >/dev/null
docker network connect zt-lab-sim "$A"
docker start "$A" >/dev/null
for _ in $(seq 40); do curl -fsS -o /dev/null http://127.0.0.1:8497/login && break; sleep 2; done

run_py() {
  docker create --name "$S" --network zt-nms --env-file "$WORK/env" -v "$PWD/tests/browser:/t:ro" --entrypoint python "$IMAGE" /t/corr_telnet_env.py "$@" >/dev/null
  docker network connect zt-lab-sim "$S"
  docker start -a "$S"
  docker rm -f "$S" >/dev/null
}
run_py access > "$OUT/preparacion.json"
{ echo "set -euo pipefail"; declare -p S IMAGE WORK; declare -f run_py; echo 'run_py "$@"'; } > "$WORK/env.sh"
.venv/bin/python tests/browser/corr_access_check.py "$OUT" http://127.0.0.1:8497 "$BASE_DIR/acceso-revision.txt" "$C" \
  "bash '$WORK/env.sh' __CMD__" | tee "$OUT/resultado.txt"
ALERT="$(sed -n 's/^ALERT //p' "$OUT/resultado.txt")"
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$BASE_DIR:/admin:ro" -v "$OUT:/out" "$BROWSER" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; python /t/corr_access_browser.py http://127.0.0.1:8497 /admin/acceso-revision.txt /out/acceso-lector.txt $ALERT /out/capturas" \
  | tee "$OUT/navegador.txt"
docker logs "$W" --since 15m > "$OUT/worker.log" 2>&1
docker logs "$A" --since 15m > "$OUT/api.log" 2>&1
