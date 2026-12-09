"""M8/D3: Excel import end to end (synthetic data only, IPs in 198.18.79.0/24).

upload, map columns, preview (nothing created), confirm; idempotent; updates; POP-only; no community
mapping; the audit keeps counts and a file hash, never row contents.
"""

import io
import re

import openpyxl
from sqlalchemy import delete, func, select, text

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    run,
)
from ztnms.core import monpolicy
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AuditLog,
    ImportUpload,
    MonitoringPolicyBinding,
    Node,
    NodeCandidate,
    NodeStage,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
HEADER = [
    "IP_NOC",
    "HOSTNAME",
    "EQUIPO_POP",
    "VENDOR",
    "ROL",
    "COMUNIDAD_SNMP",
    "LAT",
    "LON",
    "COMUNA",
]
ROWS = [
    # ip, hostname, pop column, vendor, role, community (must be ignored), lat, lon, comuna
    [
        "198.18.79.1",
        "CSG-0000-XX-LUGAR-PCS-TXA101",
        "",
        "Ericsson",
        "acceso",
        "secret-one",
        -33.4,
        -70.6,
        "Lugar A",
    ],
    [
        "198.18.79.2",
        "CSG-0000-XX-OTRO-PCS-TXA102",
        "",
        "Ericsson",
        "acceso",
        "secret-two",
        -33.5,
        -70.7,
        "Lugar B",
    ],
    [
        "198.18.79.3",
        "PE-RAN-CIUDAD-001",
        "TXRE001",
        "Huawei",
        "PE",
        "secret-three",
        -33.6,
        -70.8,
        "Ciudad",
    ],
    ["198.18.79.4", "CAB1-ATN-LUGAR-TXA101", "", "Huawei", "acceso", "", None, None, ""],
    ["198.18.79.5", "RTR-SIN-NEMONICO", "", "Cisco", "P", "", None, None, ""],
    ["198.18.79.6", "CSG-0000-XX-MAL-ZZ901-PCS", "", "Ericsson", "acceso", "", None, None, ""],
    ["no-es-ip", "x", "TXA999", "Huawei", "PE", "", None, None, ""],
    ["198.18.79.1", "REPETIDA", "", "Ericsson", "acceso", "", None, None, ""],
]
SECRETS = ("secret-one", "secret-two", "secret-three")


def xlsx(rows: list[list[object]], header: list[str] = HEADER) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(header)
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Node).where(text("host(mgmt_ip) LIKE '198.18.79.%'")))
            await db.execute(
                delete(Site).where(
                    Site.nemonico.like("TX%") | (Site.name == "SIN-POP") | Site.name.like("TX%")
                )
            )
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "xlsx"))
            await db.execute(delete(ImportUpload))
            await db.commit()
    finally:
        await engine.dispose()


async def _state(settings: Settings) -> dict[str, object]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = (
                await db.execute(
                    select(func.host(Node.mgmt_ip), Site.nemonico, Site.name, Node.attrs)
                    .join(Site, Site.id == Node.site_id)
                    .where(text("host(node.mgmt_ip) LIKE '198.18.79.%'"))
                )
            ).all()
            return {
                "nodes": {ip: (nem, name, attrs) for ip, nem, name, attrs in nodes},
                "pops": {
                    s.nemonico: s
                    for s in (
                        await db.execute(select(Site).where(Site.nemonico.like("TX%")))
                    ).scalars()
                },
                "stages": (
                    await db.execute(
                        select(func.count())
                        .select_from(NodeStage)
                        .join(Node, Node.id == NodeStage.node_id)
                        .where(text("host(node.mgmt_ip) LIKE '198.18.79.%'"))
                    )
                ).scalar_one(),
                "staged": (
                    await db.execute(select(func.count()).select_from(ImportUpload))
                ).scalar_one(),
                "audit": [
                    (a.action, str(a.after), a.summary)
                    for a in (
                        await db.execute(
                            select(AuditLog)
                            .where(
                                AuditLog.action.in_(
                                    ("candidate.upload", "candidate.preview", "candidate.confirm")
                                )
                            )
                            .order_by(AuditLog.id.desc())
                            .limit(8)
                        )
                    ).scalars()
                ],
            }
    finally:
        await engine.dispose()


