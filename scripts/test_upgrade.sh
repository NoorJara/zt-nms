#!/usr/bin/env bash
# Upgrade test (ROADMAP rule b): install OLD, create data, install NEW over it, verify data survived.
#   scripts/test_upgrade.sh dist/<old>-offline.tar.gz dist/<new>-offline.tar.gz [--keep]
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

OLD="${1:?usage: test_upgrade.sh <old bundle> <new bundle> [--keep]}"
NEW="${2:?usage: test_upgrade.sh <old bundle> <new bundle> [--keep]}"
KEEP="${3:-}"
[[ "$KEEP" == "--keep" ]] || trap testenv_cleanup EXIT
STATE="$(mktemp -d)"
trap 'rm -rf -- "$STATE"; [[ "$KEEP" == "--keep" ]] || testenv_cleanup' EXIT

testenv_start
rc=0
out="$(testenv_install "$OLD" --web-port "$TEST_WEB_PORT")" || rc=$?
printf '%s\n' "$out" | sed '/^Contraseña temporal:/d'
[[ $rc -eq 0 ]] || exit "$rc"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
[[ -n "$admin_pw" ]] || { echo "installer did not print a one-time admin password" >&2; exit 1; }
testenv_wait_ready
url="http://$(testenv_ip):$TEST_WEB_PORT"

log "seeding data on $(basename "$OLD")"
ZTNMS_E2E_URL="$url" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" ZTNMS_E2E_STATE="$STATE" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "seed"

# a (fake) ntfy token in the OLD install's .env: after the update only the worker may receive it
docker exec "$TEST_CONTAINER" bash -c "echo 'ZTNMS_NTFY_TOKEN=e2e-fake-ntfy-token' >> /opt/zt-nms/.env"

before="$(testenv_briefing_effective)"
log "login briefing before the update: effective=$before, .env: $(testenv_briefing_env_line)"

testenv_install "$NEW" --web-port "$TEST_WEB_PORT"
testenv_wait_ready

after="$(testenv_briefing_effective)"
log "login briefing after the update: effective=$after, .env: $(testenv_briefing_env_line)"
[[ "$before" == "$after" ]] || { echo "the update changed the login briefing setting" >&2; exit 1; }

log "verifying data after upgrade to $(basename "$NEW")"
ZTNMS_E2E_URL="$url" ZTNMS_E2E_STATE="$STATE" ZTNMS_E2E_BRIEFING_ON_LOGIN="$after" \
  ZTNMS_E2E_OLD_VERSION="$(basename "$OLD" -offline.tar.gz | sed 's/^zt-nms-//')" \
  ZTNMS_E2E_NEW_VERSION="$(basename "$NEW" -offline.tar.gz | sed 's/^zt-nms-//')" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "after_upgrade"

log "stored SNMP and CLI credentials: every service that has the key decrypts them; migrate has none"
read -r snmp_name snmp_comm cli_name cli_pw < <(python3 - "$STATE/state.json" <<'PY'
import json, sys
k = json.load(open(sys.argv[1]))["stored_secrets"]
print(k["snmp_name"], k["snmp_community"], k["cli_name"], k["cli_password"])
PY
)
for svc in zt-api zt-worker zt-poller zt-trapd; do
  res="$(docker exec "$TEST_CONTAINER" docker exec "$svc" ztnms check-secrets \
    --expect-snmp "$snmp_name=$snmp_comm" --expect-cli "$cli_name=$cli_pw")" \
    || { echo "$svc could not decrypt the stored secrets: $res" >&2; exit 1; }
  echo "   $svc: $res"
  grep -qE '"failed": \{("[a-z_]+": 0(, )?)+\}' <<<"$res" || { echo "$svc: failures" >&2; exit 1; }
  grep -q "\"snmp:$snmp_name\": \"ok\"" <<<"$res" || { echo "$svc: SNMP community differs" >&2; exit 1; }
  grep -q "\"cli:$cli_name\": \"ok\"" <<<"$res" || { echo "$svc: CLI password differs" >&2; exit 1; }
done
log "what each service received (names only): the key reaches api/worker/poller/trapd, the ntfy token only the worker"
for svc in zt-api zt-worker zt-poller zt-trapd zt-migrate; do
  has_key="$(docker exec "$TEST_CONTAINER" sh -c "docker inspect $svc --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -c '^ZTNMS_SECRET_KEY=.'" || true)"
  has_ntfy="$(docker exec "$TEST_CONTAINER" sh -c "docker inspect $svc --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -c '^ZTNMS_NTFY_TOKEN=.'" || true)"
  echo "   $svc: secret_key=$has_key ntfy_token=$has_ntfy"
  case "$svc" in
    zt-migrate) [[ "$has_key" == 0 ]] || { echo "migrate received the key" >&2; exit 1; } ;;
    *) [[ "$has_key" == 1 ]] || { echo "$svc lacks the key" >&2; exit 1; } ;;
  esac
  if [[ "$svc" == zt-worker ]]; then
    [[ "$has_ntfy" == 1 ]] || { echo "the worker lacks the ntfy token" >&2; exit 1; }
  else
    [[ "$has_ntfy" == 0 ]] || { echo "$svc received the ntfy token" >&2; exit 1; }
  fi
done

backups="$(docker exec "$TEST_CONTAINER" sh -c 'ls /opt/zt-nms/backups/*.dump 2>/dev/null | wc -l')"
[[ "$backups" -ge 1 ]] || { echo "no pg_dump backup was created before migrating" >&2; exit 1; }
log "backup created before migration: OK"
log "PASS: upgrade $(basename "$OLD") -> $(basename "$NEW") kept the data"
