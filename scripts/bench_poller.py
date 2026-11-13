# ruff: noqa: E501  (the Markdown report is a long literal)
"""Poller benchmark (M6, ADR-035). LAB ONLY.

Starts the temporary 50-node simulator of bench_snmp.py, creates the nodes with 20 active items each
in a SCRATCH database (``ztnms_bench``, dropped at the end) and runs the real poller for N cycles of
``--interval`` seconds, measuring per-cycle lag, job duration, errors and the process CPU/RSS.

    uv run python scripts/bench_poller.py [--nodes 50] [--interval 60] [--cycles 5] [--out FILE.md]

The M6 goal is "50 nodes at 60 s with no lag for 1 h": use ``--cycles 60`` for the full run."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import platform
import resource
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SCRATCH = "ztnms_bench"
os.environ["ZTNMS_DB_NAME"] = SCRATCH
os.environ.setdefault("ZTNMS_DB_HOST", "127.0.0.1")

spec = importlib.util.spec_from_file_location("bench_snmp", ROOT / "scripts" / "bench_snmp.py")
if spec is None or spec.loader is None:
    raise SystemExit("cannot load scripts/bench_snmp.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

import asyncpg  # noqa: E402
from sqlalchemy import text  # noqa: E402

from ztnms.core import inventory as inv  # noqa: E402
from ztnms.core.config import Settings  # noqa: E402
from ztnms.core.crypto import SecretBox  # noqa: E402
from ztnms.core.db import create_engine, create_session_factory  # noqa: E402
from ztnms.core.migrations import upgrade  # noqa: E402
from ztnms.core.models import CatalogItem, MonitoredItem  # noqa: E402
from ztnms.core.modules import load_modules  # noqa: E402
from ztnms.modules.poller.worker import Poller  # noqa: E402


def numeric_oids(root: Path, candidates: list[str]) -> list[str]:
    """Keep only OIDs whose recorded value is numeric (a gauge of text would be a bench error)."""
    numeric = {
        "2",
        "65",
        "66",
        "67",
        "70",
    }  # snmprec: Integer, Counter32, Gauge32, TimeTicks, Counter64
    keep: set[str] = set()
    for rec in root.rglob("*.snmprec"):
        for line in rec.read_text(errors="replace").splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3 and parts[1] in numeric:
                keep.add(parts[0])
    return [o for o in candidates if o in keep]


async def admin(settings: Settings, sql: str) -> None:
    conn = await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        database="postgres",
    )
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


async def main(args: argparse.Namespace) -> int:
    settings = Settings()
    await admin(settings, f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)')
    await admin(settings, f'CREATE DATABASE "{SCRATCH}"')
    workdir = Path(tempfile.mkdtemp(prefix="zt-bench-poller-"))
    try:
        await asyncio.to_thread(
            upgrade, settings, load_modules(["about", "snmp", "discovery", "poller"])
        )  # alembic runs its own loop
        nodes = bench.start_lab(args.nodes, workdir)
        await bench.wait_ready(nodes)
        engine = create_engine(settings, pool_size=10)
        fac = create_session_factory(engine)
        box = SecretBox(settings.secret_key)
        async with fac() as db:
            site = await inv.save_site(db, site=None, name="bench")
            for ip, community, _user, oids in nodes:
                cred = await inv.save_credential(
                    db,
                    box,
                    credential=None,
                    name=f"b-{community}",
                    version=inv.SnmpVersion.V2C,
                    community=community,
                )
                node = await inv.create_node(
                    db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE,
                    snmp_credential_id=cred.id,
                )  # fmt: skip
                for n, oid in enumerate(numeric_oids(args.recording_root, oids)):
                    ci = CatalogItem(
                        node_id=node.id, category="base", metric_key=f"bench.m{n}", instance=str(n),
                        oid=oid, value_type="gauge", suggested_interval_s=args.interval, attrs={},
                    )  # fmt: skip
                    db.add(ci)
                    await db.flush()
                    db.add(
                        MonitoredItem(
                            catalog_item_id=ci.id, interval_s=args.interval, enabled=True,
                            origin="manual",
                        )
                    )  # fmt: skip
            await db.commit()
        poller = Poller(fac, settings)
        started = time.monotonic()
        cpu0 = time.process_time()
        lags: list[float] = []
        durations: list[float] = []
        errors = samples = 0
        ticks = 0
        while time.monotonic() - started < args.cycles * args.interval:
            t0 = time.monotonic()
            await poller.tick()
            ticks += 1
            await asyncio.sleep(max(0.0, 2.0 - (time.monotonic() - t0)))
        await poller.drain()
        await poller.flush_stats()
        async with fac() as db:
            rows = (
                await db.execute(
                    text("SELECT lag_s, duration_ms, errors, samples FROM poller_cycle ORDER BY at")
                )
            ).all()
            total = (await db.execute(text("SELECT count(*) FROM sample"))).scalar_one()
        for lag, dur, err, smp in rows:
            lags.append(float(lag))
            durations.append(float(dur))
            errors += int(err)
            samples += int(smp)
        async with fac() as db:
            kinds = (
                await db.execute(
                    text(
                        "SELECT COALESCE(last_error, 'ok') AS e, count(*) FROM monitored_item "
                        "GROUP BY 1 ORDER BY 2 DESC LIMIT 6"
                    )
                )
            ).all()
        breakdown = "; ".join(f"{e}: {n}" for e, n in kinds)
        elapsed = time.monotonic() - started
        cpu = (time.process_time() - cpu0) / elapsed * 100
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        async with fac() as db:
            n_items = (await db.execute(text("SELECT count(*) FROM monitored_item"))).scalar_one()
        expected = n_items * args.cycles
        sample_pct = 100 * total / max(expected, 1)
        report = f"""# Poller benchmark (M6)

Generado {datetime.now(UTC):%Y-%m-%d %H:%M} UTC en `{platform.node()}` (laboratorio, no producción).

- Nodos simulados: **{args.nodes}** con **{n_items}** ítems activos en total (snmpsim, una sesión SNMP v2c por nodo y ronda)
- Intervalo: **{args.interval} s**, rondas: **{args.cycles}** ({elapsed / 60:.1f} min)
- Muestras escritas: **{total}** de ~{expected} esperadas ({sample_pct:.0f} %);
  errores de lectura: **{errors}**
- Último estado de los ítems: {breakdown}
- Atraso máximo (segundos de retraso respecto del vencimiento de un ítem):
  **{max(lags, default=0):.1f} s** (mediana {statistics.median(lags) if lags else 0:.1f} s)
- Duración media de la lectura de un nodo: **{statistics.mean(durations) if durations else 0:.0f} ms**
- Proceso del poller (este benchmark): CPU media **{cpu:.1f} %** de un núcleo, RSS máx. **{rss:.0f} MB**

El objetivo de M6 es 50 nodos a 60 s sin atraso durante 1 h (`--cycles 60`). Una corrida corta valida
la mecánica y el orden de magnitud; no sustituye a la corrida larga.
"""
        Path(args.out).write_text(report, encoding="utf-8")
        print(report)
        await engine.dispose()
        return 0
    finally:
        bench.stop_lab()
        await admin(settings, f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)')


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, default=50)
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--cycles", type=int, default=5)
    ap.add_argument("--out", default="docs/bench/poller-m6.md")
    ap.add_argument("--recording-root", type=Path, default=ROOT / "lab" / "recordings")
    sys.exit(asyncio.run(main(ap.parse_args())))
