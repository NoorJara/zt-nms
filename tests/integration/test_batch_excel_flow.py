# ruff: noqa: F811, E501
"""The Excel route end to end, from Inventario: cargar Excel → asignar columnas → revisar y confirmar →
escanear → elegir qué monitorear en masa. The headers are the ones of the real inventory
(EQUIPO_IP, EQUIPO_NOMBRE, EQUIPO_MPU, EQUIPO_REGION, EQUIPO_POP) over the lab nodes (snmpsim,
172.31.10.30-79). Nothing about monitoring is chosen before the scan, and the scan activates nothing."""

import io
import re

import openpyxl
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.test_batch_flow import _counts, _ids_by_ip, _site_of
from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_web_bulk import (  # noqa: F401 - fixtures
    COMMUNITY,
    _ip,
    _queue_discovery,
    fifty_nodes,
    web,
)
from tests.integration.test_web_discovery import create_credential
from tests.integration.webtools import PREFIX, csrf_from, drain, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site
from ztnms.core.roles import UserRole

HEADER = ["EQUIPO_IP", "EQUIPO_NOMBRE", "EQUIPO_MPU", "EQUIPO_REGION", "EQUIPO_POP", "PERFIL"]
POP = "TXW01"
REGION = "Región de Prueba"


def _workbook(indexes: list[int]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(HEADER)
    for i in indexes:
        ws.append(
            [_ip(i), f"CSG-{i:04d}-XX-LAB-TXW{i}", f"MPU-{i}", REGION, POP, f"{PREFIX}xl-{i:02d}"]
        )
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def _wipe(settings: Settings, ips: list[str]) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).in_(ips)))
            await db.execute(delete(Site).where(Site.nemonico == POP))
            await db.commit()
    finally:
        await engine.dispose()


async def _stored(settings: Settings, ip: str) -> tuple[str | None, str | None, str | None]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node, site = (
                await db.execute(
                    select(Node, Site)
                    .join(Site, Site.id == Node.site_id)
                    .where(func.host(Node.mgmt_ip) == ip)
                )
            ).one()
            return (
                node.display_name,
                site.nemonico,
                site.region,
            )  # the imported name is the operator's
    finally:
        await engine.dispose()


def _selected(page: str, name: str) -> str | None:
    """The header of the column selected in ``map_<name>`` (what the screen proposes)."""
    sel = re.search(rf'<select name="map_{name}">(.*?)</select>', page, re.S)
    assert sel, name
    chosen = re.search(r'<option value="(\d+)" selected>([^<]*)</option>', sel.group(1))
    return chosen.group(2) if chosen else None


