# ruff: noqa: E501, PT018
"""One way to identify equipment everywhere (Inventory, Alerts, latest events, event history): the full
name first and the management IP second; the operator's / imported name wins over the discovered
sysName and discovery never replaces it; with no valid name the IP is shown with «nombre pendiente»;
an event keeps the name of its moment and a name shown as current says so."""

import re

from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import candidates
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.events import event_ident
from ztnms.core.models import Alert, Event, Node, NodeCandidate, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "alerting"])
PE_NAME = "PE-RAN-NE40E-ZM982-SANTIAGO-CENTRO-NORTE-01"
CSG_NAME = "CSG-ATN950B-FS764-LA-FLORIDA-COMPLEJO-NORTE-ANTENA-02"
RENAMED_OLD = "CSG-VIEJO-NOMBRE-TXN01-SECTOR-A"
RENAMED_NEW = "CSG-NUEVO-NOMBRE-TXN01-SECTOR-A-REEMPLAZADO"
NEMO = "TXN"
IPS = {
    "pe": "198.18.241.1",
    "csg": "198.18.241.2",
    "renamed": "198.18.241.3",
    "pending": "198.18.241.4",
    "legacy": "198.18.241.5",
}


async def _wipe_db(db) -> None:  # type: ignore[no-untyped-def]
    sites = select(Site.id).where(Site.nemonico.like(f"{NEMO}%"))
    nodes = select(Node.id).where(Node.site_id.in_(sites))
    await db.execute(delete(Alert).where(Alert.node_id.in_(nodes)))
    await db.execute(delete(Event).where(Event.node_id.in_(nodes)))
    await db.execute(delete(Event).where(Event.message.like("tn-ident:%")))
    await db.execute(delete(NodeCandidate).where(NodeCandidate.mgmt_ip.in_(list(IPS.values()))))
    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
    await db.execute(delete(Site).where(Site.nemonico.like(f"{NEMO}%")))


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    ids: dict[str, int] = {}
    try:
        async with create_session_factory(engine)() as db:
            await _wipe_db(db)
            ra = Site(name="TXN01 sitio R/E", nemonico=f"{NEMO}01", tipo="RE")
            pop = Site(name="TXN02 sitio POP", nemonico=f"{NEMO}02", tipo="POP")
            db.add_all([ra, pop])
            await db.flush()
            spec = [
                (
                    "pe",
                    pop.id,
                    "PE",
                    PE_NAME,
                    "sysname-pe-discovered",
                    "Huawei",
                    "NE40E-X8A con un nombre de modelo largo",
                    "VRP V800R021C10SPC600T",
                ),
                ("csg", ra.id, "acceso", CSG_NAME, None, "Huawei", "ATN 950B", "V300R020C10SPC500"),
                (
                    "renamed",
                    ra.id,
                    "acceso",
                    RENAMED_NEW,
                    "sysname-del-equipo",
                    "Huawei",
                    "ATN 910C",
                    "V200R019",
                ),
                ("pending", ra.id, "acceso", None, "<private>", None, None, None),
                ("legacy", ra.id, "acceso", None, "discovered-sysname-only", None, None, None),
            ]
            for key, sid, role, name, sysn, vendor, model, osv in spec:
                node = Node(
                    mgmt_ip=IPS[key],
                    role=role,
                    site_id=sid,
                    display_name=name,
                    sys_name=sysn,
                    vendor=vendor,
                    model=model,
                    os_version=osv,
                    status="ok",
                    tipo="ATN" if role == "acceso" else "PE",
                )
                db.add(node)
                await db.flush()
                ids[key] = node.id
            # events: the renamed node had another name when its event happened; the legacy event kept nothing
            db.add(
                Event(
                    kind="status",
                    message="tn-ident: antes del cambio de nombre",
                    node_id=ids["renamed"],
                    data={
                        "node": {
                            "id": ids["renamed"],
                            "ip": IPS["renamed"],
                            "name": RENAMED_OLD,
                            "site": f"{NEMO}01",
                        }
                    },
                )
            )
            db.add(
                Event(
                    kind="status",
                    message="tn-ident: evento de un PE",
                    node_id=ids["pe"],
                    data={
                        "node": {
                            "id": ids["pe"],
                            "ip": IPS["pe"],
                            "name": PE_NAME,
                            "site": f"{NEMO}02",
                        }
                    },
                )
            )
            db.add(
                Event(
                    kind="status",
                    message="tn-ident: evento antiguo sin nombre",
                    node_id=ids["csg"],
                    data={},
                )
            )
            db.add(
                Event(
                    kind="status",
                    message="tn-ident: nodo sin nombre válido",
                    node_id=ids["pending"],
                    data={"node": {"id": ids["pending"], "ip": IPS["pending"], "name": None}},
                )
            )
            for key, sev in (("pe", "critical"), ("csg", "warning"), ("pending", "warning")):
                db.add(
                    Alert(
                        dedup_key=f"tn-ident:{key}",
                        source="rule",
                        node_id=ids[key],
                        severity=sev,
                        state="active",
                        title=f"Alerta de prueba {key}",
                        detail={},
                    )
                )
            await db.commit()
    finally:
        await engine.dispose()
    return ids


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await _wipe_db(db)
            await db.commit()
    finally:
        await engine.dispose()


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_name_precedence_and_pending() -> None:
    n = Node(mgmt_ip="198.18.241.9", role="otro", site_id=1)
    assert n.shown_name is None and n.name_pending and n.label == "198.18.241.9"
    n.sys_name = "<private>"
    assert n.name_pending  # a placeholder is not a name
    n.sys_name = "discovered"
    assert n.shown_name == "discovered" and not n.name_pending
    n.attrs = {"given_name": "from-an-old-import"}
    assert n.shown_name == "from-an-old-import"  # an older import's name beats the sysName
    n.display_name = "operator-name"
    assert n.shown_name == "operator-name" and n.discovered_name == "discovered"
    assert n.label == "operator-name"


