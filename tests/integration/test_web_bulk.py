"""Bulk add through the web: a CSV of 50 lab nodes (temporary snmpsim container) is previewed,
duplicates and errors are detected, nothing is added before confirming, and every added node goes
through the onboarding pipeline."""

import asyncio
import re
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_web_discovery import add_node, create_credential, create_site
from tests.integration.webtools import PREFIX, cleanup, client_for, drain, login, make_user, run
from ztnms.core import pipeline
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.inventory import SnmpVersion, profile_from_fields
from ztnms.core.models import Node
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.snmp.client import SnmpClient

ROOT = Path(__file__).resolve().parents[2]
CONTAINER = "zt-lab-bulk"
COMMUNITY = "zt-bulk"
N = 50
RECORDINGS = [
    "synthetic/huawei-atn-sim.snmprec",
    "librenms/vrp_ne8000-m8.snmprec",
    "librenms/raisecom-ros.snmprec",
    "synthetic/generic-linux.snmprec",
    "librenms/iosxe_asr920.snmprec",
]


def _ip(i: int) -> str:
    return f"172.31.10.{40 + i}"


async def _wait_ready() -> None:
    deadline = time.monotonic() + 240
    pending = list(range(N))
    while pending and time.monotonic() < deadline:
        still = []
        for i in pending:
            profile = profile_from_fields(
                name="ready", version=SnmpVersion.V2C, community=f"{COMMUNITY}-{i:02d}"
            )
            try:
                async with SnmpClient(_ip(i), profile, timeout=1, retries=0) as c:
                    await c.get(["1.3.6.1.2.1.1.2.0"])
            except Exception:
                still.append(i)
        pending = still
        if pending:
            await asyncio.sleep(3)
    if pending:
        pytest.fail(f"temporary lab nodes not ready: {pending[:5]}… (is `make lab-up` running?)")


@pytest.fixture(scope="module")
def fifty_nodes(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """50 temporary simulated nodes on zt-lab-sim (172.31.10.40-89), like `make bench-snmp`."""
    conf = tmp_path_factory.mktemp("bulk") / "nodes.conf"
    conf.write_text(
        "".join(
            f"{_ip(i)} {COMMUNITY}-{i:02d} {RECORDINGS[i % len(RECORDINGS)]}\n" for i in range(N)
        )
    )
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)  # noqa: S603, S607
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER,
            "--network",
            "zt-lab-sim",
            "--ip",
            "172.31.10.8",
            "--cap-add",
            "NET_ADMIN",
            "-v",
            f"{ROOT / 'lab' / 'recordings'}:/recordings:ro",
            "-v",
            f"{conf}:/etc/zt-lab/nodes.conf:ro",
            "zt-lab/snmpsim:1.2.2",
        ],
        check=True,
        capture_output=True,
    )
    try:
        asyncio.run(_wait_ready())
        yield
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)  # noqa: S603, S607


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


async def _queue_discovery(settings: Settings, site_id: int) -> int:
    """What the import job does after creating the nodes (the worker, in production): queue the full
    onboarding of every node of the batch's POP."""
    engine = create_engine(settings, pool_size=2)
    try:
        async with create_session_factory(engine)() as db:
            stages = load_modules(["about", "snmp", "discovery"]).pipeline_stages
            ids = (await db.execute(select(Node.id).where(Node.site_id == site_id))).scalars().all()
            for node_id in ids:
                await pipeline.enqueue(db, node_id, stages)
            await db.commit()
            return len(ids)
    finally:
        await engine.dispose()


