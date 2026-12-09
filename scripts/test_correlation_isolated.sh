#!/usr/bin/env bash
# Transport correlation of a diagnosis (ADR-097) on an ISOLATED copy with SYNTHETIC data: its own database
# (ztnms_iso_corr on zt-db), a throwaway Neo4j (zt-test-corr-neo4j), a worker and a web. The development and
# demo stacks and the lab graph are not touched. Needs `make up` and `make lab-up`. About 6 minutes.
#   scripts/test_correlation_isolated.sh [proof_dir]        # removes everything at the end
#   KEEP=1 scripts/test_correlation_isolated.sh             # leaves web (port 8497), worker and graph running
#   scripts/test_correlation_isolated.sh --down             # removes a kept environment
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE=zt-nms:corr
DB=ztnms_iso_corr
PORT=8497
W=zt-test-corr-worker A=zt-test-corr-api G=zt-test-corr-neo4j S=zt-test-corr-seed
sql() { docker exec zt-db sh -c "psql -U \"\$POSTGRES_USER\" -d postgres -qXAtc \"$1\""; }
cleanup() {
  docker rm -f -v "$W" "$A" "$G" "$S" zt-test-corr-console >/dev/null 2>&1 || true
  sql "DROP DATABASE IF EXISTS $DB WITH (FORCE)" || true
}
if [ "${1:-}" = "--down" ]; then cleanup; exit 0; fi
OUT="$(realpath -m "${1:-dist/proofs/correlacion-aislada}")"
WORK="$(mktemp -d)"
mkdir -p "$OUT"
finish() { rm -rf -- "$WORK"; [ "${KEEP:-}" = 1 ] || cleanup; }
trap finish EXIT
cleanup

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
    echo "ZTNMS_MODULES=about,snmp,discovery,mibdb,cli,topology,datasources,validators,poller,alerting"
    echo "ZTNMS_ENV=dev"
    echo "ZTNMS_STATUS_CHECK_S=30"
    echo "ZTNMS_CLI_CONNECT_TIMEOUT_S=6"
  } > "$WORK/env" )

# plain bolt is only accepted for a numeric address (a name could be pointed elsewhere)
GRAPH_IP=""
graph_ip() { docker inspect -f '{{ (index .NetworkSettings.Networks "zt-nms").IPAddress }}' "$G"; }

run_py() {  # run_py <command>: a throwaway container on both networks
  docker create --name "$S" --network zt-nms --env-file "$WORK/env" -e ZT_CORR_GRAPH_IP="$GRAPH_IP" -v "$PWD/tests/browser:/t:ro" --entrypoint python "$IMAGE" /t/corr_env.py "$1" >/dev/null
  docker network connect zt-lab-sim "$S"
  docker start -a "$S"
  docker rm -f "$S" >/dev/null
}

docker run -d --name "$G" --network zt-nms -e NEO4J_AUTH=neo4j/zt-test-corr-pw \
  -e NEO4J_server_memory_heap_initial__size=256m -e NEO4J_server_memory_heap_max__size=384m \
  -e NEO4J_server_memory_pagecache_size=64m neo4j:2026.07-community >/dev/null
for _ in $(seq 40); do docker exec "$G" cypher-shell -u neo4j -p zt-test-corr-pw 'RETURN 1' >/dev/null 2>&1 && break; sleep 3; done
GRAPH_IP="$(graph_ip)"
run_py graph > "$OUT/grafo.cypher"
docker exec -i "$G" cypher-shell -u neo4j -p zt-test-corr-pw < "$OUT/grafo.cypher"

docker run --rm --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=migrate "$IMAGE" migrate >/dev/null
run_py seed > "$OUT/seed.json"
docker create --name "$W" --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=worker --tmpfs /tmp "$IMAGE" run >/dev/null
docker network connect zt-lab-sim "$W"
docker start "$W" >/dev/null
docker run -d --name "$A" --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=api -p "$PORT:8480" --tmpfs /tmp "$IMAGE" run >/dev/null
PASSWORD="$(python3 -c 'import secrets; print("Zt-" + secrets.token_urlsafe(18))')"
printf '%s\n' "$PASSWORD" | docker run --rm -i --network zt-nms --env-file "$WORK/env" -e ZTNMS_ROLE=migrate "$IMAGE" create-admin --username revisor --password-stdin >/dev/null
sql_iso() { docker exec zt-db sh -c "psql -U \"\$POSTGRES_USER\" -d $DB -qXAtc \"$1\""; }
sql_iso "update app_user set must_change_password = false where username = 'revisor'"
( umask 077; printf 'usuario: revisor\ncontraseña: %s\n' "$PASSWORD" > "$OUT/acceso-revision.txt" )

echo "waiting for the four alarms, their diagnoses and reports…"
settled=0 last=""
for _ in $(seq 60); do
  sleep 10
  run_py report > "$OUT/report.json"
  now="$(python3 -c "import json;d=json.load(open('$OUT/report.json'));print(len(d), sum(1 for r in d.values() if r['report']), sorted((k, (r['report'] or {}).get('signature')) for k, r in d.items()))")"
  case "$now" in "4 4 "*) [ "$now" = "$last" ] && settled=$((settled + 1)) || settled=0 ;; esac
  last="$now"
  [ "$settled" -ge 7 ] && break   # unchanged for more than two refreshes
done
docker logs "$W" > "$OUT/worker.log" 2>&1
docker logs "$A" > "$OUT/api.log" 2>&1
docker exec zt-lab-console sh -c 'tail -n 40 /var/log/zt-lab-cli/console.log' > "$OUT/simulador-console.log"
.venv/bin/python tests/browser/corr_check.py "$OUT" "http://127.0.0.1:$PORT" revisor "$PASSWORD" | tee "$OUT/resultado.txt"
