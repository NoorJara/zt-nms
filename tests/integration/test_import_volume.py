"""M8/D4: volume. 500, 1,000 and 10,000 synthetic rows through the whole import (read, stage, map
and preview, create) with time and memory measured; the figures are printed (``pytest -s``) and
recorded in docs/bench/import-m8.md. Synthetic data only (198.18.0.0/16 and made-up mnemonics)."""

import asyncio
import io
import os
import resource
import time
import tracemalloc

import openpyxl
import pytest
from sqlalchemy import delete, func, select, text

from tests.integration.webtools import author_id
from ztnms.core import candidates, import_jobs, xlsx_reader
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import ImportJob, ImportUpload, Node, NodeCandidate, Site

HEADER = ["IP", "HOSTNAME", "POP", "VENDOR", "ROL", "LAT", "LON", "COMUNA"]


def workbook(rows: int) -> bytes:
    """``rows`` nodes spread over rows/3 POPs (about 3 devices per POP, like a real network)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(HEADER)
    for i in range(rows):
        pop = f"VZ{i // 3:05d}"[:8]  # VZ00000.. unique per three nodes
        ws.append(
            [
                f"198.{18 + (i >> 16)}.{(i >> 8) & 255}.{i & 255}",
                f"CSG-{i:05d}-XX-LUGAR-{pop}" if i % 5 else f"NODO-SIN-{i}",
                pop if i % 2 else "",  # half come from the column, half from the hostname rule
                "Ericsson" if i % 5 else "Huawei",
                "acceso",
                -33.0 - (i % 100) / 1000,
                -70.0 - (i % 100) / 1000,
                f"Comuna {i % 40}",
            ]
        )
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(
                delete(Node).where(
                    text("host(mgmt_ip) >= '198.18.0.0'") & text("host(mgmt_ip) LIKE '198.1_.%'")
                )
            )
            await db.execute(delete(Site).where(Site.nemonico.like("VZ%")))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "xlsx"))
            await db.execute(delete(ImportJob))
            await db.execute(delete(ImportUpload))
            await db.commit()
    finally:
        await engine.dispose()


async def _measure(settings: Settings, rows: int) -> dict[str, float]:
    data = workbook(rows)
    engine = create_engine(settings, pool_size=3)
    factory = create_session_factory(engine)
    out: dict[str, float] = {"rows": rows, "file_kb": len(data) / 1024}
    tracemalloc.start()
    try:
        t = time.perf_counter()
        sheet = xlsx_reader.read_workbook(data, max_bytes=20 << 20, max_rows=50_000)
        out["read_s"] = time.perf_counter() - t
        async with factory() as db:
            t = time.perf_counter()
            upload = await candidates.stage_upload(db, sheet, user_id=None)
            await db.commit()
            out["stage_s"] = time.perf_counter() - t
        mapping = {"ip": 0, "nombre": 1, "pop": 2, "vendor": 3, "rol": 4, "lat": 5, "lon": 6,
                   "comuna": 7}  # fmt: skip
        async with factory() as db:
            t = time.perf_counter()
            batch, summary = await candidates.preview_mapped(
                db, upload, candidates.ImportOptions(extract=True, mapping=mapping), user_id=None
            )
            await db.commit()
            out["preview_s"] = time.perf_counter() - t
        # a node needs a POP: the rows whose hostname gives none and that have no POP column
        # (every 10th here, "NODO-SIN-n") are invalid instead of going to a holding site
        no_pop = sum(1 for i in range(rows) if i % 10 == 0)
        assert summary["rows"] == rows
        assert summary["pending"] == rows - no_pop
        assert summary["invalid"] == no_pop
        async with factory() as db:
            job = await import_jobs.create_job(
                db, batch, user_id=await author_id(db), discover=False
            )
            await db.commit()
        t = time.perf_counter()
        await import_jobs.claim(factory)
        await import_jobs.run_job(factory, job.id, [], concurrency=5, poll_s=0.01)
        out["create_s"] = time.perf_counter() - t
        async with factory() as db:
            done = await db.get(ImportJob, job.id)
            assert done is not None
            assert done.status == "done"
            assert done.nodes_created == rows - no_pop
            out["pops"] = int(
                (
                    await db.execute(
                        select(func.count()).select_from(Site).where(Site.nemonico.like("VZ%"))
                    )
                ).scalar_one()
            )
        # the same file again: nothing to do (idempotent), and fast
        async with factory() as db:
            sheet2 = xlsx_reader.read_workbook(data, max_bytes=20 << 20, max_rows=50_000)
            up2 = await candidates.stage_upload(db, sheet2, user_id=None)
            t = time.perf_counter()
            _b2, s2 = await candidates.preview_mapped(
                db, up2, candidates.ImportOptions(extract=True, mapping=mapping), user_id=None
            )
            await db.commit()
            out["rerun_preview_s"] = time.perf_counter() - t
            assert s2["pending"] == 0
            assert s2["duplicate"] == rows - no_pop
            assert s2["invalid"] == no_pop
        _cur, peak = tracemalloc.get_traced_memory()
        out["py_peak_mb"] = peak / (1 << 20)
        out["rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        return out
    finally:
        tracemalloc.stop()
        await engine.dispose()


@pytest.mark.parametrize(
    "rows",
    [
        500,
        1_000,
        pytest.param(
            10_000,
            marks=pytest.mark.skipif(
                os.environ.get("ZTNMS_TEST_VOLUME") != "1",
                reason="10,000 rows take ~4 minutes: run it with `make test-volume`",
            ),
        ),
    ],
)
def test_import_volume(settings: Settings, rows: int) -> None:
    asyncio.run(_wipe(settings))
    try:
        r = asyncio.run(_measure(settings, rows))
        print(
            f"\nIMPORT_VOLUME rows={rows} pops={int(r['pops'])} file={r['file_kb']:.0f}KB "
            f"read={r['read_s']:.1f}s stage={r['stage_s']:.1f}s preview={r['preview_s']:.1f}s "
            f"create={r['create_s']:.1f}s rerun_preview={r['rerun_preview_s']:.1f}s "
            f"py_peak={r['py_peak_mb']:.0f}MB rss={r['rss_mb']:.0f}MB"
        )
        # generous ceilings: they catch a quadratic regression, not a slow machine
        total = r["read_s"] + r["stage_s"] + r["preview_s"] + r["create_s"]
        assert total < (60 if rows <= 1_000 else 600)
        assert r["py_peak_mb"] < 800
        assert r["pops"] >= rows // 3 - 1
    finally:
        asyncio.run(_wipe(settings))
