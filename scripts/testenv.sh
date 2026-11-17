#!/usr/bin/env bash
# Shared helpers for installation tests: an isolated Docker-in-Docker "server" without internet.
#   zt-test-dind      privileged container running its own Docker Engine (never touches the host's)
#   zt-test-isolated  internal Docker network: no route to the internet, reachable from this host
set -euo pipefail

TEST_CONTAINER="zt-test-dind"
TEST_NETWORK="zt-test-isolated"
TEST_IMAGE="zt-test/dind-host:29.9.2"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '\n[testenv] %s\n' "$*"; }

testenv_cleanup() {
  # Only our own zt-test-* resources. -v removes the container's anonymous /var/lib/docker volume.
  docker rm -fv "$TEST_CONTAINER" >/dev/null 2>&1 || true
  docker network rm "$TEST_NETWORK" >/dev/null 2>&1 || true
}

testenv_start() {
  testenv_cleanup
  log "building $TEST_IMAGE"
  docker build -q -t "$TEST_IMAGE" "$ROOT/packaging/testenv" >/dev/null
  docker network create --internal "$TEST_NETWORK" >/dev/null
  log "starting isolated server $TEST_CONTAINER (network $TEST_NETWORK, no internet)"
  docker run -d --privileged --name "$TEST_CONTAINER" --hostname zt-test-server \
    --network "$TEST_NETWORK" -e DOCKER_TLS_CERTDIR= -v /var/lib/docker \
    "$TEST_IMAGE" >/dev/null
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
  docker exec "$TEST_CONTAINER" mkdir -p /root/bundles
  docker cp "$bundle" "$TEST_CONTAINER:/root/bundles/"
  docker exec "$TEST_CONTAINER" sh -c "cd /root/bundles && tar xzf $(basename "$bundle")"
  log "running install.sh --non-interactive"
  docker exec "$TEST_CONTAINER" bash -c "cd /root/bundles/$name && ./install.sh --non-interactive $*"
}

testenv_wait_ready() {
  local url="http://$(testenv_ip):8480/health/ready"
  for _ in $(seq 1 60); do
    curl -sf -m 3 "$url" >/dev/null && return 0
    sleep 2
  done
  echo "not ready: $url" >&2; return 1
}
