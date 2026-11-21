#!/usr/bin/env bash
# Chromium on a disposable application stack, using the existing interconnected simulators.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
SHOTS=$(realpath -m -- "${1:-$(mktemp -d /tmp/zt-noc-proof.XXXXXXXX)}")
mkdir -p -- "$SHOTS"
printf 'Evidence: %s\n' "$SHOTS"
PY="$PWD/.venv/bin/python"
export ZTNMS_DB_NAME="ztnms_noc_browser_$(tr -d - </proc/sys/kernel/random/uuid)"
export ZTNMS_WEB_HTTPS=false
port="${ZTNMS_NOC_PORT:-8494}"
case "$port" in 8494|8495) ;; *) exit 2 ;; esac
URL="http://127.0.0.1:$port"
LAB=zt-lab-topo
IMAGE=mcr.microsoft.com/playwright/python:v1.49.0-noble
pids=()
work=$(mktemp -d /tmp/zt-noc-browser.XXXXXXXX)
suite="${ZTNMS_NOC_SCENARIOS:-topology}"
case "$suite" in topology|workflow|ssh|diagnostics|sites|manual-cli|named-policy|topology-live|poller-observability) ;; *) exit 2 ;; esac
state_touched=0
db_created=0

database() {
    "$PY" - "$1" <<'PY'
import asyncio
import re
import sys

import asyncpg

from ztnms.core.config import Settings

async def main():
    config = Settings()
    name = config.db_name
    assert re.fullmatch(r"ztnms_noc_browser_[a-f0-9]{32}", name)
    assert config.db_host in {"127.0.0.1", "::1", "localhost"}
    command = {"create": f'CREATE DATABASE "{name}"', "drop": f'DROP DATABASE "{name}"'}[sys.argv[1]]
    conn = await asyncpg.connect(host=config.db_host, port=config.db_port,
                                 user=config.db_user, password=config.db_password.get_secret_value(),
                                 database="postgres")
    try:
        await conn.execute(command)
    finally:
        await conn.close()

asyncio.run(main())
PY
}

