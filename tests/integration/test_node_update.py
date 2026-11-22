# ruff: noqa: E501, PT018
"""«Actualizar nodos existentes» (ADR-067), the second operation of Importar nodos: the same upload and
column mapping, the fields are chosen, the preview is per change, nodes keep their identity (id,
history, monitoring) when the name or the IP changes, an empty cell keeps the value, «[borrar]»
erases it, shared-site data lists every affected node, a value that changed since the preview is a
conflict, a retry applies nothing twice, cancelling changes nothing."""

import re

import pytest
from sqlalchemy import delete, func, select

from tests.integration.test_web_discovery import create_credential
from tests.integration.webtools import PREFIX, cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import cli_credentials as pool
from ztnms.core import node_update
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CatalogItem,
    CliCredential,
    CliCredentialLink,
    Event,
    ImportJob,
    MonitoredItem,
    Node,
    NodeCandidate,
    NodeStage,
    Site,
    SnmpCredential,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
NEM = "TXV"
CREDS = (f"{PREFIX}nu-snmp-a", f"{PREFIX}nu-snmp-b")
CLIS = (f"{PREFIX}nu-cli-a", f"{PREFIX}nu-cli-b")
# site -> nodes (ip, name, role)
LAYOUT = {
    f"{NEM}01": [
        ("198.18.244.1", "CSG-A-TXV01", "acceso"),
        ("198.18.244.2", "CSG-B-TXV01", "acceso"),
        ("198.18.244.3", "CSG-C-TXV01", "acceso"),
    ],
    f"{NEM}02": [("198.18.244.4", "CSG-A-TXV02", "PE")],
    f"{NEM}03": [("198.18.244.5", "DUP-NAME", "otro"), ("198.18.244.6", "DUP-NAME", "otro")],
}


async def _wipe_db(db) -> None:  # type: ignore[no-untyped-def]
    sites = select(Site.id).where(Site.nemonico.like(f"{NEM}%"))
    nodes = select(Node.id).where(Node.site_id.in_(sites))
    await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "inv_update"))
    await db.execute(
        delete(CliCredentialLink).where(
            CliCredentialLink.credential_id.in_(
                select(CliCredential.id).where(CliCredential.name.in_(CLIS))
            )
        )
    )  # the links have no foreign key to the node
    await db.execute(delete(Event).where(Event.node_id.in_(nodes)))
    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
    await db.execute(delete(Site).where(Site.nemonico.like(f"{NEM}%")))
    await db.execute(delete(CliCredential).where(CliCredential.name.in_(CLIS)))
    await db.execute(delete(SnmpCredential).where(SnmpCredential.name.in_(CREDS)))


async def _seed(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await _wipe_db(db)
            box = SecretBox(settings.secret_key)
            for name in CLIS:
                db.add(
                    CliCredential(
                        name=name,
                        username="u",
                        secret_enc=box.encrypt('{"password": "x", "enable": ""}'),
                    )
                )
            for nem, nodes in LAYOUT.items():
                site = Site(name=f"{nem} sitio", nemonico=nem, region="Región vieja")
                if nem == f"{NEM}01":
                    site.lat, site.lon = -33.45, -70.66
                db.add(site)
                await db.flush()
                for ip, name, role in nodes:
                    node = Node(
                        mgmt_ip=ip,
                        role=role,
                        site_id=site.id,
                        display_name=name,
                        status="identified",
                        tipo="ATN" if role == "acceso" else None,
                    )
                    db.add(node)
                    await db.flush()
                    item = CatalogItem(
                        node_id=node.id,
                        category="base",
                        metric_key="cpu.usage",
                        instance="",
                        oid="1.3.6.1.4.1.9999.1",
                        value_type="gauge",
                        suggested_interval_s=60,
                    )
                    db.add(item)
                    await db.flush()
                    db.add(
                        MonitoredItem(
                            catalog_item_id=item.id, interval_s=60, enabled=True, origin="manual"
                        )
                    )
                    db.add(
                        Event(kind="status", message=f"historial de {ip}", node_id=node.id, data={})
                    )
            await db.commit()
    finally:
        await engine.dispose()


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
                s.nemonico: (s.lat, s.lon, s.region, s.comuna, s.direccion, s.tipo)
                for s in (
                    await db.execute(select(Site).where(Site.nemonico.like(f"{NEM}%")))
                ).scalars()
            }
            nodes = {}
            for n in (
                await db.execute(
                    select(Node).where(
                        Node.site_id.in_(select(Site.id).where(Site.nemonico.like(f"{NEM}%")))
                    )
                )
            ).scalars():
                chain = await pool.chain(db, "node", n.id)
                nodes[n.id] = (
                    str(n.mgmt_ip),
                    n.display_name,
                    n.role,
                    n.tipo,
                    str(n.safe_ip) if n.safe_ip else None,
                    n.site_id,
                    n.snmp_credential_id,
                    n.snmp_credential_alt_id,
                    n.cli_method,
                    n.cli_port,
                    n.hint_vendor,
                    n.hint_model,
                    tuple(chain),
                    (n.attrs or {}).get("tipo_source"),
                )
            nodes_by_ip = {v[0]: k for k, v in nodes.items()}
            mon = (
                await db.execute(
                    select(func.count())
                    .select_from(MonitoredItem)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id.in_(list(nodes)))
                )
            ).scalar_one()
            hist = (
                await db.execute(
                    select(func.count())
                    .select_from(Event)
                    .where(Event.node_id.in_(list(nodes)), Event.kind == "status")
                )
            ).scalar_one()
            upd = (
                await db.execute(
                    select(func.count())
                    .select_from(Event)
                    .where(Event.node_id.in_(list(nodes)), Event.kind == "node_updated")
                )
            ).scalar_one()
            jobs = (await db.execute(select(func.count()).select_from(ImportJob))).scalar_one()
            return {
                "sites": sites,
                "nodes": nodes,
                "by_ip": nodes_by_ip,
                "monitored": mon,
                "history": hist,
                "updated_events": upd,
                "jobs": jobs,
            }
    finally:
        await engine.dispose()


