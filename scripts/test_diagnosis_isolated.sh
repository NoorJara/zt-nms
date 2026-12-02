#!/usr/bin/env bash
# Stage 1 of the SAFE console (ADR-095) on an ISOLATED copy: its own database (ztnms_iso_diag on zt-db) and
# ONLY a worker container (zt-test-diag-worker): there is no api, no web and no chat, so everything the
# diagnoses do is done by the alarms alone. The development and demo stacks are not touched. Needs `make up`
# and `make lab-up` (zt-lab-console). About 4 minutes (the status check turns the nodes silent by itself).
#   scripts/test_diagnosis_isolated.sh [proof_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="$(realpath -m "${1:-dist/proofs/diagnostico-aislado}")"
IMAGE=zt-nms:diag
DB=ztnms_iso_diag
C=zt-test-diag-worker
WORK="$(mktemp -d)"
mkdir -p "$OUT"

sql() { docker exec zt-db sh -c "psql -U \"\$POSTGRES_USER\" -d postgres -qXAtc \"$1\""; }
sim() { docker exec zt-lab-console sh -c "cat /var/log/zt-lab-cli/$1 2>/dev/null || true"; }
cleanup() {
  docker rm -f "$C" >/dev/null 2>&1 || true
  sql "DROP DATABASE IF EXISTS $DB WITH (FORCE)" || true
  rm -rf -- "$WORK"
}
trap cleanup EXIT
cleanup
mkdir -p "$WORK"

docker build -q -t "$IMAGE" . >/dev/null
sql "CREATE DATABASE $DB"
( umask 077
  {
    echo "ZTNMS_DB_HOST=zt-db"
    echo "ZTNMS_DB_PORT=5432"
    echo "ZTNMS_DB_NAME=$DB"
    echo "ZTNMS_DB_USER=$(docker exec zt-db printenv POSTGRES_USER)"
    echo "ZTNMS_DB_PASSWORD=$(docker exec zt-db printenv POSTGRES_PASSWORD)"
    echo "ZTNMS_SECRET_KEY=$(python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
    echo "ZTNMS_MODULES=about,snmp,discovery,mibdb,cli,topology,validators,poller,alerting"
    echo "ZTNMS_STATUS_CHECK_S=30"
    echo "ZTNMS_CLI_CONNECT_TIMEOUT_S=6"
  } > "$WORK/env" )

docker run --rm --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=migrate "$IMAGE" migrate >/dev/null
docker network connect zt-lab-sim "$(docker create --name "$C" --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=worker --tmpfs /tmp "$IMAGE" run)" >/dev/null
# the seed runs in a throwaway container on both networks, before the worker starts
docker create --name "$C-seed" --network zt-nms --env-file "$WORK/env" -v "$PWD/tests/browser:/t:ro" --entrypoint python "$IMAGE" /t/diag_env.py seed >/dev/null
docker network connect zt-lab-sim "$C-seed"
docker start -a "$C-seed" > "$OUT/seed.json"
docker rm -f "$C-seed" >/dev/null
SIM_BEFORE="$(sim console.log)"
docker start "$C" >/dev/null
echo "worker started with NO api container; waiting for the four alarms and their diagnoses…"

report() {
  docker create --name "$C-report" --network zt-nms --env-file "$WORK/env" -v "$PWD/tests/browser:/t:ro" --entrypoint python "$IMAGE" /t/diag_env.py report >/dev/null
  docker start -a "$C-report"; docker rm -f "$C-report" >/dev/null
}
for _ in $(seq 60); do
  sleep 10
  report > "$OUT/report.json"
  done_n="$(python3 -c "import json;d=json.load(open('$OUT/report.json'));print(sum(1 for r in d['diagnoses'] if r['status'] in ('done','failed')))")"
  [ "$done_n" -ge 4 ] && break
done
echo "diagnoses finished: $done_n"
sleep 100   # at least three more evaluator passes: re-evaluating the same alarms must add nothing
report > "$OUT/report-after.json"
sim console.log | tail -n +"$(( $(printf '%s' "$SIM_BEFORE" | grep -c '' ) + 1 ))" > "$OUT/simulador-console.log"
sim forbidden.log > "$OUT/simulador-forbidden.log"
docker logs "$C" > "$OUT/worker.log" 2>&1
docker ps --format '{{.Names}}' | grep '^zt-test-diag' > "$OUT/contenedores-del-entorno.txt" || true
python3 tests/browser/diag_check.py "$OUT"
