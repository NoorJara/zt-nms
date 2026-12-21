#!/usr/bin/env bash
# Install from a registry (the ghcr.io path) against a local registry inside the isolated server:
# install OLD from its offline bundle, create data, then update with the installer carried by the
# new image, and verify the data survived.
#   scripts/test_registry.sh dist/<old>-offline.tar.gz <new version> [--keep]
set -euo pipefail
source "$(dirname "$0")/testenv.sh"
cd "$ROOT"

OLD="${1:?usage: test_registry.sh <old bundle> <new version> [--keep]}"
VERSION="${2:?usage: test_registry.sh <old bundle> <new version> [--keep]}"
KEEP="${3:-}"
STATE="$(mktemp -d)"
trap 'rm -rf -- "$STATE"; [[ "$KEEP" == "--keep" ]] || testenv_cleanup' EXIT
REPO=127.0.0.1:5000/zt-nms
IMAGE="$REPO:$VERSION"

log "building $IMAGE from HEAD"
mkdir "$STATE/source"
git archive HEAD | tar -x -C "$STATE/source"
docker build -q --build-arg "ZTNMS_VERSION=$VERSION" --build-arg "ZTNMS_IMAGE_REF=$IMAGE" -t "$IMAGE" "$STATE/source"
docker image inspect registry:2 >/dev/null 2>&1 || docker pull -q registry:2

testenv_start
inner() { docker exec "$TEST_CONTAINER" "$@"; }
rc=0
out="$(testenv_install "$OLD" --web-port "$TEST_WEB_PORT")" || rc=$?
printf '%s\n' "$out" | sed '/^Contraseña temporal:/d'
[[ $rc -eq 0 ]] || exit "$rc"
admin_pw="$(sed -n 's/^Contraseña temporal: *//p' <<<"$out" | tail -1)"
testenv_wait_ready
url="http://$(testenv_ip):$TEST_WEB_PORT"
ZTNMS_E2E_URL="$url" ZTNMS_E2E_ADMIN=admin ZTNMS_E2E_PASSWORD="$admin_pw" ZTNMS_E2E_STATE="$STATE" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "seed"

log "publishing to a registry inside the test server, then removing the local image"
docker save registry:2 | docker exec -i "$TEST_CONTAINER" docker load
docker save "$IMAGE" | docker exec -i "$TEST_CONTAINER" docker load
inner docker run -d --name zt-test-registry -p 127.0.0.1:5000:5000 registry:2 >/dev/null
for _ in $(seq 1 30); do inner docker push -q "$IMAGE" >/dev/null 2>&1 && break; sleep 1; done
inner docker rmi "$IMAGE" >/dev/null

log "the two commands of INSTALL.md"
inner sh -c "mkdir -p /root/reg && cd /root/reg && docker run --rm --entrypoint cat $IMAGE /opt/ztnms/kit.tar | tar x"
inner docker rmi "$IMAGE" >/dev/null  # the installer must download it itself
docker exec -w "/root/reg/zt-nms-$VERSION" "$TEST_CONTAINER" ./install.sh --non-interactive --web-port "$TEST_WEB_PORT" |
  sed '/^Contraseña temporal:/d'
testenv_wait_ready

running="$(inner docker inspect -f '{{.Config.Image}}' zt-api)"
[[ "$running" == "$IMAGE" ]] || { echo "zt-api runs $running, not $IMAGE" >&2; exit 1; }
user="$(inner docker exec zt-worker printenv ZTNMS_DB_USER)"
[[ "$user" == ztnms_app ]] || { echo "services connect as $user" >&2; exit 1; }
ZTNMS_E2E_URL="$url" ZTNMS_E2E_STATE="$STATE" ZTNMS_E2E_BRIEFING_ON_LOGIN="$(testenv_briefing_effective)" \
  ZTNMS_E2E_OLD_VERSION="$(basename "$OLD" -offline.tar.gz | sed 's/^zt-nms-//')" ZTNMS_E2E_NEW_VERSION="$VERSION" \
  uv run pytest -q -p no:cacheprovider -m e2e tests/e2e/test_installed.py -k "after_upgrade"
inner docker exec zt-worker ztnms check-secrets
log "PASS: registry install $(basename "$OLD") -> $IMAGE kept the data"