def test_discovery_never_replaces_the_operators_name(settings: Settings) -> None:
    node = Node(mgmt_ip="198.18.241.8", role="otro", site_id=1, display_name="NOMBRE-DEL-OPERADOR")
    inv.apply_fingerprint(
        node, {"sys_name": "sysname-del-equipo", "vendor": "Huawei", "model": "X"}
    )
    assert node.sys_name == "sysname-del-equipo"  # the device's own name is kept apart
    assert node.display_name == "NOMBRE-DEL-OPERADOR" and node.shown_name == "NOMBRE-DEL-OPERADOR"
    inv.apply_fingerprint(node, {"sys_name": "otro-sysname"})  # a second discovery
    assert node.shown_name == "NOMBRE-DEL-OPERADOR"

    # an imported name is the operator's: it goes to display_name, not to sys_name
    async def go() -> tuple[str | None, str | None]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await _wipe_db(db)
                site = Site(name="TXN09 imp", nemonico=f"{NEMO}09")
                db.add(site)
                await db.flush()
                row = NodeCandidate(
                    batch="tn-ident-batch",
                    source="xlsx",
                    mgmt_ip=IPS["legacy"],
                    status=candidates.Status.PENDING,
                    data={
                        "kind": "node",
                        "action": "create",
                        "site_id": site.id,
                        "nemonico": f"{NEMO}09",
                        "name": "NOMBRE-IMPORTADO-COMPLETO-DEL-PE",
                        "pop": {},
                        "role": "otro",
                    },
                )
                db.add(row)
                await db.flush()
                await candidates.confirm_rows(db, [row], user_id=None)
                created = (
                    await db.execute(select(Node).where(Node.mgmt_ip == IPS["legacy"]))
                ).scalar_one()
                inv.apply_fingerprint(
                    created, {"sys_name": "sysname-descubierto"}
                )  # discovery runs after the import
                out = (created.display_name, created.shown_name)
                await db.rollback()
                return out
        finally:
            await engine.dispose()

    display, shown = run(go())
    assert display == "NOMBRE-IMPORTADO-COMPLETO-DEL-PE" and shown == display


