#!/usr/bin/env bash
# ADR-102 on the KEPT correlation environment (port 8497): rebuilds the app, rewires line 2001 of
# the simulator to ANOTHER device (C1-25-YYY) and walks it in Chromium. SYNTHETIC data. The
# simulator keeps that wiring until it is restarted; the repository file is restored at once.
#   scripts/test_console_identity_demo.sh [proof_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="$(realpath -m "${1:-dist/proofs/consola-identidad}")"
ACCESS="$PWD/dist/proofs/correlacion-aislada"
IMAGE=zt-nms:corr W=zt-test-corr-worker A=zt-test-corr-api C=zt-test-corr-console
CONF=lab/diag/corr-telnet/console-lines.conf
BROWSER="mcr.microsoft.com/playwright/python:v1.49.0-noble"
mkdir -p "$OUT/capturas"
WORK="$(mktemp -d)"
cp "$CONF" "$WORK/lines.orig"
trap 'cat "$WORK/lines.orig" > "$CONF"; rm -rf -- "$WORK"' EXIT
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

sed 's/^\(2001 .*\)C1-24-XXX/\1C1-25-YYY/' "$WORK/lines.orig" > "$CONF"
docker restart "$C" >/dev/null
sleep 5
cat "$WORK/lines.orig" > "$CONF"
log() { docker exec "$C" cat /var/log/zt-lab-cli/console.log 2>/dev/null || true; }
log > "$WORK/before.log"
docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$ACCESS:/admin:ro" -v "$OUT:/out" "$BROWSER" bash -c \
  "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; python /t/console_identity_demo.py http://127.0.0.1:8497 /admin/acceso-revision.txt /out/capturas" \
  | tee "$OUT/navegador.txt"
sleep 5
log | tail -n +"$(($(wc -l < "$WORK/before.log") + 1))" > "$OUT/simulador.log"
cat "$OUT/simulador.log"
if grep -q 'login C1-25-YYY' "$OUT/simulador.log" && grep -q 'telnet closed C1-25-YYY' "$OUT/simulador.log" && ! grep -q ' cmd ' "$OUT/simulador.log"; then
  echo "PASS la sesión se cerró antes del primer comando" | tee "$OUT/comandos.txt"
else echo "FAIL revisar el registro del simulador" | tee "$OUT/comandos.txt"; exit 1; fi
