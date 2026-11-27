#!/usr/bin/env bash
# Clean installation test (ROADMAP rule a): install ONLY the bundle on an isolated server without
# internet, then run the end-to-end checks from this host against it. Since M3 it also proves that a
# backup made by zt-backup restores on a WIPED server (disaster recovery: the operator keeps the
# backup file and .env, reinstalls the bundle and runs packaging/zt-restore.sh).
#   scripts/test_install.sh dist/zt-nms-<version>-offline.tar.gz [--keep]
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

BUNDLE="${1:?usage: test_install.sh <bundle.tar.gz> [--keep]}"
KEEP="${2:-}"
STATE="$(mktemp -d)"
trap 'rm -rf -- "$STATE"; [[ "$KEEP" == "--keep" ]] || testenv_cleanup' EXIT
NAME="$(basename "$BUNDLE" -offline.tar.gz)"
in_server() { docker exec "$TEST_CONTAINER" bash -c "$*"; }
verify_ready() {
  testenv_wait_ready
  local migration
  migration="$(in_server "docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' zt-migrate")"
  [[ "$migration" == "exited 0" ]]
  curl -fsS --max-time 5 -w ' HTTP %{http_code}\n' "http://$(testenv_ip):$TEST_WEB_PORT/health/ready"
  log "migrate: $migration"
}

testenv_start
rc=0
out="$(testenv_install "$BUNDLE" --web-port "$TEST_WEB_PORT")" || rc=$?
printf '%s\n' "$out" | sed '/^Contraseña temporal:/d'
[[ $rc -eq 0 ]] || exit "$rc"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
[[ -n "$admin_pw" ]] || { echo "installer did not print a one-time admin password" >&2; exit 1; }
verify_ready

# a clean installation opens Inicio after signing in: the factory default is off
fresh="$(testenv_briefing_effective)"
log "login briefing on a clean installation: effective=$fresh, .env: $(testenv_briefing_env_line)"
[[ "$fresh" == "False" ]] || { echo "a clean installation must not open the briefing at login" >&2; exit 1; }

log "moving the daily backup to 00:00 so the scheduled backup runs now"
in_server "cd /opt/zt-nms && sed -i 's/^ZTNMS_BACKUP_TIME=.*/ZTNMS_BACKUP_TIME=00:00/' .env \
  && docker compose -p $TEST_PROJECT up -d --wait zt-backup >/dev/null"

log "end-to-end checks against http://$(testenv_ip):$TEST_WEB_PORT"
ZTNMS_E2E_URL="http://$(testenv_ip):$TEST_WEB_PORT" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" \
  ZTNMS_E2E_STATE="$STATE" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "fresh"

log "backup files on the server"
in_server "ls -l /opt/zt-nms/backups/"
in_server "test -z \"\$(find /opt/zt-nms/backups -name 'zt-backup-*.dump' -perm /077)\"" \
  || { echo "backup files are readable by other users" >&2; exit 1; }
backup="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['backup'])" "$STATE/state.json")"

log "disaster recovery: wipe the server, keep only $backup and .env"
in_server "mkdir -p /root/dr && cp /opt/zt-nms/.env /root/dr/.env && cp /opt/zt-nms/backups/$backup /root/dr/ \
  && cd /opt/zt-nms && docker compose -p $TEST_PROJECT down -v >/dev/null 2>&1 && cd / && rm -rf /opt/zt-nms"
in_server "! docker volume ls -q | grep -Fxq ${TEST_PROJECT}_pgdata" || { echo "data volume survived the wipe" >&2; exit 1; }
in_server "mkdir -p /opt/zt-nms && cp /root/dr/.env /opt/zt-nms/.env"
in_server "cd /root/bundles/$NAME && ./install.sh --non-interactive" >/dev/null
verify_ready
in_server "cd /opt/zt-nms && ./packaging/zt-restore.sh --yes /root/dr/$backup"
verify_ready
in_server "cmp -s /root/dr/.env /opt/zt-nms/.env"
log "restore retained the original configuration and encryption key"

log "checks after the restore"
ZTNMS_E2E_URL="http://$(testenv_ip):$TEST_WEB_PORT" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_STATE="$STATE" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "restored"

log "secrets after the restore: every service that has the key decrypts what the backup brought"
for svc in zt-api zt-worker zt-poller zt-trapd; do
  res="$(in_server "docker exec $svc ztnms check-secrets")" || { echo "$svc: $res" >&2; exit 1; }
  echo "   $svc: $res"
  grep -qE '"failed": \{("[a-z_]+": 0(, )?)+\}' <<<"$res" || { echo "$svc: failures" >&2; exit 1; }
  grep -q '"snmp": [1-9]' <<<"$res" || { echo "$svc: no SNMP credential came back" >&2; exit 1; }
done

log "PASS: clean installation of $(basename "$BUNDLE"), scheduled backup and restore on a wiped server"
