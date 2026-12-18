"""Alarm evaluator benchmark (audit 2026-12-18, M6). LAB ONLY: a scratch database, dropped at the
end; synthetic nodes, no device is contacted.

    uv run python scripts/bench_evaluator.py --items 1000 10000 50000 --out docs/bench/evaluator.md

Each size measures one pass over: new readings with 2 % of the optics in breach (alarms open), the
same readings again (nothing to do) and new healthy readings (alarms close)."""

from __future__ import annotations

import argparse
import asyncio
import os
import platform
import time
from pathlib import Path
from uuid import uuid4

SCRATCH = f"ztnms_bench_{uuid4().hex[:12]}"
os.environ["ZTNMS_DB_NAME"] = SCRATCH

import asyncpg  # noqa: E402
from sqlalchemy import text  # noqa: E402

from ztnms.core.config import Settings  # noqa: E402
from ztnms.core.db import create_engine, create_session_factory  # noqa: E402
from ztnms.core.migrations import upgrade  # noqa: E402
from ztnms.core.modules import MODULES_DIR, load_modules  # noqa: E402
from ztnms.modules.alerting.evaluator import Evaluator  # noqa: E402

PER_NODE = 50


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


FILL = (
    "DELETE FROM alert",
    "DELETE FROM monitored_item",
    "DELETE FROM catalog_item",
    "DELETE FROM node",
    "INSERT INTO site (name) VALUES ('bench') ON CONFLICT DO NOTHING",
    "INSERT INTO node (site_id, mgmt_ip, role, origin, verification, mon_status) "
    "SELECT (SELECT id FROM site WHERE name = 'bench'), "
    "'198.18.0.0'::inet + n, 'pe', 'manual', 'verified', 'up' "
    "FROM generate_series(1, :nodes) n",
    "INSERT INTO catalog_item (node_id, category, metric_key, instance, oid, value_type, "
    "suggested_interval_s) "
    "SELECT nd.id, 'optics', 'optic.rx_power', 'p' || i, '1.3.6.1.' || i, 'gauge', 60 "
    "FROM node nd, generate_series(1, :per) i",
    "INSERT INTO monitored_item (catalog_item_id, interval_s, origin, last_value, last_at, "
    "last_polled_at) SELECT id, 3600, 'manual', "
    "CASE WHEN id % 50 = 0 THEN -35 ELSE -10 END, now(), now() FROM catalog_item",
)


async def one_size(settings: Settings, items: int) -> list[str]:
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    async with factory() as db:
        for sql in FILL:
            await db.execute(text(sql), {"nodes": items // PER_NODE, "per": PER_NODE})
        await db.commit()
        await db.execute(text("ANALYZE"))
    evaluator = Evaluator(factory)
    rows = []
    again = "UPDATE monitored_item SET last_at = now(), last_polled_at = now()"
    healthy = again + ", last_value = -10"
    # the default rule needs a second reading before it opens
    for label, before in (
        ("primera lectura, 2 % sin luz (abren)", None),
        ("misma condición, lectura nueva", again),
        ("sin cambios", None),
        ("lecturas nuevas, todo sano (cierran)", healthy),
    ):
        if before:
            async with factory() as db:
                await db.execute(text(before))
                await db.commit()
        started = time.perf_counter()
        stats = await evaluator.run_once()
        took = time.perf_counter() - started
        rows.append(
            f"| {items} | {label} | {took:.2f} | {stats.items} | {stats.opened} | "
            f"{stats.resolved} | {stats.errors} |"
        )
        print(rows[-1], flush=True)
    await engine.dispose()
    return rows


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--items", type=int, nargs="+", default=[1000, 10000, 50000])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    settings = Settings()
    await admin(settings, f'CREATE DATABASE "{SCRATCH}"')
    try:
        names = sorted(d.name for d in MODULES_DIR.iterdir() if (d / "manifest.py").is_file())
        await asyncio.to_thread(upgrade, settings, load_modules(names))
        rows: list[str] = []
        for items in args.items:
            rows += await one_size(settings, items)
    finally:
        await admin(settings, f'DROP DATABASE "{SCRATCH}" WITH (FORCE)')
    if args.out:
        args.out.write_text(
            "# Evaluador de alarmas: tiempo por pasada\n\n"
            f"`scripts/bench_evaluator.py`, {PER_NODE} ítems por nodo, "
            f"{os.cpu_count()} vCPU ({platform.machine()}), base en el mismo servidor. "
            "Nodos y lecturas sintéticos.\n\n"
            "| Ítems | Pasada | Segundos | Evaluados | Abre | Cierra | Errores |\n"
            "|---:|---|---:|---:|---:|---:|---:|\n" + "\n".join(rows) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    asyncio.run(main())
