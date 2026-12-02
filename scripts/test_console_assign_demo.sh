#!/usr/bin/env bash
# ADR-100 on the KEPT correlation environment (port 8497): rebuilds api and worker from the working
# tree (the console simulator keeps running and keeps its log) and walks the add form and the sheet in
# Chromium, counting the console sessions the simulator saw meanwhile. SYNTHETIC data. One run only:
# it creates a node.
#   scripts/test_console_assign_demo.sh [proof_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="$(realpath -m "${1:-dist/proofs/consola-asignacion}")"
ACCESS="$PWD/dist/proofs/correlacion-aislada"
IMAGE=zt-nms:corr W=zt-test-corr-worker A=zt-test-corr-api C=zt-test-corr-console
BROWSER="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$OUT/capturas"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT
( umask 077; docker inspect "$W" --format '{{range .Config.Env}}{{println .}}{{end}}' | grep '^ZTNMS_' | grep -v '^ZTNMS_ROLE=' > "$WORK/env" )

docker build -q -t "$IMAGE" . >/dev/null
docker rm -f "$W" "$A" >/dev/null
for pair in "$W:worker:" "$A:api:-p 8497:8480"; do
  IFS=: read -r name role publish_a publish_b <<<"$pair"
  publish="${publish_a}${publish_b:+:$publish_b}"
  # shellcheck disable=SC2086
  docker create --name "$name" --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE="$role" $publish --tmpfs /tmp "$IMAGE" run >/dev/null
  docker network connect zt-lab-sim "$name"
  docker start "$name" >/dev/null
done
for _ in $(seq 40); do curl -fsS -o /dev/null http://127.0.0.1:8497/login && break; sleep 2; done

log() { docker exec "$C" cat /var/log/zt-lab-cli/console.log 2>/dev/null || true; }
log > "$OUT/consola-antes.log"
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$ACCESS:/admin:ro" -v "$OUT:/out" "$BROWSER" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; python /t/console_assign_flow.py http://127.0.0.1:8497 /admin/acceso-revision.txt /out/capturas" \
  | tee "$OUT/navegador.txt"
sleep 30  # anything queued by a save would have run by now
log > "$OUT/consola-despues.log"
echo "Líneas del registro del simulador: antes $(wc -l < "$OUT/consola-antes.log"), después $(wc -l < "$OUT/consola-despues.log")" | tee "$OUT/sesiones.txt"
if cmp -s "$OUT/consola-antes.log" "$OUT/consola-despues.log"; then echo "PASS cero sesiones de consola al guardar e importar" | tee -a "$OUT/sesiones.txt"
else echo "FAIL el simulador registró actividad" | tee -a "$OUT/sesiones.txt"; exit 1; fi
docker logs "$W" > "$OUT/worker.log" 2>&1
docker logs "$A" > "$OUT/api.log" 2>&1
