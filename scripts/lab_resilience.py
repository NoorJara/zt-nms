# ruff: noqa: E501, S608, S108
"""Resilience checks of the LIVE development stack against the simulated lab (never production):
collection continuity when the poller and the database restart, an outage of the simulated nodes
(alerts open, recovery resolves them, collection resumes) and a backup restored into a scratch
database. Only ``zt-*`` containers are touched. About 20 minutes.

    make up && make lab-up && uv run python scripts/lab_resilience.py [--report docs/bench/resilience-lab.md]

It adds the lab nodes to the dev database (lab/scripts/seed_lab.py) and activates base + UP interfaces
on them; it removes nothing it did not create."""

import argparse
import asyncio
import subprocess
import time
import urllib.request
from datetime import UTC, datetime

from sqlalchemy import func, select

from ztnms.core import monpolicy
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node

LAB_IPS = ["172.31.10.17", "172.31.10.12", "172.31.10.14", "172.31.10.15", "172.31.10.13"]
RESULTS: list[tuple[bool, str]] = []
READY = "http://127.0.0.1:8480/health/ready"


def check(cond: bool, what: str) -> None:
    RESULTS.append((cond, what))
    print(("PASS " if cond else "FAIL ") + what, flush=True)


def sh(*cmd: str, timeout: int = 300) -> str:
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    return (done.stdout + done.stderr).strip()


def psql(sql: str, db: str = "ztnms") -> str:
    return sh("docker", "exec", "zt-db", "psql", "-U", "ztnms", "-d", db, "-tAc", sql)


def ready() -> bool:
    try:
        with urllib.request.urlopen(READY, timeout=5) as r:
            return bool(r.status == 200)
    except Exception:
        return False


ELAPSED = 0.0  # seconds the last successful wait took (reported in the checks)


def wait(cond, seconds: int, what: str, step: int = 10) -> bool:  # type: ignore[no-untyped-def]
    global ELAPSED
    start = time.monotonic()
    end = start + seconds
    while time.monotonic() < end:
        if cond():
            ELAPSED = time.monotonic() - start
            return True
        time.sleep(step)
    print(f"  (timeout waiting for: {what})", flush=True)
    return False


def samples_after(t0: datetime) -> int:
    return int(psql(f"select count(*) from sample where time > '{t0.isoformat()}'") or 0)


def max_gap_s(t_from: datetime, t_to: datetime) -> tuple[float, int]:
    """Largest silence between consecutive samples of the same item, counting only the items that
    have samples on both sides of the window: (seconds, items measured)."""
    rows = psql(
        "select max(gap), count(*) from (select item_id, max(g) gap from (select item_id, "
        "extract(epoch from time - lag(time) over (partition by item_id order by time)) g "
        f"from sample where time > '{t_from.isoformat()}' and time < '{t_to.isoformat()}') x "
        "group by item_id) y"
    )
    gap, n = ([*rows.split("|"), "0", "0"])[:2]
    return (float(gap or 0), int(n or 0))


