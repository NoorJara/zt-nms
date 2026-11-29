#!/usr/bin/env bash
# The life of an alarm by the normal route, on an ISOLATED copy: its own database
# (ztnms_iso_cycle on zt-db), its own simulated SNMP agent and its own api, worker, poller and
# trapd containers (zt-test-cycle-*), built from the working tree as zt-nms:cycle. The development
# and demo stacks are not touched. About 30 minutes (a real 5-minute rule, twice). Needs `make up`, the
# lab image of snmpsim and the Playwright image.
#   scripts/test_alarm_cycle.sh [shots_dir]
set -euo pipefail
cd "$(dirname "$0")/.."
SHOTS="$(realpath -m "${1:-dist/proofs/alarm-cycle}")"
IMAGE=zt-nms:cycle
PLAYWRIGHT="mcr.microsoft.com/playwright/python:v1.49.0-noble"
NET=zt-test-cycle
NODE_IP=172.30.250.10
DB=ztnms_iso_cycle
ROLES=(api worker poller trapd)
WORK="$(mktemp -d)"
mkdir -p "$SHOTS" "$WORK/recordings"

sql() { docker exec zt-db sh -c "psql -U \"\$POSTGRES_USER\" -d postgres -qXAtc \"$1\""; }
cleanup() {
  for c in "${ROLES[@]}" snmp browser migrate; do docker rm -f "zt-test-cycle-$c" >/dev/null 2>&1 || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  sql "DROP DATABASE IF EXISTS $DB WITH (FORCE)" || true
  rm -rf -- "$WORK"
}
trap cleanup EXIT
cleanup
mkdir -p "$WORK/recordings"

docker build -q -t "$IMAGE" . >/dev/null
sql "CREATE DATABASE $DB"
docker network create --subnet 172.30.250.0/24 "$NET" >/dev/null
password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
( umask 077
  {
    echo "ZTNMS_DB_HOST=zt-db"
    echo "ZTNMS_DB_PORT=5432"
    echo "ZTNMS_DB_NAME=$DB"
    echo "ZTNMS_DB_USER=$(docker exec zt-db printenv POSTGRES_USER)"
    echo "ZTNMS_DB_PASSWORD=$(docker exec zt-db printenv POSTGRES_PASSWORD)"
    echo "ZTNMS_SECRET_KEY=$(python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
    echo "ZTNMS_MODULES=about,snmp,discovery,mibdb,cli,topology,validators,poller,alerting,ai"
    echo "ZTNMS_STATUS_CHECK_S=60"
    echo "ZTNMS_TRAP_PORT=1162"
    echo "ZTNMS_WEB_BIND=0.0.0.0"
    echo "ZTNMS_WEB_PORT=8480"
  } > "$WORK/env" )

printf '%s zt-huawei synthetic/huawei-atn-sim.snmprec\n' "$NODE_IP" > "$WORK/nodes.conf"
mkdir -p "$WORK/recordings/synthetic"
cp lab/recordings/synthetic/huawei-atn-sim.snmprec "$WORK/recordings/synthetic/"
chmod -R a+rX "$WORK/recordings" "$WORK/nodes.conf"
docker run -d --name zt-test-cycle-snmp --network "$NET" --ip "$NODE_IP" --cap-add NET_ADMIN \
  -v "$WORK/recordings:/recordings:ro" -v "$WORK/nodes.conf:/etc/zt-lab/nodes.conf:ro" \
  -v "$PWD/lab/traps:/lab:ro" zt-lab/snmpsim:1.2.2 >/dev/null

docker run --rm --name zt-test-cycle-migrate --network zt-nms --env-file "$WORK/env" \
  -e ZTNMS_ROLE=migrate "$IMAGE" migrate >/dev/null
for role in "${ROLES[@]}"; do
  docker create --name "zt-test-cycle-$role" --network zt-nms --env-file "$WORK/env" \
    -e "ZTNMS_ROLE=$role" --tmpfs /tmp "$IMAGE" run >/dev/null
  docker network connect "$NET" "zt-test-cycle-$role"
  docker start "zt-test-cycle-$role" >/dev/null
done
docker run -d --name zt-test-cycle-browser --network zt-nms -v "$PWD/tests/browser:/t:ro" \
  -v "$SHOTS:/shots" "$PLAYWRIGHT" sleep 3600 >/dev/null
docker exec zt-test-cycle-browser pip install -q --break-system-packages playwright==1.49.0
for _ in $(seq 60); do
  docker exec zt-test-cycle-api python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8480/health/ready', timeout=3)" \
    >/dev/null 2>&1 && break
  sleep 2
done
status=0
python3 tests/browser/cycle_walk.py "$SHOTS" "$NODE_IP" "$password" || status=$?
for role in "${ROLES[@]}"; do docker logs "zt-test-cycle-$role" > "$SHOTS/$role.log" 2>&1; done
exit "$status"
