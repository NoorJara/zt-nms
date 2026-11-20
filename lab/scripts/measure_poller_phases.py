#!/usr/bin/env python3
"""Measure the real SNMP reader and PostgreSQL store on the existing lab.

Run from the repo root with .venv/bin/python. The script has its own database
and shares the simulator lock with the Chromium L2 exercise. JSON goes to stdout.
"""

import asyncio
import fcntl
import json
import os
from uuid import uuid4

import asyncpg
from sqlalchemy import text, update

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.migrations import upgrade
from ztnms.core.models import CatalogItem, MonitoredItem
from ztnms.core.modules import load_modules
from ztnms.modules.poller.runner import JobResult, NodeJob
from ztnms.modules.poller.worker import Poller

# The unresponsive address comes first so it can occupy the only slot.
NO_AGENT = "172.31.10.118"
# ifOperStatus instances from the generated overlays (L1, L1 and L3).
PORTS = {NO_AGENT: 1, "172.31.10.110": 16, "172.31.10.111": 10, "172.31.10.113": 4}
ROUNDS = 5
INTERVAL = 60


class MeasuredPoller(Poller):
    """Collect the per-job diagnostic values without increasing the normal logging rate."""

    measurements: list[dict[str, str | int | float | bool]]

    def _record(self, job: NodeJob, res: JobResult) -> None:
        super()._record(job, res)
        self.measurements.append(
            {
                "host": job.host,
                "answered": res.answered,
                "errors": res.errors,
                "samples": len(res.numeric),
                "queue_ms": round(res.queue_ms, 3),
                "read_ms": round(res.read_ms, 3),
                "persist_ms": round(res.persist_ms, 3),
            }
        )


async def measure(settings: Settings) -> dict[str, object]:
    engine = create_engine(settings, pool_size=5)
    sessions = create_session_factory(engine)
    try:
        async with sessions() as db:
            site = await inv.save_site(db, site=None, name="M16 laboratory")
            cred = await inv.save_credential(
                db,
                SecretBox(settings.secret_key),
                credential=None,
                name="lab-huawei",
                version=inv.SnmpVersion.V2C,
                community="zt-huawei",
            )
            for host, ifindex in PORTS.items():
                node = await inv.create_node(
                    db,
                    mgmt_ip=host,
                    site_id=site.id,
                    snmp_credential_id=cred.id,
                )
                item = CatalogItem(
                    node_id=node.id,
                    category="interfaces",
                    metric_key="lab.if_oper",
                    instance=str(ifindex),
                    oid=f"1.3.6.1.2.1.2.2.1.8.{ifindex}",
                    value_type="gauge",
                    suggested_interval_s=INTERVAL,
                    attrs={},
                )
                db.add(item)
                await db.flush()
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id, interval_s=INTERVAL, origin="manual", enabled=True
                    )
                )
            await db.commit()

        records = []
        for cap in (1, 4):
            poller = MeasuredPoller(
                sessions, settings.model_copy(update={"poller_max_inflight": cap})
            )
            for round_id in range(1, ROUNDS + 1):
                # Force a due cohort in this scratch DB. This experiment does not measure cadence.
                async with sessions() as db:
                    await db.execute(update(MonitoredItem).values(last_polled_at=None))
                    await db.commit()
                poller.measurements = []
                if await poller.tick() != len(PORTS):
                    raise RuntimeError("Unexpected number of scheduled jobs")
                await poller.drain()
                if len(poller.measurements) != len(PORTS):
                    raise RuntimeError("Some jobs failed to produce a measurement")
                for row in poller.measurements:
                    expected = row["host"] != NO_AGENT
                    observed = (row["answered"], row["samples"], row["errors"])
                    if observed != (expected, int(expected), int(not expected)):
                        raise RuntimeError(f"Unexpected lab result: {row}")
                    records.append({"cap": cap, "round": round_id, **row})

        async with sessions() as db:
            persisted = await db.scalar(text("SELECT count(*) FROM sample"))
        if persisted != ROUNDS * 2 * (len(PORTS) - 1):
            raise RuntimeError(f"Unexpected number of persisted samples: {persisted}")
        return {
            "interval_s": INTERVAL,
            "timeout_s": settings.poller_timeout_s,
            "retries": settings.poller_retries,
            "persisted_samples": persisted,
            "jobs": records,
        }
    finally:
        await engine.dispose()


async def main() -> None:
    source = Settings()
    if source.db_host not in {"localhost", "127.0.0.1", "::1"}:
        raise SystemExit("This probe requires the local development database.")
    scratch = "ztnms_phase_" + uuid4().hex
    settings = source.model_copy(
        update={
            "db_name": scratch,
            "poller_shard": "0/1",
            "poller_per_node": 1,
            "poller_timeout_s": 3.0,
            "poller_retries": 0,
        }
    )
    admin = await asyncpg.connect(
        host=source.db_host,
        port=source.db_port,
        user=source.db_user,
        password=source.db_password.get_secret_value(),
        database="postgres",
    )
    try:
        await admin.execute(f'CREATE DATABASE "{scratch}"')
        try:
            await asyncio.to_thread(
                upgrade, settings, load_modules(["about", "snmp", "discovery", "poller"])
            )
            print(json.dumps(await measure(settings), indent=2))
        finally:
            await admin.execute(f'DROP DATABASE "{scratch}"')
    finally:
        await admin.close()


if __name__ == "__main__":
    # Same existing lock as the L2 verifiers. Never follow a symlink at that path.
    fd = os.open("/tmp/zt-noc-lab-topology.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)  # noqa: S108
    with os.fdopen(fd, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(main())
