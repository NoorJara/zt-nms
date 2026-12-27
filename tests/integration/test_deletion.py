# ruff: noqa: E501
"""Piece A: deleting nodes and POPs with what hangs from them. Synthetic data (198.18.245.0/24)."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import deletion
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    Alert,
    AlertRule,
    AuditLog,
    CatalogItem,
    Event,
    Node,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
CODES = ("TXD01", "TXD02")


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.in_(CODES))
            await db.execute(delete(AlertRule).where(AlertRule.name.in_(("r", "r2"))))
            await db.execute(delete(Alert).where(Alert.dedup_key.like("tx:%")))
            await db.execute(delete(Event).where(Event.kind == "x"))
            await db.execute(text("DELETE FROM alert_event WHERE kind = 'x'"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.in_(CODES)))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings, n: int = 2) -> tuple[int, int, list[int]]:
    """Two POPs; POP 1 holds n nodes, the first with an item, samples, an alert, an event, rules."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            a, b = (
                Site(name="a", nemonico="TXD01", tipo="POP"),
                Site(name="b", nemonico="TXD02", tipo="POP"),
            )
            db.add_all([a, b])
            await db.flush()
            nodes = [
                Node(mgmt_ip=f"198.18.245.{i + 1}", role="otro", site_id=a.id) for i in range(n)
            ]
            db.add_all(nodes)
            await db.flush()
            item = CatalogItem(node_id=nodes[0].id, category="base", metric_key="cpu.usage", instance="",
                               oid="1.3.6.1.2.1.1.3", value_type="gauge", recommended=True,
                               suggested_interval_s=300)  # fmt: skip
            db.add(item)
            await db.flush()
            await db.execute(
                text("INSERT INTO sample (time, item_id, value) VALUES (now(), :i, 1)"),
                {"i": item.id},
            )
            await db.execute(
                text("INSERT INTO alert_event (node_id, kind, message) VALUES (:n, 'x', 'm')"),
                {"n": nodes[0].id},
            )
            db.add_all([
                Alert(dedup_key=f"tx:{nodes[0].id}", source="rule", node_id=nodes[0].id, severity="warning", title="t"),
                Event(kind="x", node_id=nodes[0].id, message="m"),
                AlertRule(name="r", metric_key="cpu.usage", scope_kind="node", scope_id=nodes[0].id, op="gt", severity="warning", trigger=1),
                AlertRule(name="r2", metric_key="cpu.usage", scope_kind="item", scope_id=item.id, op="gt", severity="warning", trigger=1),
            ])  # fmt: skip
            await db.commit()
            return int(a.id), int(b.id), [int(x.id) for x in nodes]
    finally:
        await engine.dispose()


async def _left(settings: Settings, node_id: int) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            one = lambda stmt: db.execute(stmt)  # noqa: E731
            return {
                "nodes": int(
                    (await one(select(func.count()).where(Node.id == node_id))).scalar_one()
                ),
                "items": int(
                    (
                        await one(select(func.count()).where(CatalogItem.node_id == node_id))
                    ).scalar_one()
                ),
                "alerts": int(
                    (await one(select(func.count()).where(Alert.node_id == node_id))).scalar_one()
                ),
                "events": int(
                    (await one(select(func.count()).where(Event.node_id == node_id))).scalar_one()
                ),
                "alert_events": int(
                    (
                        await db.execute(
                            text("SELECT count(*) FROM alert_event WHERE node_id=:n"),
                            {"n": node_id},
                        )
                    ).scalar_one()
                ),
                "rules": int(
                    (
                        await one(
                            select(func.count()).where(
                                AlertRule.scope_kind.in_(("node", "item")),
                                AlertRule.name.in_(("r", "r2")),
                            )
                        )
                    ).scalar_one()
                ),
            }
    finally:
        await engine.dispose()


