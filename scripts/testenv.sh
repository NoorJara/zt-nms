#!/usr/bin/env bash
# Shared helpers for installation tests: an isolated Docker-in-Docker "server" without internet.
#   zt-test-dind      privileged container running its own Docker Engine (never touches the host's)
#   zt-test-isolated  internal Docker network: no route to the internet, reachable from this host
set -euo pipefail

TEST_CONTAINER="${ZTNMS_TEST_CONTAINER:-zt-test-dind}"
TEST_NETWORK="${ZTNMS_TEST_NETWORK:-zt-test-isolated}"
TEST_WEB_PORT="${ZTNMS_TEST_WEB_PORT:-8480}"
TEST_PROJECT="${ZTNMS_TEST_PROJECT:-zt-nms}"
[[ "$TEST_PROJECT" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || { echo "invalid test project" >&2; exit 2; }
TEST_CREATED_CONTAINER=""
TEST_CREATED_NETWORK=""
TEST_IMAGE="zt-test/dind-host:29.9.2"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '\n[testenv] %s\n' "$*"; }

testenv_cleanup() {
  if [[ -n "$TEST_CREATED_CONTAINER" ]]; then
    docker rm -fv "$TEST_CREATED_CONTAINER" >/dev/null
    TEST_CREATED_CONTAINER=""
  fi
  if [[ -n "$TEST_CREATED_NETWORK" ]]; then
    docker network rm "$TEST_CREATED_NETWORK" >/dev/null
    TEST_CREATED_NETWORK=""
  fi
}

testenv_start() {
  if docker container inspect "$TEST_CONTAINER" >/dev/null 2>&1 ||
     docker network inspect "$TEST_NETWORK" >/dev/null 2>&1; then
    echo "test server name or network already in use; choose new names" >&2
    return 1
  fi
  if [[ "${ZTNMS_TEST_REUSE_IMAGE:-0}" == 1 ]]; then
    docker image inspect "$TEST_IMAGE" >/dev/null
  else
    log "building $TEST_IMAGE"
    docker build -q -t "$TEST_IMAGE" "$ROOT/packaging/testenv" >/dev/null
  fi
  TEST_CREATED_NETWORK="$(docker network create --internal "$TEST_NETWORK")"
  log "starting isolated server $TEST_CONTAINER (network $TEST_NETWORK, no internet)"
  TEST_CREATED_CONTAINER="$(docker run -d --privileged --name "$TEST_CONTAINER" --hostname zt-test-server \
    --network "$TEST_NETWORK" -e DOCKER_TLS_CERTDIR= -e "ZTNMS_PROJECT=$TEST_PROJECT" \
    -e "ZTNMS_DB_HOST_PORT=${ZTNMS_TEST_DB_PORT:-127.0.0.1:5433}" \
    -e "ZTNMS_TRAP_HOST_PORT=${ZTNMS_TEST_TRAP_PORT:-1162}" \
    -v /var/lib/docker "$TEST_IMAGE" dockerd --host=unix:///var/run/docker.sock)"
  for _ in $(seq 1 60); do
    docker exec "$TEST_CONTAINER" docker info >/dev/null 2>&1 && break
    sleep 1
  done
  docker exec "$TEST_CONTAINER" docker info >/dev/null || { echo "inner docker did not start" >&2; exit 1; }
  if docker exec "$TEST_CONTAINER" curl -s -m 5 -o /dev/null https://pypi.org; then
    echo "test server unexpectedly has internet access" >&2; exit 1
  fi
  log "verified: no internet access from the test server"
}

testenv_ip() {
  docker inspect -f "{{(index .NetworkSettings.Networks \"$TEST_NETWORK\").IPAddress}}" "$TEST_CONTAINER"
}

# testenv_install <bundle.tar.gz> [install.sh options] -> prints installer output (contains the
# one-time admin password)
testenv_install() {
  local bundle="$1" name
  shift
  name="$(basename "$bundle" -offline.tar.gz)"
  log "copying $(basename "$bundle") into the test server (only the bundle, no repository)"
  docker exec "$TEST_CONTAINER" mkdir -p /root/bundles || return
  docker cp "$bundle" "$TEST_CONTAINER:/root/bundles/" || return
  docker exec "$TEST_CONTAINER" tar -xzf "/root/bundles/$(basename "$bundle")" -C /root/bundles || return
  log "running install.sh --non-interactive"
  docker exec -w "/root/bundles/$name" "$TEST_CONTAINER" ./install.sh --non-interactive "$@"
}

# the setting as the running API sees it ("True" or "False"), and the line of the installed .env
testenv_briefing_effective() {
  docker exec "$TEST_CONTAINER" docker exec zt-api python -c \
    'from ztnms.core.config import get_settings; print(get_settings().ai_briefing_on_login)'
}

testenv_briefing_env_line() {
  docker exec "$TEST_CONTAINER" sh -c "grep '^ZTNMS_AI_BRIEFING_ON_LOGIN=' /opt/zt-nms/.env || echo '(sin línea en .env)'"
}

testenv_wait_ready() {
  local url="http://$(testenv_ip):$TEST_WEB_PORT/health/ready"
  for _ in $(seq 1 60); do
    curl -sf -m 3 "$url" >/dev/null && return 0
    sleep 2
  done
  echo "not ready: $url" >&2; return 1
}