def test_csv_of_50_lab_nodes_with_preview_and_duplicates(
    web: TestClient, settings: Settings, fifty_nodes: None
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    creds = [
        create_credential(
            web, token, f"{PREFIX}bulk-{i:02d}", version="v2c", community=f"{COMMUNITY}-{i:02d}"
        )
        for i in range(N)
    ]
    site = create_site(web, token, f"{PREFIX}Sitio masivo")
    # already a node -> duplicate in the CSV
    existing = add_node(web, token, _ip(0), site, creds[0])
    assert existing

    lines = ["ip,nombre,sitio,rol,vendor,modelo,perfil"]
    for i in range(N):
        hint = "Huawei" if i % len(RECORDINGS) < 2 else ""
        lines.append(
            f"{_ip(i)},nodo-{i:02d},{PREFIX}Sitio masivo,acceso,{hint},,{PREFIX}bulk-{i:02d}"
        )
    lines.append(f"{_ip(5)},repetido,{PREFIX}Sitio masivo,acceso,,,{PREFIX}bulk-05")  # repeated IP
    lines.append(f"999.1.1.1,malo,{PREFIX}Sitio masivo,acceso,,,")  # invalid IP
    lines.append(f"172.31.10.200,sin-sitio,{PREFIX}No existe,acceso,,,")  # unknown site
    r = web.post(
        "/m/discovery/bulk",
        data={"csrf_token": token, "role": "otro"},
        files={"file": ("nodos.csv", "\n".join(lines).encode(), "text/csv")},
    )
    assert r.status_code == 303, r.text
    preview_url = r.headers["location"]
    page = web.get(preview_url).text
    assert f"<strong>{N - 1}</strong> por agregar" in page
    assert "<strong>2</strong> duplicados" in page
    assert "<strong>2</strong> con error" in page
    assert "ya existe un nodo con esa IP" in page
    assert "IP repetida (línea 7)" in page
    assert "no existe" in page
    # nothing was added by the preview
    nodes_page = web.get(f"/inventory/nodes?site={site}").text
    assert nodes_page.count('href="/inventory/nodes/') - nodes_page.count("/catalog") == 1

    base = preview_url.split("?")[0]
    r = web.post(f"{base}/confirm", data={"csrf_token": token})
    assert r.status_code == 303, r.text
    assert run(_drain_jobs(settings)) == ["done"]  # the import runs in the background
    completed = web.get(r.headers["location"]).text
    assert f"{N - 1}</strong> nodos creados" in completed
    assert 'aria-current="step"' not in completed
    assert "Este lote solo crea nodos" in completed
    assert f'href="{base}/review"' not in completed
    run(_queue_discovery(settings, site))  # every node goes through the full discovery
    drain(settings)
    nodes_page = web.get(f"/inventory/nodes?site={site}").text
    assert nodes_page.count("status-ok") == N
    assert nodes_page.count("stage-ok") == N
    assert len(re.findall(r"\d+ ítems", nodes_page)) == N
    # confirming twice adds nothing
    assert web.post(f"{base}/confirm", data={"csrf_token": token}).status_code == 400


def test_pasted_list_with_defaults_and_discard(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    web.cookies.clear()
    admin = login(web, make_user(settings, UserRole.ADMIN))
    site = create_site(web, admin, f"{PREFIX}Sitio lista")
    r = web.post(
        "/m/discovery/bulk",
        data={
            "csrf_token": admin,
            "list": "198.18.230.1\n198.18.230.2\n",
            "site_id": str(site),
            "role": "PE",
        },
    )
    assert r.status_code == 303
    page = web.get(r.headers["location"]).text
    assert "<strong>2</strong> por agregar" in page
    r = web.post(f"{r.headers['location'].split('?')[0]}/discard", data={"csrf_token": admin})
    assert r.status_code == 303
    assert 'href="/inventory/nodes/' not in web.get(f"/inventory/nodes?site={site}").text
    bad = web.post(
        "/m/discovery/bulk", data={"csrf_token": admin, "list": "ip,community\n1.1.1.1,x"}
    )
    assert bad.status_code == 400
    assert token
    web.cookies.clear()
    login(web, make_user(settings, UserRole.VIEWER))
    assert web.get("/m/discovery/bulk").status_code == 403
