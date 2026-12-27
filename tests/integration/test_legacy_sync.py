"""M14 migration mode: save an import, match its items to the node's catalog by OID, activate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    run,
)
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AuditLog,
    CatalogItem,
    LegacyImport,
    MonitoredItem,
    Node,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.discovery import legacy_api, legacy_sync

IP = "198.18.210.1"  # the host of lab/import/zabbix-m14.json
MODS = ["about", "snmp", "discovery"]
FIX = Path(__file__).parents[2] / "lab/import/zabbix-m14.json"


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Any:
    wipe(settings)
    yield
    wipe(settings)


def wipe(settings: Settings) -> None:
    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(delete(LegacyImport))
                await db.commit()
        finally:
            await engine.dispose()

    run(go())
    cleanup(settings)


async def seed(settings: Settings, *, with_catalog: bool = True) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name=f"{PREFIX}m14sync", nemonico="M14SYNC")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip=IP, site_id=site.id, role="otro", display_name="tw-m14")
            db.add(node)
            await db.flush()
            if with_catalog:
                db.add(
                    CatalogItem(
                        node_id=node.id,
                        category="base",
                        metric_key="sys.uptime",
                        oid="1.3.6.1.2.1.1.3",
                        value_type="gauge",
                        suggested_interval_s=300,
                    )
                )  # the scalar without its ".0" instance suffix, as the catalog stores it
            await db.commit()
            return int(node.id)
    finally:
        await engine.dispose()


def rows_from_fixture() -> Any:
    from ztnms.modules.discovery import legacy_import

    rows, _ = legacy_import.parse("zabbix", json.loads(FIX.read_text()))
    return rows


def test_items_are_matched_by_oid_and_activated_with_the_source_interval(
    settings: Settings,
) -> None:
    node_id = run(seed(settings))

    async def go() -> tuple[dict[str, int], dict[str, int], list[tuple[str, int, bool]]]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                imp = await legacy_sync.persist(db, "zabbix", None, rows_from_fixture(), "tester")
                planned = await legacy_sync.counts(db, imp)
                done = await legacy_sync.apply(db, imp, "tester")
                again = await legacy_sync.apply(db, imp, "tester")  # idempotent
                mons = (
                    await db.execute(
                        select(
                            MonitoredItem.origin, MonitoredItem.interval_s, MonitoredItem.enabled
                        )
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .where(CatalogItem.node_id == node_id)
                    )
                ).all()
                await db.commit()
                return (
                    planned,
                    {**done, **{f"again_{k}": v for k, v in again.items()}},
                    [(o, i, e) for o, i, e in mons],
                )
        finally:
            await engine.dispose()

    planned, done, mons = run(go())
    assert planned == {"matched": 1}  # the other host has no IP, so it carries no items
    assert done == {"activated": 1}
    assert mons == [("manual", 60, True)]  # the source's 1m interval, the operator's origin


def test_every_unmatched_item_says_why_and_nothing_is_invented(settings: Settings) -> None:
    from ztnms.modules.discovery.legacy_import import Item, Row

    run(seed(settings, with_catalog=False))
    rows = [
        Row(1, "h1", "tw-m14", IP, [
            Item("Sin catálogo", "SNMP_AGENT", "1.3.6.1.2.1.1.3.0", 60),
            Item("Agente", "ZABBIX_PASSIVE", None, 60),
        ]),
        Row(2, "h2", "fuera", "198.18.210.250", [Item("x", "SNMP_AGENT", "1.3.6.1.2.1.1.5.0", 60)]),
    ]  # fmt: skip

    async def go() -> dict[str, str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                imp = await legacy_sync.persist(db, "zabbix", None, rows, "tester")
                done = await legacy_sync.apply(db, imp, "tester")
                states = dict(
                    (
                        await db.execute(
                            select(legacy_sync.LegacyItem.name, legacy_sync.LegacyItem.state)
                        )
                    ).all()
                )
                await db.commit()
                assert done == {}
                return states
        finally:
            await engine.dispose()

    states = run(go())
    assert states == {"Sin catálogo": "no_match", "Agente": "unsupported", "x": "no_node"}


def test_web_flow_save_review_apply_and_audit_without_the_token(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(seed(settings))
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, make_user(settings, UserRole.OPERATOR))
        page = client.get("/m/discovery/legacy")
        assert page.status_code == 200
        assert 'id="legacy-fetch"' not in page.text  # operators cannot read a remote server
        saved = client.post(
            "/m/discovery/legacy/save",
            data={"csrf_token": csrf, "source": "zabbix", "site": "M14SYNC"},
            files={"file": ("export.json", FIX.read_bytes(), "application/json")},
        )
        assert saved.status_code == 303
        review = client.get(saved.headers["location"])
        assert review.status_code == 200
        assert "Equivalente encontrado" in review.text
        assert "1.3.6.1.2.1.1.3.0" in review.text
        imp_id = int(saved.headers["location"].rsplit("/", 1)[1])
        applied = client.post(
            f"/m/discovery/legacy/{imp_id}/apply", data={"csrf_token": csrf_from(review.text)}
        )
        assert applied.status_code == 303
        done = client.get(f"/m/discovery/legacy/{imp_id}")
        assert "Activado" in done.text
        assert 'id="legacy-apply"' not in done.text  # nothing left to activate
        assert client.get("/m/discovery/legacy/999999").status_code == 404
        # reading a remote server is admin-only
        denied = client.post(
            "/api/v1/discovery/legacy-fetch",
            data={
                "csrf_token": csrf,
                "source": "zabbix",
                "site": "M14SYNC",
                "url": "https://z.test",
                "token": "t",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert denied.status_code == 403

    async def fake(url: str, token: str, **_kw: Any) -> dict[str, Any]:
        assert token == "tok-no-debe-quedar-0123"
        return json.loads(FIX.read_text())

    monkeypatch.setattr(legacy_api, "fetch_zabbix", fake)
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, make_user(settings, UserRole.ADMIN))
        assert 'id="legacy-fetch"' in client.get("/m/discovery/legacy").text
        got = client.post(
            "/api/v1/discovery/legacy-fetch",
            data={
                "csrf_token": csrf, "source": "zabbix", "site": "M14SYNC",
                "url": "https://z.test", "token": "tok-no-debe-quedar-0123",
            },
            headers={"X-CSRF-Token": csrf},
        )  # fmt: skip
        assert got.status_code == 303

    async def audited() -> list[str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(select(AuditLog).where(AuditLog.action.like("legacy.%")))
                return [f"{r.action} {r.after} {r.summary}" for r in rows.scalars()]
        finally:
            await engine.dispose()

    entries = run(audited())
    assert {e.split()[0] for e in entries} >= {"legacy.save", "legacy.apply"}
    assert not any("tok-no-debe-quedar" in e for e in entries)


def test_a_host_the_inventory_review_did_not_accept_never_matches_its_items(
    settings: Settings,
) -> None:
    """A2-05: a row the file itself makes ambiguous (repeated IP or reference) or invalid keeps its
    IP, but the node holding it is not proof of identity: its items are not matched nor activated.
    (A name or site that differs from the stored node is NOT a reason: matching by IP is the point
    of a migration.)"""
    from ztnms.modules.discovery.legacy_import import Item, Row

    node_id = run(seed(settings))
    rows = [
        Row(
            1,
            "h1",
            "otro-nombre",
            IP,
            [Item("Uptime", "SNMP_AGENT", "1.3.6.1.2.1.1.3.0", 60)],
            status="conflict",
            reason="Referencia o IP repetida en el archivo.",
        )
    ]

    async def go() -> tuple[dict[str, int], dict[str, int], int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                imp = await legacy_sync.persist(db, "zabbix", None, rows, "tester")
                planned = await legacy_sync.counts(db, imp)
                done = await legacy_sync.apply(db, imp, "tester")
                monitored = (
                    await db.execute(
                        select(MonitoredItem)
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .where(CatalogItem.node_id == node_id)
                    )
                ).all()
                await db.commit()
                return planned, done, len(monitored)
        finally:
            await engine.dispose()

    planned, done, monitored = run(go())
    assert planned == {"rejected": 1}
    assert done == {}
    assert monitored == 0
