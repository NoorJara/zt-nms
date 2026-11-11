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
out="$(testenv_install "$OLD" | tee /dev/stderr)"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
testenv_wait_ready
url="http://$(testenv_ip):8480"

log "seeding data on $(basename "$OLD")"
ZTNMS_E2E_URL="$url" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" ZTNMS_E2E_STATE="$STATE" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "seed"

testenv_install "$NEW"
testenv_wait_ready

log "verifying data after upgrade to $(basename "$NEW")"
ZTNMS_E2E_URL="$url" ZTNMS_E2E_STATE="$STATE" \
  ZTNMS_E2E_OLD_VERSION="$(basename "$OLD" -offline.tar.gz | sed 's/^zt-nms-//')" \
  ZTNMS_E2E_NEW_VERSION="$(basename "$NEW" -offline.tar.gz | sed 's/^zt-nms-//')" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "after_upgrade"

backups="$(docker exec "$TEST_CONTAINER" sh -c 'ls /opt/zt-nms/backups/*.dump 2>/dev/null | wc -l')"
[[ "$backups" -ge 1 ]] || { echo "no pg_dump backup was created before migrating" >&2; exit 1; }
log "backup created before migration: OK"
log "PASS: upgrade $(basename "$OLD") -> $(basename "$NEW") kept the data"
