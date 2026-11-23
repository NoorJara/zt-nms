#!/usr/bin/env bash
# Restore the same backup after interrupting a real pg_restore in the isolated test server.
# Usage: scripts/test_restore_interrupt.sh dist/zt-nms-0.13.0-rc.2-offline.tar.gz
set -euo pipefail
umask 077
suffix="$(date +%s)-$$"
export ZTNMS_TEST_CONTAINER="zt-restore-test-$suffix" ZTNMS_TEST_NETWORK="zt-restore-net-$suffix"
export ZTNMS_TEST_PROJECT="zt-restore-test-$suffix" ZTNMS_TEST_WEB_PORT=18480
export ZTNMS_TEST_DB_PORT=127.0.0.1:15433 ZTNMS_TEST_TRAP_PORT=21162
export ZTNMS_TEST_REUSE_IMAGE=1
source "$(dirname "$0")/testenv.sh"

BUNDLE="$(realpath -e -- "${1:?supply a previously verified offline bundle}")"
trap testenv_cleanup EXIT
testenv_start
testenv_install "$BUNDLE" --web-port "$TEST_WEB_PORT" >/dev/null
testenv_wait_ready
docker cp "$ROOT/packaging/zt-restore.sh" "$TEST_CONTAINER:/opt/zt-nms/packaging/zt-restore.sh"

docker exec -i "$TEST_CONTAINER" bash -se <<'SERVER'
set -euo pipefail
umask 077
cd /opt/zt-nms
real_docker="$(command -v docker)"
compose() { "$real_docker" compose -p "$ZTNMS_PROJECT" "$@"; }
dump="/root/restore-fixture.dump"
compose exec -T zt-db sh -ec 'exec pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$dump"
[[ "$(stat -c %s "$dump")" -gt 4096 ]]
mkdir -m 700 /root/restore-fault-bin
cat > /root/restore-fault-bin/docker <<'FAULT'
#!/usr/bin/env bash
set -euo pipefail
args=("$@")
for ((i=0; i < ${#args[@]}; i++)); do
  if [[ "${args[i]}" == pg_restore ]]; then
    # Feed an incomplete archive and keep stdin open. SIGTERM reaches pg_restore
    # inside the database container, including when the exec client is still alive.
    exec "$RESTORE_REAL_DOCKER" "${args[@]:0:i}" bash -c \
      '{ head -c 4096; sleep 3; } | timeout --preserve-status 2s "$@"' \
      restore-interruption "${args[@]:i}"
  fi
done
exec "$RESTORE_REAL_DOCKER" "$@"
FAULT
chmod 700 /root/restore-fault-bin/docker
rc=0
PATH="/root/restore-fault-bin:$PATH" RESTORE_REAL_DOCKER="$real_docker" \
  bash packaging/zt-restore.sh --yes "$dump" || rc=$?
printf 'interrupted restore exit=%s\n' "$rc"
[[ "$rc" == 143 ]]
for svc in zt-api zt-worker zt-poller zt-trapd zt-backup; do
  [[ "$("$real_docker" inspect -f '{{.State.Running}}' "$svc")" == false ]]
done
bash packaging/zt-restore.sh --yes "$dump"
SERVER
testenv_wait_ready
log "PASS: interruption kept the application stopped; complete retry restored readiness"