async def activate() -> int:
    settings = Settings()
    engine = create_engine(settings, pool_size=2)
    try:
        async with create_session_factory(engine)() as db:
            ids = [
                i
                for (i,) in (
                    await db.execute(select(Node.id).where(func.host(Node.mgmt_ip).in_(LAB_IPS)))
                ).all()
            ]
            rules = [
                monpolicy.RuleView("base", monpolicy.Match(select="recommended"), None),
                monpolicy.RuleView(
                    "interfaces",
                    monpolicy.Match(select="all", only=["estado", "trafico"], only_up=True),
                    None,
                ),
            ]
            await monpolicy.apply_rules(db, rules, ids, user_id=None)
            await db.commit()
            count = (
                select(func.count())
                .select_from(MonitoredItem)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .where(CatalogItem.node_id.in_(ids))
            )
            return int((await db.execute(count)).scalar_one())
    finally:
        await engine.dispose()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default="")
    args = ap.parse_args()
    started = datetime.now(UTC)
    check(ready(), "the live stack is ready (/health/ready 200)")
    check(
        "healthy" in sh("docker", "inspect", "-f", "{{.State.Health.Status}}", "zt-lab-snmpsim"),
        "the simulated lab (zt-lab-snmpsim) is healthy",
    )

    # 1. the lab nodes are added, discovered and monitored by the live worker and poller
    print(
        sh(
            "uv",
            "run",
            "python",
            "lab/scripts/seed_lab.py",
            "--add-nodes",
            "--only",
            ",".join(LAB_IPS),
        ).splitlines()[-1]
        if True
        else ""
    )
    inl = ",".join(f"'{i}'" for i in LAB_IPS)
    done = wait(
        lambda: (
            int(
                psql(
                    f"select count(*) from node where host(mgmt_ip) in ({inl}) and status = 'ok' and last_discovery_at is not null"
                )
                or 0
            )
            >= len(LAB_IPS)
        ),
        420,
        "discovery of the lab nodes",
    )
    check(
        done,
        "the live worker identified and discovered the 5 lab nodes (Huawei, Cisco, Raisecom, Ericsson, generic)",
    )
    items = asyncio.run(activate())
    check(items > 20, f"base + UP interfaces activated on them ({items} items)")
    t_first = datetime.now(UTC)
    poll = int(
        psql(
            "select coalesce(percentile_cont(0.5) within group (order by mi.interval_s), 60)::int "
            "from monitored_item mi join catalog_item ci on ci.id = mi.catalog_item_id "
            f"join node n on n.id = ci.node_id where host(n.mgmt_ip) in ({inl}) and mi.enabled"
        )
        or 60
    )  # the usual interval of the activated items (most are not 60 s)
    print(f"  (usual interval of the activated items: {poll} s)", flush=True)
    check(
        wait(lambda: samples_after(t_first) >= int(items * 0.9), 2 * poll + 120, "first samples"),
        "the live poller collects samples of the activated items",
    )

    # 2. the poller restarts: the collection continues
    wait(lambda: samples_after(t_first) >= int(items * 1.8), 3 * poll + 120, "second round")
    sh("docker", "restart", "zt-poller")
    check(
        wait(
            lambda: (
                "healthy" in sh("docker", "inspect", "-f", "{{.State.Health.Status}}", "zt-poller")
            ),
            120,
            "poller healthy",
        ),
        "zt-poller restarted and is healthy",
    )
    t_post = datetime.now(UTC)
    check(
        wait(
            lambda: samples_after(t_post) >= items // 2,
            2 * poll + 120,
            "samples after the poller restart",
        ),
        f"collection resumed after the poller restart ({ELAPSED:.0f} s)",
    )
    gap, n = max_gap_s(t_first, datetime.now(UTC))
    interval = poll
    check(
        gap <= 2 * interval + 60,
        f"no item stayed silent more than 2 intervals across the restart (largest silence {gap:.0f} s, {n} items, interval ≤ {interval} s)",
    )
    dups = int(
        psql(
            "select count(*) from (select item_id, time from sample group by 1,2 having count(*) > 1) d"
        )
        or 0
    )
    check(dups == 0, "no duplicated samples after the restart")

    # 3. the database restarts: the stack recovers by itself
    t_db = datetime.now(UTC)
    sh("docker", "restart", "zt-db")
    check(
        wait(ready, 240, "ready after the database restart", 5),
        "/health/ready returns to 200 after the database restarted",
    )
    check(
        wait(
            lambda: samples_after(t_db) >= items // 2,
            3 * poll + 120,
            "samples after the database restart",
        ),
        f"collection resumed by itself after the database restart (no manual action) ({ELAPSED:.0f} s)",
    )

    # 4. an outage of the simulated nodes: alerts open, recovery resolves them
    resolved_before = int(psql("select count(*) from alert where state = 'resolved'") or 0)
    sh("docker", "stop", "zt-lab-snmpsim")
    t_out = datetime.now(UTC)
    opened = wait(
        lambda: (
            int(
                psql(
                    f"select count(*) from alert where state <> 'resolved' and opened_at > '{t_out.isoformat()}'"
                )
                or 0
            )
            > 0
        ),
        900,
        "outage alerts",
        15,
    )
    check(opened, f"the outage opens alerts (nodes down / no data) after {ELAPSED:.0f} s")
    nodes_down = int(
        psql(f"select count(*) from node where host(mgmt_ip) in ({inl}) and mon_status = 'down'")
        or 0
    )
    check(nodes_down >= 1, f"nodes are shown as down ({nodes_down} of {len(LAB_IPS)})")
    sh("docker", "start", "zt-lab-snmpsim")
    t_back = datetime.now(UTC)
    check(
        wait(
            lambda: (
                "healthy"
                in sh("docker", "inspect", "-f", "{{.State.Health.Status}}", "zt-lab-snmpsim")
            ),
            180,
            "lab healthy",
        ),
        "the simulated lab is back",
    )
    check(
        wait(
            lambda: samples_after(t_back) >= items // 2, 4 * poll + 120, "samples after the outage"
        ),
        f"collection resumes by itself after the outage ({ELAPSED:.0f} s)",
    )
    check(
        wait(
            lambda: (
                int(
                    psql(
                        f"select count(*) from node where host(mgmt_ip) in ({inl}) and mon_status = 'down'"
                    )
                    or 0
                )
                == 0
            ),
            900,
            "nodes up again",
            15,
        ),
        f"the nodes return to up ({ELAPSED:.0f} s)",
    )
    check(
        wait(
            lambda: (
                int(
                    psql(
                        f"select count(*) from alert where state <> 'resolved' and opened_at > '{t_out.isoformat()}'"
                    )
                    or 0
                )
                == 0
            ),
            900,
            "alerts resolved",
            15,
        ),
        f"the outage alerts resolve by themselves on recovery ({ELAPSED:.0f} s)",
    )
    check(
        int(psql("select count(*) from alert where state = 'resolved'") or 0) > resolved_before,
        "the resolution is recorded (history kept)",
    )

    # 5. backup now, restore into a scratch database, compare
    counts = psql(
        "select (select count(*) from node), (select count(*) from site), (select count(*) from catalog_item), (select count(*) from monitored_item), (select count(*) from app_user)"
    )
    sh(
        "uv",
        "run",
        "python",
        "-c",
        "import asyncio\nfrom ztnms.core import backups\nfrom ztnms.core.config import Settings\nfrom ztnms.core.db import create_engine, create_session_factory\nasync def m():\n    e = create_engine(Settings(), pool_size=1)\n    async with create_session_factory(e)() as db:\n        await backups.request_backup(db, None)\n        await db.commit()\n    await e.dispose()\nasyncio.run(m())",
    )
    ok = wait(
        lambda: (
            "manual" in sh("docker", "exec", "zt-backup", "sh", "-c", "ls -t /backups | head -1")
        ),
        180,
        "manual backup file",
        5,
    )
    newest = sh("docker", "exec", "zt-backup", "sh", "-c", "ls -t /backups | head -1")
    check(ok and newest.endswith(".dump"), f"«Respaldar ahora» produced a dump ({newest})")
    psql("drop database if exists ztnms_restore_check", "postgres")
    psql("create database ztnms_restore_check", "postgres")
    sh("docker", "cp", f"zt-backup:/backups/{newest}", "/tmp/zt-resilience.dump")
    sh("docker", "cp", "/tmp/zt-resilience.dump", "zt-db:/tmp/zt-resilience.dump")
    sh(
        "docker",
        "exec",
        "zt-db",
        "pg_restore",
        "-U",
        "ztnms",
        "-d",
        "ztnms_restore_check",
        "--no-owner",
        "/tmp/zt-resilience.dump",
        timeout=600,
    )
    restored = psql(
        "select (select count(*) from node), (select count(*) from site), (select count(*) from catalog_item), (select count(*) from monitored_item), (select count(*) from app_user)",
        "ztnms_restore_check",
    )
    a, b = [int(x) for x in counts.split("|")], [int(x) for x in restored.split("|")]
    check(
        all(y >= x - 1 for x, y in zip(a, b, strict=True)) and b[0] >= len(LAB_IPS),
        f"the restored copy has the inventory (live {a} · restored {b}: nodes, sites, catalog, monitored, users)",
    )
    sh("docker", "exec", "zt-db", "rm", "-f", "/tmp/zt-resilience.dump")
    psql("drop database ztnms_restore_check", "postgres")

    failed = [w for ok_, w in RESULTS if not ok_]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(
                f"# Resiliencia en el laboratorio\n\nGenerado {started:%Y-%m-%d %H:%M} UTC en `servidor-lab` (stack de desarrollo + laboratorio simulado, no producción).\n\n"
            )
            for ok_, w in RESULTS:
                fh.write(f"- {'✅' if ok_ else '❌'} {w}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