def _upload(c, token: str, data: bytes):  # type: ignore[no-untyped-def]
    return c.post(
        "/m/discovery/bulk",
        data={"csrf_token": token},
        files={"file": ("inventario.xlsx", data, "application/octet-stream")},
    )


def _map(c, upload_url: str, **overrides: str):  # type: ignore[no-untyped-def]
    page = c.get(upload_url)
    assert page.status_code == 200, page.text
    token = csrf_from(page.text)
    form = {
        "csrf_token": token,
        "mode": "nodes",
        "extract": "1",
        "on_existing": "skip",
        "role": "otro",
    }
    # the page proposes a mapping: take its selected options as the operator would
    for sel in re.finditer(r'<select name="(map_\w+)">(.*?)</select>', page.text, re.S):
        chosen = re.search(r'<option value="(\d+)" selected', sel.group(2))
        if chosen:
            form[sel.group(1)] = chosen.group(1)
    form.update(overrides)
    return page, c.post(upload_url, data=form)


def test_excel_import_flow(settings: Settings) -> None:
    run(_wipe(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="xlop")
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, operator)
            r = _upload(c, token, xlsx(ROWS))
            assert r.status_code == 303, r.text
            upload_url = r.headers["location"]
            assert "/bulk/map/" in upload_url
            page, mapped = _map(c, upload_url)
            # the proposal maps the obvious columns and NEVER the community column
            assert "COMUNIDAD_SNMP" in page.text  # shown in the sample...
            assert "map_" in page.text
            assert "parecen contener credenciales" in page.text  # ...but flagged and ignored
            assert not re.search(r'<option value="5"', page.text)  # not offered as a choice
            assert mapped.status_code == 303, mapped.text
            preview_url = mapped.headers["location"]
            prev = c.get(preview_url)
            assert prev.status_code == 200
            state = run(_state(settings))
            assert state["nodes"] == {}  # the preview creates nothing
            assert state["pops"] == {}
            assert state["staged"] == 0  # the staged cells are gone once the preview exists
            assert "Sitios nuevos a crear: <strong>3</strong>" in prev.text
            for needle in ("se agregará", "error", "duplicado", "sin sitio", "nemónico dudoso"):
                assert needle in prev.text, needle
            # confirm, without launching discovery
            confirm = c.post(
                preview_url.split("?")[0] + "/confirm", data={"csrf_token": csrf_from(prev.text)}
            )
            assert confirm.status_code == 303, confirm.text
            assert confirm.headers["location"].endswith("/progress")  # runs in the background
            assert run(_drain_jobs(settings)) == ["done"]
            progress = c.get(confirm.headers["location"])
            assert "Terminada" in progress.text
            assert "4</strong> nodos creados" in progress.text
            state = run(_state(settings))
            nodes = state["nodes"]
            assert isinstance(nodes, dict)
            assert nodes["198.18.79.1"][0] == "TXA101"  # last segment of an access hostname
            assert nodes["198.18.79.2"][0] == "TXA102"
            assert nodes["198.18.79.3"][0] == "TXRE001"  # PE: from the file's column
            assert nodes["198.18.79.4"][0] == "TXA101"  # same POP, second node
            # no rule gave them a POP ("PCS" is not a mnemonic): a node needs a POP, so they are NOT
            # created (the preview listed them as «sin POP»), and there is no holding site any more
            assert "198.18.79.5" not in nodes
            assert "198.18.79.6" not in nodes
            assert len(nodes) == 4  # invalid IP, the repeated one and the two without POP
            pops = state["pops"]
            assert isinstance(pops, dict)
            assert set(pops) == {"TXA101", "TXA102", "TXRE001"}
            assert pops["TXA101"].comuna == "Lugar A"  # filled from the file
            assert (pops["TXA101"].lat, pops["TXA101"].lon) == (-33.4, -70.6)
            assert state["stages"] == 0  # "lanzar discovery" was off: nothing queued
            # the audit has counts and the file hash, never rows, IPs or communities
            blob = " ".join(f"{a[0]} {a[1]} {a[2]}" for a in state["audit"])  # type: ignore[attr-defined]
            assert "198.18.79" not in blob
            assert not any(s in blob for s in SECRETS)
            assert "sha256" in blob
            # the community column never reached the database
            assert run(_community_leak(settings)) == 0

            # idempotent: the same file again changes nothing and proposes nothing
            r2 = _upload(c, token, xlsx(ROWS))
            _, again = _map(c, r2.headers["location"])
            prev2 = c.get(again.headers["location"])
            assert "<strong>0</strong> por agregar" in prev2.text
            assert "en conflicto" not in prev2.text
            state2 = run(_state(settings))
            assert len(state2["nodes"]) == 4  # type: ignore[arg-type]

            # a node that exists with another POP: conflict, then "update" moves it
            moved = [["198.18.79.1", "x", "TXA102", "Ericsson", "acceso", "", None, None, ""]]
            r3 = _upload(c, token, xlsx(moved))
            _, skip = _map(c, r3.headers["location"], on_existing="skip")
            assert "en conflicto" in c.get(skip.headers["location"]).text
            r4 = _upload(c, token, xlsx(moved))
            _, upd = _map(c, r4.headers["location"], on_existing="update")
            p4 = c.get(upd.headers["location"])
            assert "se actualizará" in p4.text
            assert (
                c.post(
                    upd.headers["location"].split("?")[0] + "/confirm",
                    data={"csrf_token": csrf_from(p4.text)},
                ).status_code
                == 303
            )
            assert run(_drain_jobs(settings)) == ["done"]
            assert run(_state(settings))["nodes"]["198.18.79.1"][0] == "TXA102"  # type: ignore[index]

            # POP-only import (no nodes), with an existing POP left untouched
            pop_rows = [
                ["TXB001", "Pop B", "NOC", -33.1, -70.1, "Comuna B"],
                ["TXA102", "", "", None, None, ""],
            ]
            hdr = ["POP", "NOMBRE", "TIPO", "LAT", "LON", "COMUNA"]
            r5 = _upload(c, token, xlsx(pop_rows, hdr))
            _, pm = _map(c, r5.headers["location"], mode="pops")
            p5 = c.get(pm.headers["location"])
            assert "Sitios nuevos a crear: <strong>1</strong>" in p5.text
            assert (
                c.post(
                    pm.headers["location"].split("?")[0] + "/confirm",
                    data={"csrf_token": csrf_from(p5.text)},
                ).status_code
                == 303
            )
            assert run(_drain_jobs(settings)) == ["done"]
            state5 = run(_state(settings))
            assert "TXB001" in state5["pops"]  # type: ignore[operator]
            assert state5["pops"]["TXB001"].tipo == "NOC"  # type: ignore[index]
            assert len(state5["nodes"]) == 4  # type: ignore[arg-type]

            # hostile / wrong files are refused with a message, nothing staged
            assert _upload(c, token, b"PK\x03\x04junk").status_code == 400
            assert _upload(c, token, b"a,b\n1,2\n").status_code == 400
            assert run(_state(settings))["staged"] == 0
            # a viewer cannot import
            c.cookies.clear()
            tv = login(c, make_user(settings, UserRole.VIEWER, tag="xlvw"))
            assert _upload(c, tv, xlsx(ROWS)).status_code == 403
    finally:
        run(_wipe(settings))  # the nodes first: they reference the credential
        cleanup(settings)


