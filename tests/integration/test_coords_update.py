# ruff: noqa: E501, PT018
"""«Actualizar coordenadas de nodos existentes» (ADR-067), an option of Importar nodos: the same upload,
column mapping and preview; the node is found by IP or name; the preview says current -> new, the
site's scope over other nodes, and rows without match / ambiguous / invalid; only coordinates change
(an empty cell keeps the site's); confirming touches the inventory and nothing else."""

import io
import re

import openpyxl
from sqlalchemy import delete, func, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Event, ImportJob, Node, NodeCandidate, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
PREFIX = "TXU"
# site -> nodes (ip, name, role, tipo)
LAYOUT = {
    "TXU01": [
        ("198.18.246.1", "CSG-A-TXU01", "acceso", "ATN"),
        ("198.18.246.2", "CSG-B-TXU01", "acceso", "ATN"),
        ("198.18.246.3", "CSG-C-TXU01", "acceso", "ATN"),
    ],
    "TXU02": [("198.18.246.4", "CSG-A-TXU02", "PE", "PE")],
    "TXU03": [("198.18.246.5", "DUP-NAME", "otro", None)],
    "TXU04": [("198.18.246.6", "DUP-NAME", "otro", None)],
}
COORDS = {"TXU01": (-33.45, -70.66), "TXU02": None, "TXU03": (-34.0, -71.0), "TXU04": None}


async def _seed(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await _wipe_db(db)
            for nem, nodes in LAYOUT.items():
                site = Site(name=f"{nem} sitio", nemonico=nem)
                if COORDS[nem]:
                    site.lat, site.lon = COORDS[nem]
                db.add(site)
                await db.flush()
                for ip, name, role, tipo in nodes:
                    db.add(
                        Node(
                            mgmt_ip=ip,
                            role=role,
                            tipo=tipo,
                            site_id=site.id,
                            display_name=name,
                            status="identified",
                        )
                    )
            await db.commit()
    finally:
        await engine.dispose()


async def _wipe_db(db) -> None:  # type: ignore[no-untyped-def]
    sites = select(Site.id).where(Site.nemonico.like(f"{PREFIX}%"))
    await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "inv_update"))
    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
    await db.execute(delete(Site).where(Site.nemonico.like(f"{PREFIX}%")))


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await _wipe_db(db)
            await db.commit()
    finally:
        await engine.dispose()


async def _state(settings: Settings) -> dict[str, object]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = {
                s.nemonico: (s.lat, s.lon)
                for s in (
                    await db.execute(select(Site).where(Site.nemonico.like(f"{PREFIX}%")))
                ).scalars()
            }
            nodes = {
                str(n.mgmt_ip): (n.display_name, n.role, n.tipo, n.status, n.site_id)
                for n in (
                    await db.execute(
                        select(Node).where(
                            Node.site_id.in_(
                                select(Site.id).where(Site.nemonico.like(f"{PREFIX}%"))
                            )
                        )
                    )
                ).scalars()
            }
            jobs = (await db.execute(select(func.count()).select_from(ImportJob))).scalar_one()
            events = (await db.execute(select(func.count()).select_from(Event))).scalar_one()
            return {"sites": sites, "nodes": nodes, "jobs": jobs, "events": events}
    finally:
        await engine.dispose()


def _upload(c, token: str, text: str, **extra: str):  # type: ignore[no-untyped-def]
    return c.post(
        "/m/discovery/bulk", data={"csrf_token": token, "list": text, "mode": "coords", **extra}
    )


def _rows(html: str) -> dict[str, str]:
    """line text per node/identifier of the preview table"""
    out: dict[str, str] = {}
    for tr in re.findall(r"<tr class=\"res-[^>]*>.*?</tr>", html, re.S):
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tr))
        out[text.split(" ", 2)[1] if text.strip() else ""] = text
    return out