def test_migration_moves_the_legacy_given_name(settings: Settings) -> None:
    async def go() -> list[tuple[str | None, bool]]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await _wipe_db(db)
                site = Site(name="TXN08 mig", nemonico=f"{NEMO}08")
                db.add(site)
                await db.flush()
                db.add_all(
                    [
                        Node(
                            mgmt_ip="198.18.241.20",
                            role="otro",
                            site_id=site.id,
                            sys_name="descubierto",
                            attrs={"given_name": "NOMBRE-VIEJO-IMPORTADO"},
                        ),
                        Node(
                            mgmt_ip="198.18.241.21",
                            role="otro",
                            site_id=site.id,
                            display_name="DEL-OPERADOR",
                            attrs={"given_name": "no-debe-pisar"},
                        ),
                        Node(
                            mgmt_ip="198.18.241.22",
                            role="otro",
                            site_id=site.id,
                            sys_name="solo-sysname",
                        ),
                    ]
                )
                await db.flush()
                # the statements of migration 0032
                await db.execute(
                    text(
                        "UPDATE node SET display_name = left(btrim(attrs ->> 'given_name'), 255) WHERE (display_name IS NULL OR btrim(display_name) = '') AND btrim(coalesce(attrs ->> 'given_name', '')) <> ''"
                    )
                )
                await db.execute(
                    text("UPDATE node SET attrs = attrs - 'given_name' WHERE attrs ? 'given_name'")
                )
                await db.flush()
                rows = (
                    await db.execute(
                        select(Node.display_name, Node.attrs)
                        .where(Node.site_id == site.id)
                        .order_by(Node.mgmt_ip)
                    )
                ).all()
                out = [(d, "given_name" in (a or {})) for d, a in rows]
                await db.rollback()
                return out
        finally:
            await engine.dispose()

    assert run(go()) == [("NOMBRE-VIEJO-IMPORTADO", False), ("DEL-OPERADOR", False), (None, False)]


def test_event_ident_keeps_the_name_of_the_moment() -> None:
    n = Node(id=7, mgmt_ip="198.18.241.7", role="otro", site_id=1, display_name="NOMBRE-DE-HOY")
    old = Event(
        kind="status",
        message="m",
        node_id=7,
        data={"node": {"ip": "198.18.241.7", "name": "NOMBRE-DE-ANTES"}},
    )
    got = event_ident(old, n)
    assert (
        got["name"] == "NOMBRE-DE-ANTES"
        and got["current_name"] == "NOMBRE-DE-HOY"
        and not got["name_is_current"]
    )
    bare = Event(kind="status", message="m", node_id=7, data={})
    got = event_ident(bare, n)
    assert (
        got["name"] == "NOMBRE-DE-HOY" and got["name_is_current"] and got["current_name"] is None
    )  # says it is the current one
    same = Event(
        kind="status",
        message="m",
        node_id=7,
        data={"node": {"name": "NOMBRE-DE-HOY", "ip": "198.18.241.7"}},
    )
    assert event_ident(same, n)["current_name"] is None
    gone = Event(
        kind="status",
        message="m",
        node_id=None,
        data={"node": {"name": "ELIMINADO-01", "ip": "198.18.241.6"}},
    )
    assert event_ident(gone, None)["name"] == "ELIMINADO-01" and event_ident(gone, None)["deleted"]