async def _community_leak(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            found = 0
            for table in ("node", "node_candidate", "snmp_credential", "site", "audit_log"):
                for secret in SECRETS:
                    found += (
                        await db.execute(
                            text(f"SELECT count(*) FROM {table} t WHERE t::text LIKE :p"),  # noqa: S608
                            {"p": f"%{secret}%"},
                        )
                    ).scalar_one()
            return int(found)
    finally:
        await engine.dispose()


async def _drain_jobs(settings: Settings) -> list[str]:
    """What the worker does: claim and run every queued import job; returns their final status."""
    from ztnms.core import import_jobs
    from ztnms.core.models import ImportJob

    engine = create_engine(settings, pool_size=2)
    factory = create_session_factory(engine)
    done: list[str] = []
    try:
        while (job_id := await import_jobs.claim(factory)) is not None:
            await import_jobs.run_job(factory, job_id, [], concurrency=5, poll_s=0.01)
            async with factory() as db:
                job = await db.get(ImportJob, job_id)
                assert job is not None
                done.append(job.status)
        return done
    finally:
        await engine.dispose()


def test_the_column_screen_offers_the_batch_defaults(settings: Settings) -> None:
    """The Excel mapping screen has the same «Lo que se aplica a este lote» as the paste flow: a
    SAVED credential and a default POP chosen there apply to the rows the file does not resolve."""
    from tests.integration.test_web_discovery import create_credential

    run(_wipe(settings))
    admin = make_user(settings, UserRole.ADMIN, tag="xlbd")
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, admin)
            cred = create_credential(c, token, f"{PREFIX}xlbd-cred", version="v2c", community="x")
            r = _upload(c, token, xlsx(ROWS))
            page = c.get(r.headers["location"]).text
            assert "Lo que se aplica a este lote" in page
            for field in ("snmp1", "snmp2", "cli1", "cli2", "protocolo", "site_id"):
                assert f'name="{field}"' in page, field
            assert f"{PREFIX}xlbd-cred" in page  # the saved credentials are offered
            assert 'name="use_base"' not in page  # what to monitor is chosen after the scan
            assert 'name="policy_id"' in page  # a saved policy can be chosen for the batch
            assert page.count('name="snmp1"') == 1  # no duplicate hidden copy
            # what was chosen on the first screen arrives preselected, in the same table
            carried = c.get(r.headers["location"], params={"snmp1": str(cred)})
            assert f'<option value="{cred}" selected' in carried.text
            assert carried.text.count('name="snmp1"') == 1
            _, mapped = _map(c, r.headers["location"], snmp1=str(cred))
            assert mapped.status_code == 303, mapped.text
            prev = c.get(mapped.headers["location"])
            c.post(
                mapped.headers["location"].split("?")[0] + "/confirm",
                data={"csrf_token": csrf_from(prev.text)},
            )
            run(_drain_jobs(settings))

            async def creds() -> set[int | None]:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        rows = await db.execute(
                            select(Node.snmp_credential_id).where(
                                text("host(mgmt_ip) LIKE '198.18.79.%'")
                            )
                        )
                        return set(rows.scalars())
                finally:
                    await engine.dispose()

            assert run(creds()) == {cred}  # every created row got the batch credential
    finally:
        run(_wipe(settings))  # the nodes first: they reference the credential
        cleanup(settings)