def test_coordinates_update_preview_scope_and_confirmation(settings: Settings) -> None:
    run(_seed(settings))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            login(c, user)
            page = c.get("/m/discovery/bulk")
            assert "Actualizar coordenadas de nodos existentes" in page.text
            token = csrf_from(page.text)
            before = run(_state(settings))
            csv = "\n".join(
                [
                    "ip_gestion,nodo,latitud,longitud",
                    "198.18.246.1,,-33.5,-70.7",  # TXU01 shares the site with two more nodes: scope
                    "198.18.246.4,,-33.1,-70.1",  # TXU02 has none: current — -> new
                    "198.18.246.5,,-34.0,-71.0",  # same as the site has: unchanged
                    "198.18.246.99,,-33.0,-70.0",  # no node
                    "198.18.246.6,,abc,-70.0",  # invalid coordinates
                    "198.18.246.2,,-33.5,",  # half-filled: invalid
                    "not-an-ip,,-33.0,-70.0",  # invalid identifier
                    "198.18.246.3,,,",  # empty cells keep the site's
                ]
            )
            r = _upload(c, token, csv)
            assert r.status_code == 303, r.text
            loc = r.headers["location"]
            assert "mode=coords" in loc
            prev = c.get(loc)
            assert prev.status_code == 200
            assert "Actualizar coordenadas de nodos existentes" in prev.text
            body = prev.text
            assert (
                "-33.45000, -70.66000" in body and "-33.50000, -70.70000" in body
            )  # current -> new
            assert ("TXU01" in body and "3 nodos" in body) or ">3<" in body
            scope = re.search(r'id="coords-scope".*?</section>', body, re.S)
            assert scope is not None
            scope_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", scope.group(0)))
            assert (
                "2 que el archivo no menciona" in scope_text
            )  # TXU01: the other 2 nodes change too
            assert "TXU02" in scope_text and "ninguno" in scope_text
            assert "no hay un nodo con la IP 198.18.246.99" in body
            assert "sin cambios" in body
            assert "coordenadas inválidas" in body
            assert "Indique latitud y longitud juntas" in body
            for word in ("sin coincidencia", "inválida"):
                assert word in body
            # nothing changed yet (the preview is not applied)
            assert run(_state(settings)) == before

            batch = loc.split("/bulk/")[1].split("?")[0]
            # without acknowledging the shared scope: refused, nothing changes
            conf = c.post(
                f"/m/discovery/bulk/{batch}/coords/confirm",
                data={"csrf_token": csrf_from(prev.text)},
            )
            assert conf.status_code == 303 and "error=" in conf.headers["location"]
            assert run(_state(settings)) == before
            ok = c.post(
                f"/m/discovery/bulk/{batch}/coords/confirm",
                data={"csrf_token": csrf_from(prev.text), "ack_shared": "1"},
            )
            assert ok.status_code == 303 and "flash=" in ok.headers["location"]
            after = run(_state(settings))
            assert after["sites"]["TXU01"] == (-33.5, -70.7)  # type: ignore[index]
            assert after["sites"]["TXU02"] == (-33.1, -70.1)  # type: ignore[index]
            assert after["sites"]["TXU03"] == (-34.0, -71.0)  # type: ignore[index]  # unchanged row
            assert after["sites"]["TXU04"] == (None, None)  # type: ignore[index]  # invalid row: untouched
            # only the coordinates changed: names, role, type, status, site of every node, no jobs, no discovery events
            assert after["nodes"] == before["nodes"]
            assert after["jobs"] == before["jobs"]
            assert after["events"] == before["events"]
            # the result is shown, and repeating the same file changes nothing and has nothing to apply
            done = c.get(ok.headers["location"])
            assert "Se actualizaron las coordenadas de 2 sitios" in done.text
            again = _upload(c, csrf_from(done.text), csv)
            prev2 = c.get(again.headers["location"])
            assert "No hay filas por aplicar" in prev2.text
            assert run(_state(settings)) == after
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_identify_by_name_ambiguous_and_conflicting_rows_and_the_excel_mapping(
    settings: Settings,
) -> None:
    run(_seed(settings))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            login(c, user)
            token = csrf_from(c.get("/m/discovery/bulk").text)
            before = run(_state(settings))
            csv = "\n".join(
                [
                    "nodo,latitud,longitud",
                    "CSG-A-TXU02,-33.2,-70.2",  # by name
                    "DUP-NAME,-33.9,-70.9",  # two nodes have this name: ambiguous
                    "csg-a-txu01,-33.7,-70.7",  # the name is matched without case
                    "CSG-B-TXU01,-33.8,-70.8",  # same shared site, other coordinates: ambiguous
                    "NO-SUCH,-33.0,-70.0",
                ]
            )
            r = _upload(c, token, csv, identifier="nombre")
            prev = c.get(r.headers["location"])
            body = prev.text
            assert "coincide con varios nodos" in body
            assert "es compartido y el archivo le da coordenadas distintas" in body
            assert "no hay un nodo llamado" in body
            assert "ambigua" in body
            batch = r.headers["location"].split("/bulk/")[1].split("?")[0]
            ok = c.post(
                f"/m/discovery/bulk/{batch}/coords/confirm",
                data={"csrf_token": csrf_from(body), "ack_shared": "1"},
            )
            assert ok.status_code == 303
            after = run(_state(settings))
            assert after["sites"]["TXU02"] == (-33.2, -70.2)  # type: ignore[index]
            assert after["sites"]["TXU01"] == (-33.45, -70.66)  # type: ignore[index]  # its two rows disagree: nothing applied
            assert after["sites"]["TXU03"] == before["sites"]["TXU03"]  # type: ignore[index]
            assert after["nodes"] == before["nodes"]

            # an Excel file: the mapping screen of the import, with the identifier and the coordinates
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["EQUIPO_IP", "EQUIPO_NOMBRE", "LAT_GOOGLE", "LON_GOOGLE", "OTRA"])  # type: ignore[union-attr]
            ws.append(["198.18.246.4", "x", "-33.3", "-70,3", "z"])  # type: ignore[union-attr]  # decimal comma
            buf = io.BytesIO()
            wb.save(buf)
            up = c.post(
                "/m/discovery/bulk",
                data={"csrf_token": token, "mode": "coords", "identifier": "ip"},
                files={
                    "file": (
                        "coords.xlsx",
                        buf.getvalue(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
            assert up.status_code == 303 and "/bulk/map/" in up.headers["location"]
            mapping = c.get(up.headers["location"])
            assert "Actualizar coordenadas: columnas" in mapping.text and "Latitud" in mapping.text
            upload_id = up.headers["location"].split("/map/")[1].split("?")[0]
            bad = c.post(
                f"/m/discovery/bulk/map/{upload_id}",
                data={
                    "csrf_token": csrf_from(mapping.text),
                    "mode": "coords",
                    "identifier": "ip",
                    "map_ip": "0",
                },
            )
            assert (
                bad.status_code == 400 and "Asigne la columna de" in bad.text
            )  # no latitude/longitude column
            good = c.post(
                f"/m/discovery/bulk/map/{upload_id}",
                data={
                    "csrf_token": csrf_from(mapping.text),
                    "mode": "coords",
                    "identifier": "ip",
                    "map_ip": "0",
                    "map_lat": "2",
                    "map_lon": "3",
                },
            )
            assert good.status_code == 303 and "mode=coords" in good.headers["location"]
            prev3 = c.get(good.headers["location"])
            assert "-33.30000, -70.30000" in prev3.text
            # the audit trail records the preview and the confirmation without the cells
            assert run(_state(settings))["nodes"] == before["nodes"]
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_inherited_coordinates_become_the_operators_when_the_file_replaces_them(
    settings: Settings,
) -> None:
    run(_seed(settings))
    try:

        async def _inherit() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    site = (
                        await db.execute(select(Site).where(Site.nemonico == "TXU03"))
                    ).scalar_one()
                    site.attrs = {**site.attrs, pops.COORDS_SOURCE_KEY: "datasource:lab"}
                    await db.commit()
            finally:
                await engine.dispose()

        async def _source() -> object:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    site = (
                        await db.execute(select(Site).where(Site.nemonico == "TXU03"))
                    ).scalar_one()
                    return (site.lat, site.lon, site.attrs.get(pops.COORDS_SOURCE_KEY))
            finally:
                await engine.dispose()

        run(_inherit())
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            login(c, user)
            token = csrf_from(c.get("/m/discovery/bulk").text)
            r = _upload(c, token, "ip_gestion,latitud,longitud\n198.18.246.5,-34.5,-71.5")
            prev = c.get(r.headers["location"])
            batch = r.headers["location"].split("/bulk/")[1].split("?")[0]
            c.post(
                f"/m/discovery/bulk/{batch}/coords/confirm",
                data={"csrf_token": csrf_from(prev.text)},
            )  # one node site: no acknowledgement needed
        assert run(_source()) == (-34.5, -71.5, None)  # now the operator's own
    finally:
        run(_wipe(settings))
        cleanup(settings)
