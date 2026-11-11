#!/usr/bin/env bash
# Clean installation test (ROADMAP rule a): install ONLY the bundle on an isolated server without
# internet, then run the end-to-end checks from this host against it.
#   scripts/test_install.sh dist/zt-nms-<version>-offline.tar.gz [--keep]
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

BUNDLE="${1:?usage: test_install.sh <bundle.tar.gz> [--keep]}"
KEEP="${2:-}"
[[ "$KEEP" == "--keep" ]] || trap testenv_cleanup EXIT

testenv_start
out="$(testenv_install "$BUNDLE" | tee /dev/stderr)"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
[[ -n "$admin_pw" ]] || { echo "installer did not print a one-time admin password" >&2; exit 1; }
testenv_wait_ready

log "end-to-end checks against http://$(testenv_ip):8480"
ZTNMS_E2E_URL="http://$(testenv_ip):8480" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "fresh"

log "PASS: clean installation of $(basename "$BUNDLE")"