cleanup() {
    local status=$?
    trap - EXIT
    if (( state_touched )); then
        # Restore the saved link states through the lab process's own writable volume.
        docker exec -i "$LAB" sh -c 'cat > /state/noc-restore.tmp && mv /state/noc-restore.tmp /state/links.json' \
            < "$work/link-state.json" || status=1
    fi
    if (( ${#pids[@]} )); then
        kill "${pids[@]}" 2>/dev/null || true
        wait "${pids[@]}" 2>/dev/null || true
    fi
    if (( db_created )); then database drop || status=1; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if curl -fsS --max-time 2 "$URL/health/ready" >/dev/null 2>&1; then
    printf 'Port %s is already in use.\n' "$port" >&2
    exit 1
fi
if [[ "$suite" == topology ]]; then
    exec 9>/tmp/zt-noc-lab-topology.lock
    flock -w "${ZTNMS_NOC_LAB_WAIT:-0}" 9
    docker exec "$LAB" zt-topo-link status | tee "$SHOTS/lab-links-before.txt"
    if grep -q ' down$' "$SHOTS/lab-links-before.txt"; then
        printf 'The lab already has a link down. Finish that exercise before running this one.\n' >&2
        exit 1
    fi
    docker exec "$LAB" sh -c 'if test -f /state/links.json; then cat /state/links.json; else printf "{}"; fi' > "$work/link-state.json"
fi
"$PY" lab/scripts/gen_lab_topology.py --check
database create
db_created=1
.venv/bin/ztnms migrate > "$SHOTS/migrate.log" 2>&1
"$PY" - <<'PY' > "$work/account"
import asyncio
import runpy

from tests.integration.webtools import PASSWORD, make_user
from ztnms.core.config import Settings
from ztnms.core.roles import UserRole

lab = runpy.run_path("lab/scripts/seed_lab_topo.py")
asyncio.run(lab["seed"]())
print(make_user(Settings(), UserRole.ADMIN, tag="noc"), PASSWORD)
PY
mkdir "$work/import" "$work/ssh"
cp lab/import/lab-topologia.{xlsx,csv} "$work/import/"
if [[ "$suite" == topology ]]; then
    docker cp "$LAB:/keys/hostkeys.csv" "$work/import/lab-topologia-huellas-ssh.csv"
fi

start_api() {
    PYTHONPATH="$1" .venv/bin/uvicorn ztnms.web.app:create_app --factory --host 127.0.0.1 --port "$port" > "$2" 2>&1 &
    api=$!
    pids+=("$api")
    for _ in {1..30}; do
        if curl -fsS "$URL/health/ready" >/dev/null 2>&1; then return; fi
        kill -0 "$api"
        sleep 1
    done
    return 1
}
browser() {
    docker run --rm --pull=never --network host --name "zt-noc-browser-$port" \
        -v "$PWD/tests/browser:/t:ro" -v "$work/import:/import:ro" \
        -v "$PWD/lab/topo/generated:/topo:ro" -v "$work/account:/data/account:ro" -v "$work/ssh:/data/ssh:ro" \
        -v "$SHOTS:/shots" -e "ZTNMS_NOC_MAP_SCALE=${ZTNMS_NOC_MAP_SCALE:-0}" "$IMAGE" bash -eu -c '
            python3 -m pip install -q --break-system-packages playwright==1.49.0
            read -r user pass < <(tail -1 /data/account)
            if [[ "$1" == comparison ]]; then
                python3 -u /t/noc_comparison.py "$2" "$user" "$pass" "$3"
            elif [[ "$1" == access ]]; then
                python3 -u /t/noc_access.py "$2" "$user" "$pass" "$3"
            elif [[ "$1" == ssh ]]; then
                read -r ssh_user ssh_pass < <(tail -1 /data/ssh/account)
                python3 -u /t/ssh_flow.py "$3" "$2" "$ssh_user" "$ssh_pass" /data/ssh /shots
            elif [[ "$1" == topology-live ]]; then
                python3 -u /t/live_topology_flow.py "$2" "$user" "$pass"
            elif [[ "$1" == poller-observability ]]; then
                python3 -u /t/poller_observability.py "$2" "$user" "$pass"
            elif [[ "$1" == named-policy ]]; then
                python3 -u /t/named_policy_flow.py "$2" "$user" "$pass"
            elif [[ "$1" == manual-cli ]]; then
                python3 -u /t/manual_cli_flow.py "$2" "$user" "$pass"
            elif [[ "$1" == diagnostics ]]; then
                python3 -u /t/noc_diagnostics.py "$2" "$user" "$pass"
            elif [[ "$1" == bulk-access ]]; then
                python3 -u /t/access_flow.py "$2" "$user" "$pass"
            else
                python3 -u /t/topo_flow.py "$1" "$2" "$user" "$pass" /shots --verify-alerts
            fi
        ' browser "$1" "$URL" "${2:-}"
}
if [[ -n "${ZTNMS_NOC_BASELINE:-}" ]]; then
    mkdir "$work/baseline"
    git archive "$ZTNMS_NOC_BASELINE" | tar -x -C "$work/baseline"
    start_api "$work/baseline/src" "$SHOTS/api-before.log"
    browser comparison before
    kill "$api"
    wait "$api" || true
    pids=()
fi
start_api "$PWD/src" "$SHOTS/api.log"
if [[ "$suite" == topology-live ]]; then
    exec 9>/tmp/zt-noc-lab-topology.lock
    flock -w "${ZTNMS_NOC_LAB_WAIT:-0}" 9
    "$PY" -m tests.browser.live_topology_seed
    browser topology-live
    exit
fi
if [[ "$suite" == poller-observability ]]; then
    "$PY" -m tests.browser.poller_observability seed
fi
.venv/bin/ztnms run --role worker > "$SHOTS/worker.log" 2>&1 &
pids+=("$!")
.venv/bin/ztnms run --role poller > "$SHOTS/poller.log" 2>&1 &
pids+=("$!")
if [[ "$suite" == poller-observability ]]; then
    browser poller-observability
    exit
fi
if [[ "$suite" == named-policy ]]; then
    browser named-policy
    exit
fi
if [[ "$suite" == manual-cli ]]; then
    "$PY" - <<'PY_CLI'
import asyncio

from sqlalchemy import select

from ztnms.core.cli_credentials import set_chain
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, Site

async def main():
    settings = Settings()
    if not settings.db_name.startswith("ztnms_noc_browser_"):
        raise SystemExit("Expected the temporary browser database")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(nemonico="TXCLI", name="Acceso CLI de laboratorio", cli_method="ssh")
            db.add(site)
            await db.flush()
            cred_id = (await db.execute(
                select(CliCredential.id).where(CliCredential.name == "lab-cli")
            )).scalar_one()
            await set_chain(db, "site", site.id, [cred_id])
            await db.commit()
    finally:
        await engine.dispose()

asyncio.run(main())
PY_CLI
    browser manual-cli
    exit
fi
if [[ "$suite" == sites ]]; then
    bash scripts/test_browser_excel.sh "$SHOTS" "$URL"
    exit
fi
if [[ "$suite" == ssh ]]; then
    "$PY" -m tests.browser.ssh_seed setup-isolated "$work/ssh" > "$work/ssh/account"
    status=0
    if browser ssh 1; then
        "$PY" -m tests.browser.ssh_seed prior-key "$work/ssh"
        browser ssh 2 || status=1
    else
        status=1
    fi
    "$PY" -m tests.browser.access_seed
    browser bulk-access || status=1
    exit "$status"
fi
diagnostics() {
    "$PY" - <<'PY_FIXTURE'
import asyncio

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Policy, Site

async def main():
    settings = Settings()
    assert settings.db_name.startswith("ztnms_noc_browser_")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(nemonico="TXP01", name="Discovery parcial de laboratorio")
            db.add(site)
            await db.flush()
            db.add(Policy(scope="site", site_id=site.id,
                          settings={"catalog_mode": "auto", "discovery_max_pdus": 12}))
            await db.commit()
    finally:
        await engine.dispose()

asyncio.run(main())
PY_FIXTURE
    browser diagnostics
}
if [[ "$suite" == diagnostics ]]; then
    status=0
    diagnostics || status=1
    mkdir -p "$SHOTS/oid"
    bash scripts/test_browser_oid.sh "$SHOTS/oid" "$URL" || status=1
    exit "$status"
fi
browser comparison after
if [[ "$suite" == workflow ]]; then
    status=0
    browser access standalone || status=1
    mkdir -p "$SHOTS/oid" "$SHOTS/interfaces"
    bash scripts/test_browser_oid.sh "$SHOTS/oid" "$URL" || status=1
    bash scripts/test_browser_iface.sh "$SHOTS/interfaces" "$URL" || status=1
    exit "$status"
fi
browser 1
"$PY" -m tests.browser.noc_fast_ports
state_touched=1
"$PY" lab/scripts/lab_link.py down L2
browser 2
"$PY" lab/scripts/lab_link.py up L2
browser 3
browser access topology