async def _batch_state(
    settings: Settings,
) -> tuple[dict[str, tuple[int | None, int | None]], list[tuple[int, str]]]:
    """(snmp primary, backup) of each created node by IP, and the batch bindings (policy, scope)."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = (
                await db.execute(
                    select(
                        func.host(Node.mgmt_ip),
                        Node.snmp_credential_id,
                        Node.snmp_credential_alt_id,
                    ).where(text("host(node.mgmt_ip) LIKE '198.18.79.%'"))
                )
            ).all()
            bindings = (
                await db.execute(
                    select(
                        MonitoringPolicyBinding.policy_id, MonitoringPolicyBinding.scope_type
                    ).where(MonitoringPolicyBinding.scope_type == "lote")
                )
            ).all()
            return ({ip: (a, b) for ip, a, b in nodes}, [(a, b) for a, b in bindings])
    finally:
        await engine.dispose()


def _confirm(c, mapped, token: str, action: str = "") -> str:  # type: ignore[no-untyped-def]
    """Preview and confirm a mapped upload; returns the preview page (the worker is drained)."""
    prev = c.get(mapped.headers["location"])
    assert prev.status_code == 200, prev.text
    done = c.post(
        mapped.headers["location"].split("?")[0] + "/confirm",
        data={"csrf_token": csrf_from(prev.text), "action": action},
    )
    assert done.status_code == 303, done.text
    return prev.text


def test_an_excel_without_credential_columns_takes_the_batch_credentials_and_policy(
    settings: Settings,
) -> None:
    """The file has no credential or policy column: the batch's primary and backup SNMP credential
    fill every row, and the chosen policy is bound ONCE to the batch (applied when the discovery
    ends, by the same mechanism as the manual «Aplicar política»)."""
    from tests.integration.test_web_discovery import create_credential

    run(_wipe(settings))
    admin = make_user(settings, UserRole.ADMIN, tag="xlbdef")
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, admin)
            prim = create_credential(c, token, f"{PREFIX}xld-a", version="v2c", community="a")
            alt = create_credential(c, token, f"{PREFIX}xld-b", version="v2c", community="b")

            async def make_policy() -> int:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        pol = await monpolicy.create_policy(
                            db,
                            f"{PREFIX}xld-pol",
                            "",
                            [{"category": "base", "match": {"select": "all"}}],
                            user_id=None,
                        )
                        await db.commit()
                        return pol.id
                finally:
                    await engine.dispose()

            policy = run(make_policy())
            rows = [
                ["198.18.79.11", "NODO-A", "TXA791"],
                ["198.18.79.12", "NODO-B", "TXA791"],
            ]
            r = _upload(c, token, xlsx(rows, ["IP_NOC", "HOSTNAME", "EQUIPO_POP"]))
            _, mapped = _map(
                c, r.headers["location"], snmp1=str(prim), snmp2=str(alt), policy_id=str(policy)
            )
            assert mapped.status_code == 303, mapped.text
            _confirm(c, mapped, token, action="policy")  # only then is the load's policy bound
            assert run(_drain_jobs(settings)) == ["done"]
            by_ip, bindings = run(_batch_state(settings))
            assert by_ip == {"198.18.79.11": (prim, alt), "198.18.79.12": (prim, alt)}
            assert bindings == [(policy, "lote")]  # one binding for the whole batch
    finally:
        run(_wipe(settings))  # the nodes first: they reference the credentials
        cleanup(settings)


def test_an_excel_credential_column_overrides_the_batch_default_per_row(
    settings: Settings,
) -> None:
    """With a credential column, the row's own name wins; an empty cell takes the batch default; a
    name that does not exist is explained and the row is NOT created with the default instead."""
    from tests.integration.test_web_discovery import create_credential

    run(_wipe(settings))
    admin = make_user(settings, UserRole.ADMIN, tag="xlbcol")
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, admin)
            default = create_credential(c, token, f"{PREFIX}xlc-d", version="v2c", community="d")
            own = create_credential(c, token, f"{PREFIX}xlc-o", version="v2c", community="o")
            header = ["IP_NOC", "HOSTNAME", "EQUIPO_POP", "CREDENCIAL_SNMP_PRIMARIA"]
            rows = [
                ["198.18.79.21", "NODO-A", "TXA792", f"{PREFIX}xlc-o"],  # its own credential
                ["198.18.79.22", "NODO-B", "TXA792", ""],  # empty cell: the batch default
                ["198.18.79.23", "NODO-C", "TXA792", "no-existe"],  # unknown: explained, not made
            ]
            r = _upload(c, token, xlsx(rows, header))
            page, mapped = _map(c, r.headers["location"], snmp1=str(default))
            assert "CREDENCIAL_SNMP_PRIMARIA" in page.text
            assert mapped.status_code == 303, mapped.text
            preview = _confirm(c, mapped, token)
            assert "el perfil SNMP «no-existe» no existe" in preview
            assert run(_drain_jobs(settings)) == ["done"]
            by_ip, bindings = run(_batch_state(settings))
            assert by_ip == {"198.18.79.21": (own, None), "198.18.79.22": (default, None)}
            assert bindings == []  # no policy was chosen: nothing is bound
    finally:
        run(_wipe(settings))
        cleanup(settings)