async def _stages(settings: Settings, node_id: int) -> list[tuple[str, str]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(NodeStage.stage, NodeStage.status).where(NodeStage.node_id == node_id)
            )
            return [(a, b) for a, b in rows.all()]
    finally:
        await engine.dispose()


def _flow(
    c, token: str, csv: str, fields: list[str], identifier: str = "ip", drop: tuple[str, ...] = ()
):  # type: ignore[no-untyped-def]
    """upload -> map -> preview; returns (batch id, preview html)."""
    up = c.post(
        "/m/discovery/bulk",
        data={"csrf_token": token, "mode": "update", "list": csv, "identifier": identifier},
    )
    assert up.status_code == 303 and "/bulk/map/" in up.headers["location"], up.text
    mp = c.get(up.headers["location"])
    assert mp.status_code == 200 and "Actualizar nodos existentes" in mp.text
    upload_id = up.headers["location"].split("/map/")[1].split("?")[0]
    header = csv.splitlines()[0].split(",")
    guess = node_update.guess_mapping(header)
    data = {"csrf_token": csrf_from(mp.text), "mode": "update", "identifier": identifier}
    data.update({f"map_{k}": str(i) for k, i in guess.items() if k not in drop})
    data.update({f"field_{f}": "1" for f in fields})
    res = c.post(f"/m/discovery/bulk/map/{upload_id}", data=data)
    if res.status_code != 303:
        return "", res.text
    batch = res.headers["location"].split("/bulk/")[1].split("?")[0]
    return batch, c.get(res.headers["location"]).text


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _confirm(c, batch: str, page: str, **extra: str):  # type: ignore[no-untyped-def]
    return c.post(
        f"/m/discovery/bulk/{batch}/update/confirm", data={"csrf_token": csrf_from(page), **extra}
    )


