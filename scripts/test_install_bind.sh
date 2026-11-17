#!/usr/bin/env bash
# Clean install with --web-bind <the server's management IP> on the isolated server: the web must
# answer on that address only (not on the loopback), over plain HTTP with a non-Secure cookie (no
# proxy was asked for), and the installer must not warn about listening on every interface.
#   scripts/test_install_bind.sh dist/zt-nms-<version>-offline.tar.gz [--keep]
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

BUNDLE="${1:?usage: test_install_bind.sh <bundle.tar.gz> [--keep]}"
KEEP="${2:-}"
trap '[[ "$KEEP" == "--keep" ]] || testenv_cleanup' EXIT
NAME="$(basename "$BUNDLE" -offline.tar.gz)"
in_server() { docker exec "$TEST_CONTAINER" bash -c "$*"; }

testenv_start
IP="$(testenv_ip)"
out="$(testenv_install "$BUNDLE" --web-bind "$IP" | tee /dev/stderr)"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
[[ -n "$admin_pw" ]] || { echo "installer did not print a one-time admin password" >&2; exit 1; }

log "the installer does not warn about every interface"
! grep -q "AVISO:" <<<"$out" || { echo "unexpected plain-HTTP/all-interfaces warning" >&2; exit 1; }

log ".env of the new install"
in_server "grep -E '^ZTNMS_WEB_(BIND|HTTPS)=' /opt/zt-nms/.env"
in_server "grep -q '^ZTNMS_WEB_BIND=$IP' /opt/zt-nms/.env && grep -q '^ZTNMS_WEB_HTTPS=false' /opt/zt-nms/.env"

log "the web answers on $IP"
testenv_wait_ready
log "...and NOT on the server's loopback"
if in_server "curl -s -m 3 -o /dev/null http://127.0.0.1:8480/health/ready"; then
  echo "the web also answers on 127.0.0.1: it is not bound to $IP only" >&2; exit 1
fi
log "published port as Docker sees it"
in_server "docker ps --format '{{.Names}} {{.Ports}}' | grep zt-api"

log "from this host: login over http://$IP:8480, plain cookie"
ZTNMS_E2E_URL="http://$IP:8480" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "web_bind"

log "PASS: --web-bind $IP on a complete install of $NAME (bound to that address only, http, non-Secure cookie)"
