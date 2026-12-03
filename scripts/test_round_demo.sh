#!/usr/bin/env bash
# ADR-103 on the KEPT correlation environment (port 8497): rebuilds the app, starts a console
# simulator of its OWN with data of this run only and walks the operator's paths in Chromium.
# SYNTHETIC data; previous demos are not touched.
#   scripts/test_round_demo.sh [proof_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="$(realpath -m "${1:-dist/proofs/ronda-103/demo}")"
ACCESS="$PWD/dist/proofs/correlacion-aislada"
IMAGE=zt-nms:corr W=zt-test-corr-worker A=zt-test-corr-api C=zt-test-corr-demo-console
BROWSER="mcr.microsoft.com/playwright/python:v1.49.0-noble"
RUN="$(date -u +%d%H%M%S)"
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

# The devices of this run. User and password are those of the lab device the stored credential
# «corr-equipo» belongs to; they are copied file to file and never printed.
LONG="L${RUN}$(printf 'x%.0s' $(seq 244))"   # 253 characters
awk -v run="$RUN" -v long="$LONG" '$3=="C1-24-XXX" && !done {
  split("OK-" run " OTRO-" run " MAL-" run " " long "B", names, " ")
  for (i = 1; i <= 4; i++) print "198.18.250." i, $2, names[i], $4, $5
  done = 1 }' lab/cli-sim/console-devices.conf > "$WORK/devices.conf"
printf '%s\n' "2001 telnet OTRO-$RUN" "2002 telnet OK-$RUN" "2004 telnet MAL-$RUN" "2005 telnet ${LONG}B" \
  "2101 telnet OK-$RUN" "2102 telnet OK-$RUN" "2103 telnet OK-$RUN" > "$WORK/lines.conf"
# kept with the proof (lab credentials of the simulator, mode 600) while the container runs
CONF="$OUT/sim-conf"
mkdir -p "$CONF"
install -m 600 "$WORK/devices.conf" "$CONF/devices.conf"
install -m 644 "$WORK/lines.conf" "$CONF/lines.conf"
if docker ps -a --format '{{.Names}}' | grep -qx "$C"; then docker rm -f "$C" >/dev/null; fi
docker create --name "$C" --network zt-lab-sim --network-alias "zt-alta-$RUN" --network-alias "zt-imp-$RUN" \
  --network-alias "zt-diag-$RUN" -e CONSOLE_MGMT_CONF=/nonexistent \
  -v "$PWD/tests/browser/corr_console.py:/corr_console.py:ro" -v "$PWD/lab/cli-sim/outputs:/outputs:ro" \
  -v "$PWD/lab/cli-sim/fake_console.py:/opt/zt-lab/fake_console.py:ro" \
  -v "$CONF/devices.conf:/etc/zt-lab/console-devices.conf:ro" -v "$CONF/lines.conf:/etc/zt-lab/console-lines.conf:ro" \
  --entrypoint python zt-lab/cli-sim:1.0.0 /corr_console.py >/dev/null
docker start "$C" >/dev/null
sleep 4

# every destination that saving touches (2001-2005, 2101-2103) is listened to; a log that cannot be
# read is a failure, an absent one means nothing ever connected
log() { docker exec "$C" sh -c 'if [ -e /var/log/zt-lab-cli/console.log ]; then cat /var/log/zt-lab-cli/console.log; fi'; }
browser() {
  docker run --rm --network host -v "$PWD/tests/browser:/t:ro" -v "$ACCESS:/admin:ro" -v "$OUT:/out" "$BROWSER" bash -c \
    "pip install -q --break-system-packages playwright==1.49.0 2>&1 | tail -1; python /t/round_demo.py $1 http://127.0.0.1:8497 /admin/acceso-revision.txt /out/capturas $RUN" \
    | tee -a "$OUT/navegador.txt"
}
: > "$OUT/navegador.txt"
browser save
log > "$OUT/simulador-al-guardar.log"
if [ -s "$OUT/simulador-al-guardar.log" ]; then echo "FAIL guardar o importar abrió sesiones" | tee -a "$OUT/navegador.txt"; exit 1; fi
echo "PASS guardar, importar y actualizar: cero sesiones" | tee -a "$OUT/navegador.txt"

docker run --rm --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=api -v "$PWD/tests/browser:/t:ro" \
  --entrypoint python "$IMAGE" /t/round_demo_env.py "$RUN" | tee -a "$OUT/navegador.txt"
browser diagnose
sleep 5
log > "$OUT/simulador.log"

# One connection, told by its session id: login, prompt, no command (the wrong one) and closed.
python3 - "$OUT/simulador.log" "$RUN" <<'PY' | tee "$OUT/sesiones.txt"
import re, sys
lines, run = open(sys.argv[1]).read().splitlines(), sys.argv[2]
sessions = {}
for line in lines:
    found = re.search(r" session=(\S+)$", line)
    if found:
        sessions.setdefault(found.group(1), []).append(line[: found.start()])
failed = False
for device, wants_commands in ((f"OTRO-{run}", False), (f"OK-{run}", True), (f"MAL-{run}", True)):
    mine = [(sid, ev) for sid, ev in sessions.items() if any(f"login {device}" in e for e in ev)]
    ok = bool(mine)
    for sid, ev in mine:
        text = "\n".join(ev)
        commands = sum(" cmd " in e for e in ev)
        ok &= "prompt-sent" in text and f"closed {device}" in text and bool(commands) == wants_commands
        print(f"sesión {sid} {device}: login, prompt, {commands} comandos, cierre={f'closed {device}' in text}")
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'} {device}: {'con' if wants_commands else 'sin'} comandos y cerrada")
sys.exit(1 if failed else 0)
PY
echo "RUN $RUN"