@pytest.mark.parametrize("request_discovery", [False, True], ids=["inventory-only", "opt-in"])
def test_rename_and_ip_keep_the_node_its_history_and_monitoring(
    settings: Settings, request_discovery: bool
) -> None:
    run(_seed(settings))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            token = login(c, user)
            before = run(_state(settings))
            ids = before["by_ip"]  # type: ignore[assignment]
            csv = "\n".join(
                [
                    "ip_gestion,nodo_nuevo,ip_nueva",
                    "198.18.244.1,NUEVO-1,198.18.244.101",  # rename and new IP
                    "198.18.244.2,,198.18.244.102",  # empty name keeps the old one
                    "198.18.244.3,[borrar],",  # clear the given name; empty IP keeps it
                    "198.18.244.4,X,198.18.244.5",  # IP held by another node: conflict
                ]
            )
            batch, page = _flow(c, token, csv, ["name", "ip"])
            t = _text(page)
            assert "Nombre NUEVO" not in t  # that is the mapping screen, not the preview
            assert "CSG-A-TXV01 → NUEVO-1" in t and "198.18.244.1 → 198.18.244.101" in t
            assert "(sysName)" in t and "(borrar)" in t  # [borrar] shown as clearing
            assert "NUEVO-1 (borrar)" not in t  # a normal change is not shown as an erase
            assert "en conflicto" in t and "ya la tiene el nodo" in t
            assert run(_state(settings)) == before  # the preview changed nothing
            preview = re.search(r'<input[^>]+name="run_identify"[^>]*>', page)
            assert preview is not None
            assert "checked" not in preview[0]
            options = {"run_identify": "1"} if request_discovery else {}
            res = _confirm(c, batch, page, **options)
            assert res.status_code == 303 and "flash=" in res.headers["location"]
            after = run(_state(settings))
            n1 = ids["198.18.244.1"]
            assert after["nodes"][n1][:2] == ("198.18.244.101", "NUEVO-1")  # type: ignore[index]  # same row id, new IP and name
            assert after["nodes"][ids["198.18.244.2"]][:2] == ("198.18.244.102", "CSG-B-TXV01")  # type: ignore[index]  # empty cell kept the name
            assert after["nodes"][ids["198.18.244.3"]][1] is None  # type: ignore[index]  # name cleared
            assert after["nodes"][ids["198.18.244.4"]][0] == "198.18.244.4"  # type: ignore[index]  # conflict: untouched
            assert (
                after["monitored"] == before["monitored"] and after["history"] == before["history"]
            )  # monitoring and history stay on the node
            assert after["updated_events"] == 3  # each changed node says what happened to it
            assert after["jobs"] == before["jobs"]  # inventory only: no import job
            for ip in ("198.18.244.1", "198.18.244.2"):
                stages = run(_stages(settings, ids[ip]))
                if request_discovery:
                    assert ("identify", "pending") in stages
                else:
                    assert stages == []
            results = c.get(res.headers["location"]).text
            if request_discovery:
                assert "Redescubrimiento en cola para 2 nodos" in results
            else:
                assert "Redescubrimientos encolados por esta actualización: 0." in results
            assert run(_stages(settings, ids["198.18.244.3"])) == []  # a name change needs no check
            # retry: nothing is applied twice
            again = _confirm(c, batch, page)
            assert "ya%20se%20hab%C3%ADa%20aplicado" in again.headers["location"]
            assert run(_state(settings)) == after
            # the old IP no longer finds the node; the new one does (second file, by name this time)
            b2, p2 = _flow(c, token, "ip_gestion,nodo_nuevo\n198.18.244.1,OTRO", ["name"])
            assert "no hay un nodo con la IP 198.18.244.1" in _text(p2)
            c.post(f"/m/discovery/bulk/{b2}/update/discard", data={"csrf_token": csrf_from(p2)})
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_fields_validations_unassigned_columns_and_unknown_values(settings: Settings) -> None:
    run(_seed(settings))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            token = login(c, user)
            snmp_a = create_credential(c, token, CREDS[0], version="v2c", community="comm-a")
            create_credential(c, token, CREDS[1], version="v2c", community="comm-b")
            before = run(_state(settings))
            ids = before["by_ip"]  # type: ignore[assignment]
            csv = "\n".join(
                [
                    "ip_gestion,rol,tipo_nodo,ip_safe,sitio,credencial_snmp_primaria,credencial_cli_primaria,credencial_cli_respaldo,protocolo,puerto_cli,vendor,modelo",
                    f"198.18.244.1,PE,PE,10.9.0.1,{NEM}02,{CREDS[0]},{CLIS[0]},{CLIS[1]},ssh,2222,Huawei,NE40E",  # everything valid
                    "198.18.244.2,inventado,,,,,,,,,,",  # invalid role
                    f"198.18.244.3,,ZZZ,,{NEM}99,no-existe,no-cli,,rsh,70000,,",  # several invalid values
                    "198.18.244.4,,,,,,,,,,,",  # all empty: nothing changes
                ]
            )
            batch, page = _flow(
                c,
                token,
                csv,
                [
                    "role",
                    "tipo",
                    "safe_ip",
                    "site",
                    "snmp",
                    "cli",
                    "cli_alt",
                    "protocol",
                    "cli_port",
                    "hint_vendor",
                    "hint_model",
                ],
            )
            t = _text(page)
            for expected in (
                "rol desconocido",
                "tipo de nodo desconocido",
                "no existe. Créelo antes al incorporar un nodo",
                "la credencial SNMP «no-existe» no existe",
                "la credencial CLI «no-cli» no existe",
                "acceso CLI desconocido",
                "puerto CLI inválido",
            ):
                assert expected in t, expected
            assert "sin cambios" in t  # the row with empty cells
            assert (
                f"{CREDS[0]}" in t and "10.9.0.1" in t and "2222" in t
            )  # current -> new shown per field
            _confirm(c, batch, page)
            after = run(_state(settings))
            n1 = ids["198.18.244.1"]
            row = after["nodes"][n1]  # type: ignore[index]
            _ip, _name, role, tipo, safe, site_id, snmp, _alt, method, port, hv, hm, chain, tsrc = (
                row
            )
            assert (role, tipo, safe, method, port, hv, hm) == (
                "PE",
                "PE",
                "10.9.0.1",
                "ssh",
                2222,
                "Huawei",
                "NE40E",
            )
            assert snmp == snmp_a and tsrc == "manual"  # type set by the operator is manual
            assert len(chain) == 2  # CLI primary and backup
            assert site_id == after["nodes"][ids["198.18.244.4"]][5]  # type: ignore[index]  # moved to the other existing POP
            assert after["nodes"][ids["198.18.244.2"]] == before["nodes"][ids["198.18.244.2"]]  # type: ignore[index]  # invalid row: nothing applied
            # a column that is not assigned stays out: the file has «rol» but the operator drops it
            b2, p2 = _flow(c, token, "ip_gestion,rol\n198.18.244.1,P", ["role"], drop=("role",))
            assert b2 == "" and "asigne la columna" in p2.lower()
            # the operator can erase optional values explicitly, and only those
            b3, p3 = _flow(
                c,
                token,
                "ip_gestion,ip_safe,vendor,tipo_nodo,rol\n198.18.244.1,[borrar],[borrar],[borrar],[borrar]",
                ["safe_ip", "hint_vendor", "tipo", "role"],
            )
            assert "«Rol» no se puede borrar" in _text(p3)
            c.post(f"/m/discovery/bulk/{b3}/update/discard", data={"csrf_token": csrf_from(p3)})
            b4, p4 = _flow(
                c,
                token,
                "ip_gestion,ip_safe,vendor,tipo_nodo\n198.18.244.1,[borrar],[borrar],[borrar]",
                ["safe_ip", "hint_vendor", "tipo"],
            )
            _confirm(c, b4, p4)
            erased = run(_state(settings))["nodes"][n1]  # type: ignore[index]
            assert (
                erased[3] is None and erased[4] is None and erased[10] is None and erased[2] == "PE"
            )
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_shared_site_scope_contradictions_stale_values_and_cancel(settings: Settings) -> None:
    run(_seed(settings))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            token = login(c, user)
            before = run(_state(settings))
            csv = "\n".join(
                [
                    "ip_gestion,latitud,longitud,region,comuna",
                    "198.18.244.1,-33.5,-70.7,Metropolitana,Santiago",  # shared site TXV01: 2 more nodes
                    "198.18.244.4,-33.1,-70.1,,",  # TXV02 has one node
                    "198.18.244.5,-34.0,-71.0,Valparaíso,",  # TXV03 (two nodes): both rows give it values
                    "198.18.244.6,-34.5,-71.5,Valparaíso,",  # contradictory coordinates for the shared site
                ]
            )
            batch, page = _flow(c, token, csv, ["coords", "region", "comuna"])
            t = _text(page)
            scope = _text(re.search(r'id="update-scope".*?</section>', page, re.S).group(0))  # type: ignore[union-attr]
            assert (
                "TXV01" in scope and "CSG-B-TXV01" in scope and "CSG-C-TXV01" in scope
            )  # all the affected nodes are listed
            assert "-33.45000, -70.66000 → -33.50000, -70.70000" in scope
            assert (
                "2" in scope.split("No mencionados en el archivo")[1]
            )  # TXV01: two nodes the file does not mention
            assert (
                "es del sitio" in t and "compartido" in t
            )  # TXV03: contradictory values for a shared site
            # without acknowledging the shared scope: refused, nothing changes
            refused = _confirm(c, batch, page)
            assert "error=" in refused.headers["location"] and run(_state(settings)) == before
            reopened = c.get(refused.headers["location"])
            assert reopened.status_code == 200
            assert 'role="alert"' in reopened.text and 'id="update-confirm"' in reopened.text
            assert 'href="#fila-2"' in reopened.text and 'id="fila-2"' in reopened.text
            assert "Metropolitana" in _text(reopened.text)

            # another operator changes a value after the preview: it is reported, not overwritten
            async def _someone_else() -> None:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        site = (
                            await db.execute(select(Site).where(Site.nemonico == f"{NEM}02"))
                        ).scalar_one()
                        site.lat, site.lon = -40.0, -72.0
                        await db.commit()
                finally:
                    await engine.dispose()

            run(_someone_else())
            ok = _confirm(c, batch, page, ack_shared="1")
            assert ok.status_code == 303 and "flash=" in ok.headers["location"]
            after = run(_state(settings))
            assert after["sites"][f"{NEM}01"][:4] == (-33.5, -70.7, "Metropolitana", "Santiago")  # type: ignore[index]
            assert after["sites"][f"{NEM}02"][:2] == (-40.0, -72.0)  # type: ignore[index]  # the other operator's value stays
            assert after["sites"][f"{NEM}03"] == before["sites"][f"{NEM}03"]  # type: ignore[index]  # contradictory: untouched
            done = c.get(ok.headers["location"])
            assert 'aria-label="Resultado de la línea 2"' in done.text
            assert "actualizada" in _text(done.text)
            assert "cambió desde la vista previa" in _text(done.text) and "en conflicto" in _text(
                done.text
            )
            # cancelling a preview changes nothing and removes its rows
            snap = run(_state(settings))
            b2, p2 = _flow(c, token, "ip_gestion,region\n198.18.244.1,Otra", ["region"])
            cancel = c.post(
                f"/m/discovery/bulk/{b2}/update/discard", data={"csrf_token": csrf_from(p2)}
            )
            assert cancel.status_code == 303 and run(_state(settings)) == snap
            assert c.get(f"/m/discovery/bulk/{b2}?mode=update").status_code == 404
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_identify_by_name_ambiguity_the_template_and_permissions(settings: Settings) -> None:
    run(_seed(settings))
    try:
        user = make_user(settings, UserRole.ADMIN)
        viewer = make_user(settings, UserRole.VIEWER)
        with client_for(settings, MODULES) as c:
            token = login(c, user)
            csv = "nodo,nodo_nuevo\nCSG-A-TXV02,RENOMBRADO\nDUP-NAME,OTRO\nNO-ESTA,X\nRENOMBRADO,Y"
            batch, page = _flow(c, token, csv, ["name"], identifier="name")
            t = _text(page)
            assert "coincide con varios nodos" in t and "no hay un nodo llamado «NO-ESTA»" in t
            assert "ambigua" in t and "sin coincidencia" in t
            _confirm(c, batch, page)
            names = [v[1] for v in run(_state(settings))["nodes"].values()]  # type: ignore[attr-defined]
            assert (
                "RENOMBRADO" in names and names.count("DUP-NAME") == 2
            )  # the ambiguous name changed neither node
            # the same name for the current and the new name is refused
            b2, p2 = _flow(
                c, token, "nodo,nodo_nuevo\nA,B", ["name"], identifier="name", drop=("new_name",)
            )
            assert b2 == "" and "asigne la columna" in p2.lower()
            # the template: every header is recognised by the mapping
            tpl = c.get("/m/discovery/bulk/template-update.csv")
            header = tpl.text.splitlines()[0].split(",")
            assert set(node_update.guess_mapping(header)) == set(node_update.TARGETS)
            # the screen adapts to the mode, and the help says which columns each operation needs
            assert "Actualizar nodos existentes" in c.get("/m/discovery/bulk?mode=update").text
            assert "Obligatorio:" in c.get("/m/discovery/bulk?mode=update").text
            create_help = c.get("/m/discovery/bulk").text
            assert "Cada fila requiere una IP de gestión" in create_help
            assert "reglas de nomenclatura" in create_help
        with client_for(settings, MODULES) as v:
            login(v, viewer)
            assert (
                v.get("/m/discovery/bulk?mode=update").status_code == 403
            )  # editing the inventory is needed
    finally:
        run(_wipe(settings))
        cleanup(settings)