def test_screens_show_name_then_ip_and_pending_when_there_is_no_name(settings: Settings) -> None:
    ids = run(_seed(settings))
    try:
        with client_for(settings, MODULES) as c:
            login(c, make_user(settings, UserRole.ADMIN))
            # Inventory → Nodos: the full name as the main line, the IP as the second, links to the node
            page = (
                c.get(f"/inventory/nodes?pop={NEMO}01").text
                + c.get(f"/inventory/nodes?pop={NEMO}02").text
            )
            for name, key in ((PE_NAME, "pe"), (CSG_NAME, "csg"), (RENAMED_NEW, "renamed")):
                assert re.search(
                    rf'<a class="node-name" href="/inventory/nodes/{ids[key]}">{re.escape(name)}</a><span class="node-ip">{re.escape(IPS[key])}</span>',
                    page,
                ), name
            pend = re.search(
                rf'<a class="node-name" href="/inventory/nodes/{ids["pending"]}">{re.escape(IPS["pending"])}</a><span class="node-ip pending">nombre pendiente</span>',
                page,
            )
            assert pend, "no valid name: the IP and «nombre pendiente»"
            assert (
                "sysName: sysname-pe-discovered" in page and "sysName: sysname-del-equipo" in page
            )  # the discovered name as a secondary note
            assert (
                f'discovered-sysname-only</a><span class="node-ip">{IPS["legacy"]}</span>' in page
            )  # a node with only a discovered sysName shows it
            assert (
                '<span class="site-type" title="Radio Estación (R/E)">R/E</span>' in page
                and ">POP</span>" in page
            )  # site and its type from the inventory
            assert (
                "<th>Nodo</th>" in page
                and "<th>Equipo</th>" in page
                and "<th>Sistema operativo</th>" in page
            )
            assert (
                "NE40E-X8A con un nombre de modelo largo" in page
                and "VRP V800R021C10SPC600T" in page
            )  # long values are complete
            # searching by the operator's name finds the node
            assert PE_NAME in c.get("/inventory/nodes", params={"q": PE_NAME[:20]}).text
            # Alertas: list and detail
            al = c.get("/m/alerting/").text
            assert PE_NAME in al and IPS["pe"] in al and CSG_NAME in al
            assert re.search(
                rf'<a class="node-name" href="/inventory/nodes/{ids["pending"]}">{re.escape(IPS["pending"])}</a><span class="node-ip pending">nombre pendiente</span>',
                al,
            )
            alert_id = run(_alert_id(settings, ids["pe"]))
            det = _text(c.get(f"/m/alerting/alert/{alert_id}").text)
            assert PE_NAME in det and IPS["pe"] in det
            # Eventos: the name of the moment, and the current one said as such
            ev = c.get("/events").text
            assert RENAMED_OLD in ev
            assert "hoy: " + RENAMED_NEW in _text(ev)  # today's name, said as such
            assert (
                "nombre actual del nodo" in ev
            )  # the old event that kept no name shows today's, labelled
            assert re.search(
                rf'<a class="node-name" href="/inventory/nodes/{ids["pending"]}">{re.escape(IPS["pending"])}</a><span class="node-ip pending">nombre pendiente</span>',
                ev,
            )
            renamed_event = run(_event_id(settings, "tn-ident: antes del cambio de nombre"))
            det = _text(c.get(f"/events/{renamed_event}").text)
            assert (
                RENAMED_OLD in det
                and "nombre registrado en el momento del evento" in det
                and "hoy el nodo se llama: " + RENAMED_NEW in det
            )
            old_event = run(_event_id(settings, "tn-ident: evento antiguo sin nombre"))
            assert "nombre actual del nodo (el evento no guardó el nombre de ese momento)" in _text(
                c.get(f"/events/{old_event}").text
            )
            # Actividad reciente del inicio: the name of the moment, and today's said as such
            home = c.get("/", params={"ver": "actividad"}).text
            assert RENAMED_OLD in home and PE_NAME in home
            assert "hoy: " + RENAMED_NEW in _text(home)
    finally:
        run(_wipe(settings))
        cleanup(settings)


async def _alert_id(settings: Settings, node_id: int) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (await db.execute(select(Alert.id).where(Alert.node_id == node_id))).scalar_one()
            )
    finally:
        await engine.dispose()


async def _event_id(settings: Settings, message: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (await db.execute(select(Event.id).where(Event.message == message))).scalar_one()
            )
    finally:
        await engine.dispose()