async def _audit_count(settings: Settings, action: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(select(func.count()).where(AuditLog.action == action))
                ).scalar_one()
            )
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def test_single_node_delete_cleans_everything_that_hangs_from_it(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    _, _, nodes = run(_seed(settings))
    page = web.get(f"/inventory/nodes/{nodes[0]}/delete")
    assert page.status_code == 200
    assert "no se puede deshacer" in page.text
    assert "1 ítems de catálogo" in page.text
    r = web.post(f"/inventory/nodes/{nodes[0]}/delete", data={"csrf_token": token})
    assert r.status_code == 303
    assert set(run(_left(settings, nodes[0])).values()) == {0}
    assert run(_audit_count(settings, "node.delete")) >= 1


def test_bulk_and_pop_deletion_are_admin_only(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    a, _, nodes = run(_seed(settings))
    r = web.post("/inventory/nodes/delete/preview", data={"csrf_token": token, "node_ids": nodes})
    assert r.status_code == 403
    assert (
        web.post(
            "/inventory/nodes/delete", data={"csrf_token": token, "node_ids": nodes}
        ).status_code
        == 403
    )
    assert web.get(f"/inventory/pops/{a}/delete").status_code == 403
    assert web.post(f"/inventory/pops/{a}/delete", data={"csrf_token": token}).status_code == 403


def test_bulk_delete_previews_then_deletes(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _, _, nodes = run(_seed(settings))
    prev = web.post(
        "/inventory/nodes/delete/preview", data={"csrf_token": token, "node_ids": nodes}
    )
    assert prev.status_code == 200
    assert "Borrar 2 nodos" in prev.text
    r = web.post("/inventory/nodes/delete", data={"csrf_token": token, "node_ids": nodes})
    assert r.status_code == 303
    assert run(_left(settings, nodes[0]))["nodes"] == 0


def test_a_big_batch_needs_the_count_typed(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _, _, nodes = run(_seed(settings, n=deletion.CONFIRM_THRESHOLD))
    data = {"csrf_token": token, "node_ids": nodes}
    assert "Escriba" in web.post("/inventory/nodes/delete/preview", data=data).text
    assert web.post("/inventory/nodes/delete", data=data).status_code == 422
    assert web.post("/inventory/nodes/delete", data={**data, "confirm": "3"}).status_code == 422
    assert run(_left(settings, nodes[0]))["nodes"] == 1
    ok = web.post("/inventory/nodes/delete", data={**data, "confirm": str(len(nodes))})
    assert ok.status_code == 303
    assert run(_left(settings, nodes[0]))["nodes"] == 0


def test_pop_with_nodes_moves_them_by_default_or_deletes_them(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    a, b, nodes = run(_seed(settings))
    assert "Moverlos a otro POP" in web.get(f"/inventory/pops/{a}/delete").text
    refused = web.post(f"/inventory/pops/{a}/delete", data={"csrf_token": token, "mode": "move"})
    assert refused.status_code == 409  # no destination
    moved = web.post(
        f"/inventory/pops/{a}/delete", data={"csrf_token": token, "mode": "move", "move_to": str(b)}
    )
    assert moved.status_code == 303
    assert run(_left(settings, nodes[0]))["nodes"] == 1  # kept, now in the other POP
    shown = re.findall(
        r'name="node_ids" value="(\d+)"', web.get(f"/inventory/pops/{b}/delete").text
    )
    gone = web.post(
        f"/inventory/pops/{b}/delete",
        data={"csrf_token": token, "mode": "delete", "node_ids": shown},
    )
    assert gone.status_code == 303
    assert set(run(_left(settings, nodes[0])).values()) == {0}


def test_the_internal_node_cannot_be_deleted(settings: Settings) -> None:
    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                ids = list(
                    (await db.execute(select(Node.id).where(Node.origin == "internal"))).scalars()
                )
                if not ids:
                    pytest.skip("no internal node in this database")
                with pytest.raises(deletion.DeletionError):
                    await deletion.delete_nodes(db, ids)
        finally:
            await engine.dispose()

    run(go())