def test_excel_route_from_inventario_scan_then_choose_what_to_monitor(
    web: TestClient, settings: Settings, fifty_nodes: None
) -> None:
    idx = [20, 21, 22]
    ips = [_ip(i) for i in idx]
    run(_wipe(settings, ips))
    try:
        token = login(web, make_user(settings, UserRole.ADMIN))
        for i in idx:
            create_credential(
                web, token, f"{PREFIX}xl-{i:02d}", version="v2c", community=f"{COMMUNITY}-{i:02d}"
            )

        # 1. Inventario → «Importar nodos y POPs»: the batch offers a saved policy (f38c784) but no
        #    per-capability monitoring table, not even in «Avanzado»
        assert 'href="/m/discovery/bulk"' in web.get("/inventory/nodes").text
        first = web.get("/m/discovery/bulk").text
        assert 'name="policy_id"' in first  # the policy picker of the batch defaults
        assert 'name="use_base"' not in first
        assert "Qué monitorear" not in first.split("Avanzado")[1].split("</details>")[0]

        # 2. upload → «asignar columnas»: the five headers are recognised by themselves
        up = web.post(
            "/m/discovery/bulk",
            data={"csrf_token": token, "role": "otro"},
            files={"file": ("inventario.xlsx", _workbook(idx), "application/octet-stream")},
        )
        assert up.status_code == 303
        page = web.get(up.headers["location"]).text
        assert _selected(page, "ip") == "EQUIPO_IP"
        assert _selected(page, "nombre") == "EQUIPO_NOMBRE"
        assert _selected(page, "modelo") == "EQUIPO_MPU"
        assert _selected(page, "region") == "EQUIPO_REGION"
        assert _selected(page, "pop") == "EQUIPO_POP"
        assert 'name="use_base"' not in page  # no monitoring table on the mapping screen
        assert 'name="policy_id"' in page  # the same picker on the mapping screen
        assert "Qué se puede monitorear" not in page
        assert page.count('name="snmp1"') == 1  # the credentials and the default POP stay

        # the operator can correct an assignment before confirming: here the model is dropped
        form = {
            "csrf_token": csrf_from(page),
            "mode": "nodes",
            "extract": "1",
            "on_existing": "skip",
            "role": "otro",
        }
        for sel in re.finditer(r'<select name="(map_\w+)">(.*?)</select>', page, re.S):
            chosen = re.search(r'<option value="(\d+)" selected', sel.group(2))
            if chosen and sel.group(1) != "map_modelo":
                form[sel.group(1)] = chosen.group(1)
        mapped = web.post(up.headers["location"].split("?")[0], data=form)
        assert mapped.status_code == 303, mapped.text

        # 3. revisar y confirmar: a simple preview, no monitoring selection, one clear button
        prev = web.get(mapped.headers["location"]).text
        assert "Qué se puede monitorear" not in prev
        assert 'name="use_base"' not in prev
        assert "Importar y descubrir" in prev
        assert POP in prev
        assert "se agregará" in prev
        assert "MPU-" not in prev  # the model column was dropped by the operator
        assert "built-in method" not in prev  # «summary.update» is the dict method: read it by key
        assert "a actualizar: <strong>0</strong>" in prev
        batch = mapped.headers["location"].split("?")[0].rsplit("/", 1)[-1]
        c = web.post(
            f"/m/discovery/bulk/{batch}/confirm",
            data={"csrf_token": csrf_from(prev), "action": "review"},
        )
        assert c.status_code == 303
        progress = c.headers["location"]
        fragment = web.get(progress, headers={"HX-Request": "true"}).text
        assert 'aria-current="step">Importar<' in fragment
        assert "Cuando se creen los nodos" in fragment
        assert f'href="/m/discovery/bulk/{batch}/review"' not in fragment
        assert run(_drain_jobs(settings)) == ["done"]
        name, nem, region = run(_stored(settings, ips[0]))
        assert (name, nem, region) == (f"CSG-{idx[0]:04d}-XX-LAB-TXW{idx[0]}", POP, REGION)

        # 4. escanear: the discovery saves what the nodes expose and activates NOTHING new
        run(_queue_discovery(settings, run(_site_of(settings, ips))))
        drain(settings)
        got = run(_counts(settings, ips))
        assert got["catalog"] > 0
        assert got["monitored"] == 0
        assert got["held"] == len(idx)

        # what was already active stays, and a second scan neither adds nor removes it
        async def activate_one() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    item = (
                        await db.execute(
                            select(CatalogItem)
                            .join(Node, Node.id == CatalogItem.node_id)
                            .where(func.host(Node.mgmt_ip) == ips[0])
                            .limit(1)
                        )
                    ).scalar_one()
                    db.add(
                        MonitoredItem(
                            catalog_item_id=item.id, interval_s=60, enabled=True, origin="manual"
                        )
                    )
                    await db.commit()
            finally:
                await engine.dispose()

        run(activate_one())
        run(_queue_discovery(settings, run(_site_of(settings, ips))))
        drain(settings)
        assert run(_counts(settings, ips))["monitored"] == 1
        catalog_before = run(_counts(settings, ips))["catalog"]

        # 5. the result of the same batch shows «Elegir qué monitorear»
        prog = web.get(f"/m/discovery/bulk/{batch}/progress").text
        assert f'href="/m/discovery/bulk/{batch}/review"' in prog
        assert 'aria-current="step">Descubrir<' in prog
        assert "Elegir qué monitorear" in prog
        assert "Estas pantallas no repiten el barrido" in prog

        # 6. the existing table works on what was observed (capabilities / saved policy), no new scan
        review = f"/m/discovery/bulk/{batch}/review"
        base = {"cap_base__uptime": "1", "cap_interfaces__estado": "1"}
        screen = web.get(review, params=base).text
        assert "Empezar desde una política guardada" in screen
        m = re.search(
            r"se activarían <strong>(\d+)</strong> ítems en <strong>(\d+)</strong> nodos", screen
        )
        assert m
        would = int(m.group(1))
        assert would > 0
        ap = web.post(
            f"{review}/apply",
            data={
                "csrf_token": token,
                **base,
                "expect_items": m.group(1),
                "expect_nodes": m.group(2),
            },
        )
        assert ap.status_code == 303
        after = run(_counts(settings, ips))
        assert after["monitored"] >= would  # activated now (the earlier manual one stays)
        assert after["catalog"] == catalog_before  # without scanning again
        _ = _ids_by_ip
    finally:
        run(_wipe(settings, ips))
