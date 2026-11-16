"""Import (commit 3): credentials primary/backup, CLI access, categories, the batch's monitoring
policy and the downloadable template. Synthetic data only (198.18.232.0/24, POPs TXD*)."""

import json
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_web_discovery import create_credential
from tests.integration.webtools import PREFIX, cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import candidates as cand
from ztnms.core import cli_credentials as pool
from ztnms.core import import_template, monpolicy
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CatalogItem,
    CliCredential,
    CliCredentialLink,
    MonitoredItem,
    MonitoringPolicyBinding,
    Node,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
HEADER = (
    "ip_gestion,ip_safe,sitio,nodo,tipo_nodo,latitud,longitud,credencial_snmp_primaria,"
    "credencial_snmp_respaldo,credencial_cli_primaria,credencial_cli_respaldo,protocolo,"
    "categorias_monitoreo"
)


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))  # first: the nodes reference the credentials that cleanup() deletes
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TXD%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXD%")))
            mine = select(CliCredential.id).where(CliCredential.name.like(f"{PREFIX}%"))
            await db.execute(
                delete(CliCredentialLink).where(CliCredentialLink.credential_id.in_(mine))
            )
            await db.execute(delete(CliCredential).where(CliCredential.name.like(f"{PREFIX}%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    """Two CLI credentials and a monitoring policy (SNMP credentials come from the web)."""
    box = SecretBox(settings.secret_key)
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids: dict[str, int] = {}
            for key in ("cli_a", "cli_b"):
                cred = CliCredential(
                    name=f"{PREFIX}{key}", username="u",
                    secret_enc=box.encrypt(json.dumps({"password": "x", "enable": ""})),
                )  # fmt: skip
                db.add(cred)
                await db.flush()
                ids[key] = cred.id
            policy = await monpolicy.create_policy(
                db, f"{PREFIX}base", "", [{"category": "base", "match": {"select": "all"}}],
                user_id=None,
            )  # fmt: skip
            ids["policy"] = policy.id
            await db.commit()
            return ids
    finally:
        await engine.dispose()


async def _nodes(settings: Settings) -> dict[str, Node]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (
                await db.execute(
                    select(Node).where(Node.mgmt_ip.in_([f"198.18.232.{i}" for i in range(1, 9)]))
                )
            ).scalars()
            return {str(n.mgmt_ip): n for n in rows}
    finally:
        await engine.dispose()


async def _chain(settings: Settings, node_id: int) -> list[int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await pool.chain(db, "node", node_id)
    finally:
        await engine.dispose()


async def _bindings(settings: Settings) -> list[tuple[int, str, str]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(MonitoringPolicyBinding.policy_id, MonitoringPolicyBinding.scope_type,
                       MonitoringPolicyBinding.scope_value)
                .where(MonitoringPolicyBinding.scope_type == "lote")
            )  # fmt: skip
            return [(a, b, c) for a, b, c in rows]
    finally:
        await engine.dispose()


def test_a_batch_carries_credentials_protocol_categories_and_a_policy(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    seeded = run(_seed(settings))
    snmp_a = create_credential(web, token, f"{PREFIX}snmp_a", version="v2c", community="zt-a")
    snmp_b = create_credential(web, token, f"{PREFIX}snmp_b", version="v2c", community="zt-b")
    text = "\n".join(
        [
            HEADER,
            # everything in the row: primary + backup SNMP, primary + backup CLI, ssh, categories
            f"198.18.232.1,198.18.233.1,TXD01,r6k-1,r6k,-33.45,-70.66,{PREFIX}snmp_a,{PREFIX}snmp_b,"
            f"{PREFIX}cli_a,{PREFIX}cli_b,ssh,cpu;interfaces;bgp",
            # nothing but IP and site: the batch's choices fill the rest
            "198.18.232.2,,TXD01,,atn,,,,,,,,",
            # wrong names and values: explained, not created
            "198.18.232.3,,TXD01,,,,,nope,,,,,",
            f"198.18.232.4,,TXD01,,,,,{PREFIX}snmp_a,{PREFIX}snmp_a,,,,",
            "198.18.232.5,,TXD01,,,,,,,,,rsh,",
            "198.18.232.6,,TXD01,,,,,,,,,,procesos;zzz",
        ]
    )
    r = web.post(
        "/m/discovery/bulk",
        data={
            "csrf_token": token, "list": text, "snmp1": str(snmp_b), "snmp2": str(snmp_a),
            "cli1": str(seeded["cli_b"]), "protocolo": "telnet", "policy_id": str(seeded["policy"]),
            "use_base": "1", "select_base": "all",  # the same fields as the policy table
            "use_optics": "1", "select_optics": "recommended", "only_values_optics": "1",
            "role": "otro",
        },
    )  # fmt: skip
    assert r.status_code == 303, r.text
    assert "/bulk/map/" not in r.headers["location"]
    preview = web.get(r.headers["location"]).text
    assert "el perfil SNMP «nope» no existe" in preview
    assert "debe ser distinta de la primaria" in preview
    assert "protocolo «rsh» desconocido" in preview
    assert "ítem manual" in preview  # «procesos» has no category: said, not guessed
    assert "categoría «zzz» desconocida" in preview
    base = r.headers["location"].split("?")[0]
    batch = base.rsplit("/", 1)[1]
    confirm = web.post(f"{base}/confirm", data={"csrf_token": csrf_from(preview)})
    assert confirm.status_code == 303, confirm.text
    assert run(_drain_jobs(settings)) == ["done"]

    nodes = run(_nodes(settings))
    assert set(nodes) == {"198.18.232.1", "198.18.232.2", "198.18.232.6"}  # the wrong rows were not
    full = nodes["198.18.232.1"]
    assert (str(full.safe_ip), full.tipo, full.role) == ("198.18.233.1", "R6K", "agregacion")
    assert (full.snmp_credential_id, full.snmp_credential_alt_id) == (snmp_a, snmp_b)
    assert full.cli_method == "ssh"
    assert run(_chain(settings, full.id)) == [seeded["cli_a"], seeded["cli_b"]]
    assert [r["category"] for r in full.attrs["monitor_rules"]] == [
        "base",
        "interfaces",
        "protocols",
    ]
    assert all(
        r["match"] == {"select": "all"} for r in full.attrs["monitor_rules"]
    )  # a file column
    assert full.attrs["import_batch"] == batch
    plain = nodes["198.18.232.2"]  # the batch's choices
    assert (plain.snmp_credential_id, plain.snmp_credential_alt_id) == (snmp_b, snmp_a)
    assert plain.cli_method == "telnet"
    assert run(_chain(settings, plain.id)) == [seeded["cli_b"]]
    assert plain.attrs["monitor_rules"] == [  # the batch's table, selectors included
        {"category": "base", "match": {"select": "all"}, "interval_s": None},
        {
            "category": "optics",
            "match": {"select": "recommended", "only_values": True},
            "interval_s": None,
        },
    ]
    assert (plain.tipo, plain.role) == ("ATN", "acceso")
    # ONE binding for the whole batch (not one per node), the policy chosen on the screen
    assert run(_bindings(settings)) == [(seeded["policy"], "lote", batch)]
    # the POP came with its coordinates, created on the fly
    pop = run(_site(settings, "TXD01"))
    assert (pop.lat, pop.lon) == (-33.45, -70.66)


async def _site(settings: Settings, nemo: str) -> Site:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (await db.execute(select(Site).where(Site.nemonico == nemo))).scalar_one()
    finally:
        await engine.dispose()


def test_the_batch_policy_and_the_categories_activate_items_when_discovery_ends(
    settings: Settings,
) -> None:
    """The catalog stage applies bindings: the same two calls it makes, on a node of a batch."""

    async def go() -> tuple[int, int, set[str]]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                from ztnms.core import inventory as inv

                site = await inv.save_site(db, site=None, name=f"{PREFIX}lote site")
                node = await inv.create_node(db, mgmt_ip="198.18.232.8", site_id=site.id)
                node.attrs = {"import_batch": "batch-xyz", "monitor_categories": ["optics"]}
                for cat in ("base", "optics", "interfaces"):
                    db.add(CatalogItem(
                        node_id=node.id, category=cat, metric_key=f"{cat}.x", instance="1",
                        oid="1.3.6.1.2.1.1.3.0", value_type="gauge", suggested_interval_s=300,
                    ))  # fmt: skip
                policy = await monpolicy.create_policy(
                    db, f"{PREFIX}lote", "", [{"category": "base", "match": {"select": "all"}}],
                    user_id=None,
                )  # fmt: skip
                await monpolicy.add_binding(db, policy.id, "lote", "batch-xyz")
                await db.flush()
                assert await monpolicy.bindings_for_node(db, node) == [policy.id]
                assert await monpolicy.nodes_for_scope(db, "lote", "batch-xyz") == [node.id]
                via_policy = await monpolicy.apply_bindings(db, node)
                via_categories = await monpolicy.apply_node_categories(db, node)
                rows = await db.execute(
                    select(CatalogItem.category).join(
                        MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id
                    ).where(CatalogItem.node_id == node.id)
                )  # fmt: skip
                got = {c for (c,) in rows}
                await db.rollback()
                return via_policy, via_categories, got
        finally:
            await engine.dispose()

    via_policy, via_categories, got = run(go())
    assert via_policy == 1  # the policy of the batch chose «base»
    assert via_categories == 1  # the node's own categories chose «optics»
    assert got == {"base", "optics"}  # «interfaces» was in neither: not monitored


def test_the_template_has_the_exact_columns_in_order_and_the_screen_offers_the_controls(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    r = web.get("/m/discovery/bulk/template.csv")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert "plantilla_importacion_nodos.csv" in r.headers["content-disposition"]
    body = r.content.decode("utf-8")
    assert body.startswith("﻿")  # Excel opens it with the accents right
    header = body.lstrip("﻿").strip().split(",")
    assert header[:13] == HEADER.split(",")  # the fixed order of the first block
    assert tuple(header) == import_template.HEADER
    # every template column is recognised by name: a file in this format maps itself
    guess = cand.guess_mapping(header)
    assert len(guess) >= len(header) - 0
    assert sorted(guess.values()) == list(range(len(header)))

    page = web.get("/m/discovery/bulk").text
    for control in ('name="snmp1"', 'name="snmp2"', 'name="cli1"', 'name="cli2"',
                    'name="protocolo"', 'name="policy_id"', 'name="mode"',
                    "Descargar plantilla", "/m/discovery/bulk/template.csv"):  # fmt: skip
        assert control in page, control
    for col in import_template.HEADER:
        assert f"<code>{col}</code>" in page  # the columns are documented on the screen
    for cat in ("base", "interfaces", "optics", "protocols", "mpls", "lldp", "environment"):
        assert f'name="use_{cat}"' in page, cat  # the category table of the monitoring policies
        assert f'name="select_{cat}"' in page
    for selector in ("only_up_interfaces", "only_traffic_interfaces", "only_physical_interfaces",
                     "only_values_optics"):  # fmt: skip
        assert f'name="{selector}"' in page, selector
    assert "misma tabla de las políticas de monitoreo" in page
    assert "umbrales de alerta" in page  # thresholds are the alert rules, said on the screen


def test_an_unrecognised_column_goes_to_the_mapping_with_the_batch_choices_kept(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    seeded = run(_seed(settings))
    r = web.post(
        "/m/discovery/bulk",
        data={
            "csrf_token": token, "list": "ip_gestion,sitio,columna_rara\n198.18.232.7,TXD07,x\n",
            "cli1": str(seeded["cli_a"]), "protocolo": "ssh",
            "use_mpls": "1", "select_mpls": "all", "use_interfaces": "1", "only_up_interfaces": "1",
        },
    )  # fmt: skip
    assert "/bulk/map/" in r.headers["location"]
    page = web.get(r.headers["location"]).text
    # the choices are shown, preselected, in the same section of the first screen (not hidden)
    assert f'<option value="{seeded["cli_a"]}" selected' in page
    assert '<option value="ssh" selected' in page
    assert 'name="use_mpls" value="1" checked' in page  # the table's choices travel through
    assert 'name="only_up_interfaces" value="1" checked' in page


def test_the_documentation_lists_the_same_columns_as_the_template() -> None:
    from pathlib import Path

    doc = (Path(__file__).resolve().parents[2] / "docs/IMPORTACION.md").read_text(encoding="utf-8")
    for col in import_template.HEADER:
        assert f"`{col}`" in doc, col
    assert re.search(r"\| `ip_gestion` \| sí \|", doc)


def test_the_rules_of_a_node_use_the_selectors_of_the_policy_table(settings: Settings) -> None:
    """recommended vs all and «solo con valores»: the same matching as a saved policy."""

    async def go() -> dict[str, set[str]]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                from ztnms.core import inventory as inv

                site = await inv.save_site(db, site=None, name=f"{PREFIX}sel site")
                out: dict[str, set[str]] = {}
                ips = {"recommended": 8, "all": 7, "with_values": 6}
                for label, rule in (
                    ("recommended", {"select": "recommended"}),
                    ("all", {"select": "all"}),
                    ("with_values", {"select": "all", "only_values": True}),
                ):
                    node = await inv.create_node(
                        db, mgmt_ip=f"198.18.232.{ips[label]}", site_id=site.id,
                    )  # fmt: skip
                    node.attrs = {"monitor_rules": [
                        {"category": "optics", "match": rule, "interval_s": None}]}  # fmt: skip
                    for n, (rec, value) in enumerate(((True, -3.0), (False, None), (False, -5.0))):
                        db.add(CatalogItem(
                            node_id=node.id, category="optics", metric_key="optic.rx_power",
                            instance=f"p{n}", oid="1.3.6.1.2.1.1.3.0", value_type="gauge",
                            recommended=rec, suggested_interval_s=300,
                            attrs={"value_at_discovery": value},
                        ))  # fmt: skip
                    await db.flush()
                    await monpolicy.apply_node_categories(db, node)
                    rows = await db.execute(
                        select(CatalogItem.instance)
                        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                        .where(CatalogItem.node_id == node.id)
                    )  # fmt: skip
                    out[label] = {i for (i,) in rows}
                await db.rollback()
                return out
        finally:
            await engine.dispose()

    got = run(go())
    assert got["recommended"] == {"p0"}  # only the starred one
    assert got["all"] == {"p0", "p1", "p2"}
    assert got["with_values"] == {"p0", "p2"}  # «solo con valores»: p1 has no reading
