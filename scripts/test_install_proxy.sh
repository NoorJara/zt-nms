#!/usr/bin/env bash
# Clean install with --https-proxy on the isolated server: the web must listen only on the server's
# loopback, the .env must say so, and through a TLS reverse proxy the login must work with a Secure
# cookie. The proxy is a tiny stdlib script run inside the server (the server has no internet and no
# nginx): it is a stand-in for the operator's proxy, never part of the product.
#   scripts/test_install_proxy.sh dist/zt-nms-<version>-offline.tar.gz [--keep]
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

BUNDLE="${1:?usage: test_install_proxy.sh <bundle.tar.gz> [--keep]}"
KEEP="${2:-}"
trap '[[ "$KEEP" == "--keep" ]] || testenv_cleanup' EXIT
NAME="$(basename "$BUNDLE" -offline.tar.gz)"
VERSION="${NAME#zt-nms-}"
in_server() { docker exec "$TEST_CONTAINER" bash -c "$*"; }

testenv_start
out="$(testenv_install "$BUNDLE" --https-proxy | tee /dev/stderr)"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
[[ -n "$admin_pw" ]] || { echo "installer did not print a one-time admin password" >&2; exit 1; }

log "the installer said the web is behind an HTTPS proxy, with no plain-HTTP warning"
grep -q "detrás de su proxy HTTPS" <<<"$out" || { echo "missing the proxy line" >&2; exit 1; }
! grep -q "AVISO:" <<<"$out" || { echo "unexpected plain-HTTP warning" >&2; exit 1; }

log ".env of the new install"
in_server "grep -E '^ZTNMS_WEB_(BIND|HTTPS)=' /opt/zt-nms/.env"
in_server "grep -q '^ZTNMS_WEB_BIND=127.0.0.1' /opt/zt-nms/.env && grep -q '^ZTNMS_WEB_HTTPS=true' /opt/zt-nms/.env"

log "the web answers on the server's loopback"
for _ in $(seq 1 60); do
  in_server "curl -sf -m 3 http://127.0.0.1:8480/health/ready >/dev/null" && break
  sleep 2
done
in_server "curl -sf -m 3 http://127.0.0.1:8480/health/ready"; echo

log "starting the TLS proxy inside the server (host network, :8443 -> 127.0.0.1:8480)"
docker cp "$ROOT/scripts/testenv_https_proxy.py" "$TEST_CONTAINER:/root/https_proxy.py"
in_server "docker run -d --name zt-test-proxy --network host --entrypoint python \
  -v /root/https_proxy.py:/p.py:ro zt-nms:$VERSION /p.py >/dev/null"
for _ in $(seq 1 30); do
  in_server "curl -sk -m 3 -o /dev/null https://127.0.0.1:8443/health/ready" && break
  sleep 1
done

IP="$(testenv_ip)"
log "from this host: https://$IP:8443 (proxy) works, http://$IP:8480 (the web itself) is not reachable"
ZTNMS_E2E_URL="https://$IP:8443" ZTNMS_E2E_DIRECT_URL="http://$IP:8480" ZTNMS_E2E_SELF_SIGNED=1 \
  ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "https_proxy"

log "PASS: --https-proxy on a complete install of $NAME (loopback bind, Secure cookie, login through TLS)"
