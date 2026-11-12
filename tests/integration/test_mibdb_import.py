"""Importing vendor MIBs from the web (files, ZIP, server folder), compiled by the worker task:
report per module, waiting modules recompiled when their dependency arrives, path safety, API."""

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from tests.unit.test_mib_compiler import ACME_SMI, ACME_SYS, BROKEN, NEEDS_MISSING
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.mibdb.imports import MibdbSettings, claim_next, process_import
from ztnms.modules.mibdb.models import MibImport, MibModule, MibSource
from ztnms.modules.mibdb.resolver import clear_cache
from ztnms.modules.mibdb.store import load_builtin

ACME_TC = """ACME-TC-MIB DEFINITIONS ::= BEGIN
IMPORTS TEXTUAL-CONVENTION FROM SNMPv2-TC Integer32 FROM SNMPv2-SMI;
AcmeDbm ::= TEXTUAL-CONVENTION DISPLAY-HINT "d-2" STATUS current DESCRIPTION "dBm x100"
    SYNTAX Integer32
END
"""
ACME = ("ACME-SMI", "ACME-SYSTEM-MIB", "ACME-OPTICS-MIB", "ACME-BROKEN-MIB", "ACME-TC-MIB")


async def _reset_acme(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        factory = create_session_factory(engine)
        await load_builtin(factory, None)
        async with factory() as db:
            await db.execute(delete(MibModule).where(MibModule.name.in_(ACME)))
            await db.execute(delete(MibSource).where(MibSource.module_name.in_(ACME)))
            await db.execute(delete(MibImport).where(MibImport.status.in_(("pending", "running"))))
            await db.commit()
    finally:
        await engine.dispose()


async def _drain(settings: Settings, import_dir: Path) -> list[MibImport]:
    """What the worker does when woken up: compile every queued import."""
    engine = create_engine(settings, pool_size=2)
    done: list[MibImport] = []
    try:
        factory = create_session_factory(engine)
        while (imp_id := await claim_next(factory)) is not None:
            await process_import(factory, imp_id, MibdbSettings(import_dir=str(import_dir)))
            async with factory() as db:
                imp = await db.get(MibImport, imp_id)
                assert imp is not None
                done.append(imp)
    finally:
        await engine.dispose()
    return done


async def _sources(settings: Settings) -> dict[str, MibSource]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(select(MibSource).where(MibSource.module_name.in_(ACME)))
            return {s.module_name: s for s in rows.scalars()}
    finally:
        await engine.dispose()


@pytest.fixture
def import_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "import"
    (root / "acme" / "tc").mkdir(parents=True)
    (root / "acme" / "tc" / "acme-tc.txt").write_text(ACME_TC)
    monkeypatch.setenv("ZTNMS_MIBDB_IMPORT_DIR", str(root))
    return root


@pytest.fixture
def web(settings: Settings, import_dir: Path) -> Iterator[TestClient]:
    cleanup(settings)
    run(_reset_acme(settings))
    clear_cache()
    with client_for(settings, load_modules(["about", "mibdb"])) as c:
        yield c
    run(_reset_acme(settings))
    cleanup(settings)


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_import_zip_then_missing_dependency_from_a_server_folder(
    web: TestClient, settings: Settings, import_dir: Path
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    archive = _zip(
        {
            "acme/acme-smi.txt": ACME_SMI,
            "acme/sys.my": ACME_SYS,
            "acme/optics.mib": NEEDS_MISSING,
            "acme/broken.mib": BROKEN,
            "acme/readme.pdf": "%PDF",
        }
    )
    r = web.post(
        "/m/mibdb/imports/upload",
        data={"csrf_token": token},
        files={"files": ("acme-mibs.zip", archive, "application/zip")},
    )
    assert r.status_code == 303, r.text
    (first,) = run(_drain(settings, import_dir))
    assert first.status == "done", first.error
    s = first.summary
    assert (s["modules"], s["compiled"], s["failed"]) == (4, 2, 1)
    assert s["partial"] + s["missing"] == 1
    problems = {p["module"]: p for p in s["problems"]}
    assert problems["ACME-OPTICS-MIB"]["missing"] == ["ACME-TC-MIB"]
    assert problems["ACME-BROKEN-MIB"]["status"] == "failed"
    page = web.get(f"/m/mibdb/imports/{first.id}").text
    assert "ACME-TC-MIB" in page
    assert "ACME-BROKEN-MIB" in page

    # The missing TC arrives from a server folder: the waiting module is recompiled by itself.
    imports = web.get("/m/mibdb/imports").text
    assert "acme/tc" in imports  # folder offered by the form
    r = web.post("/m/mibdb/imports/folder", data={"csrf_token": token, "folder": "acme/tc"})
    assert r.status_code == 303, r.text
    (second,) = run(_drain(settings, import_dir))
    assert second.status == "done", second.error
    sources = run(_sources(settings))
    assert sources["ACME-OPTICS-MIB"].status == "compiled"
    assert sources["ACME-TC-MIB"].status == "compiled"
    assert sources["ACME-BROKEN-MIB"].status == "failed"

    # resolution through the API, with the TC's display hint inherited
    clear_cache()
    rx = web.get("/api/v1/mibdb/resolve", params={"oid": "1.3.6.1.4.1.99999.3.0"}).json()
    assert rx["label"] == "ACME-OPTICS-MIB::acmeRx.0"
    assert rx["display_hint"] == "d-2"
    state = web.get("/api/v1/mibdb/resolve", params={"name": "ACME-SYSTEM-MIB::acmeState.0"})
    assert state.json()["oid"] == "1.3.6.1.4.1.99999.2.0"
    assert state.json()["enum"] == {"normal": 1, "fault": 2}

    # re-importing the same ZIP changes nothing
    web.post(
        "/m/mibdb/imports/upload",
        data={"csrf_token": token},
        files={"files": ("acme-mibs.zip", archive, "application/zip")},
    )
    (third,) = run(_drain(settings, import_dir))
    assert third.summary["unchanged"] == 3


def test_folder_must_stay_inside_the_import_dir(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    for bad in ("../", "/etc", "acme/../../etc", "no-existe"):
        r = web.post("/m/mibdb/imports/folder", data={"csrf_token": token, "folder": bad})
        assert r.status_code == 400, bad


def test_permissions_and_search(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.OPERATOR))
    assert web.get("/m/mibdb/imports").status_code == 403
    page = web.get("/m/mibdb/", params={"q": "1.3.6.1.2.1.2.2.1.8.4"})
    assert page.status_code == 200
    assert "IF-MIB::ifOperStatus.4" in page.text
    assert "lowerLayerDown(7)" in page.text
    batch = web.post("/api/v1/mibdb/resolve", json={"oids": ["1.3.6.1.2.1.1.5.0", "x"]}).json()
    assert batch["results"]["1.3.6.1.2.1.1.5.0"]["label"] == "SNMPv2-MIB::sysName.0"
    assert "error" in batch["results"]["x"]
