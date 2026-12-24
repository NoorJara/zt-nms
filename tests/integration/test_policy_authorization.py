"""Who authorized a monitoring policy (ADR-107): recorded when a person decides, carried by the
binding, and named again when the system activates items later."""

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.test_choice_blockers import _policy, _with_db
from tests.integration.test_choice_blockers import policies as policies
from tests.integration.test_choose_monitoring import _add
from tests.integration.test_choose_monitoring import web as web
from tests.integration.webtools import login, make_user
from ztnms.core import monpolicy
from ztnms.core.config import Settings
from ztnms.core.models import (
    AppUser,
    AuditLog,
    CatalogItem,
    MonitoredItem,
    MonitoringPolicyBinding,
    Node,
)
from ztnms.core.roles import UserRole


async def _events(db, action: str, since: int) -> list[AuditLog]:  # type: ignore[no-untyped-def]
    stmt = select(AuditLog).where(AuditLog.action == action, AuditLog.id > since)
    return list(await db.scalars(stmt.order_by(AuditLog.id)))


async def _last_id(db) -> int:  # type: ignore[no-untyped-def]
    row = await db.scalar(select(AuditLog.id).order_by(AuditLog.id.desc()).limit(1))
    return int(row or 0)


def test_add_with_policy_names_the_person_then_and_later(
    web: TestClient, settings: Settings, policies: None
) -> None:
    pid = _policy(settings, "autorizada", "protocols", None)
    since = _with_db(settings, _last_id)
    node_id, _w, _t = _add(web, settings, monitoring="policy", policy_id=str(pid))

    async def check(db):  # type: ignore[no-untyped-def]
        binding = await db.scalar(
            select(MonitoringPolicyBinding).where(MonitoringPolicyBinding.policy_id == pid)
        )
        who = await db.get(AppUser, binding.authorized_by)
        assert binding.authorized_name == who.username
        assert who.role == UserRole.OPERATOR.value
        assert binding.authorized_at is not None
        (decided,) = await _events(db, "monpolicy.authorize", since)
        assert decided.username == who.username
        assert decided.after["via"] == "alta de nodo"
        assert decided.after["node_ids"] == [node_id]
        # what the system did afterwards, on that decision
        later = await _events(db, "monpolicy.activated", since)
        assert [e.object_id for e in later] == [str(node_id)]
        assert later[0].username == "sistema"
        assert later[0].after["authorized_name"] == who.username
        assert later[0].after["policy_id"] == pid
        assert later[0].after["items"] > 0
        authors = set(
            await db.scalars(
                select(MonitoredItem.created_by)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .where(CatalogItem.node_id == node_id)
            )
        )
        assert authors == {who.id}

    _with_db(settings, check)


def test_apply_to_a_selection_keeps_every_node_and_unknown_stays_unknown(
    web: TestClient, settings: Settings, policies: None
) -> None:
    node_id, _w, _t = _add(web, settings)
    pid = _policy(settings, "seleccion", "protocols", None)
    since = _with_db(settings, _last_id)
    web.cookies.clear()
    operator = make_user(settings, UserRole.OPERATOR, tag="aplica")
    token = login(web, operator)
    res = web.post(
        "/policies/apply",
        data={"csrf_token": token, "policy_id": str(pid), "scope_type": "nodes",
              "node_ids": [str(node_id)]},
    )  # fmt: skip
    assert res.status_code == 303

    async def check(db):  # type: ignore[no-untyped-def]
        (decided,) = await _events(db, "monpolicy.authorize", since)
        assert decided.username == operator
        assert decided.after["via"] == "aplicar política"
        assert decided.after["node_ids"] == [node_id]
        assert decided.after["binding_saved"] is False
        # a long selection keeps every id, over several rows
        policy = await db.get(monpolicy.MonitoringPolicy, pid)
        mark = await _last_id(db)
        await monpolicy.record_authorization(
            db, monpolicy.audit.SYSTEM, via="prueba", policy=policy, scope_type="nodes",
            scope_value="", node_ids=list(range(1, 251)),
        )  # fmt: skip
        await db.flush()
        rows = await _events(db, "monpolicy.authorize", mark)
        assert [len(r.after["node_ids"]) for r in rows] == [100, 100, 50]
        # a binding saved without a person (older data) is reported as unknown, not guessed
        await db.execute(delete(MonitoringPolicyBinding).where(
            MonitoringPolicyBinding.policy_id == pid))  # fmt: skip
        await monpolicy.add_binding(db, pid, "node", str(node_id))
        await db.execute(delete(MonitoredItem))
        mark = await _last_id(db)
        node = await db.get(Node, node_id)
        assert await monpolicy.apply_bindings(db, node, chosen_only=True) > 0
        await db.flush()
        (activated,) = await _events(db, "monpolicy.activated", mark)
        assert activated.after["authorized_name"] is None
        assert "desconocido" in activated.summary
        await db.rollback()

    _with_db(settings, check)


def test_load_confirmation_and_its_nodes_name_who_confirmed(
    web: TestClient, settings: Settings, policies: None
) -> None:
    from ztnms.core import candidates
    from ztnms.core.models import ImportJob, NodeCandidate

    node_id, _w, _t = _add(web, settings)
    pid = _policy(settings, "de-la-carga", "protocols", None)
    web.cookies.clear()
    operator = make_user(settings, UserRole.OPERATOR, tag="carga")
    token = login(web, operator)
    batch = "batch-authorize-1"
    data = {"kind": "node", "policy_id": pid, "rules": [{"category": "base"}]}

    async def seed(db):  # type: ignore[no-untyped-def]
        uid = await db.scalar(select(AppUser.id).where(AppUser.username == operator))
        db.add(NodeCandidate(batch=batch, source="bulk", line_no=1, mgmt_ip="198.18.91.1",
                             data=data, status="pending", created_by=uid))  # fmt: skip
        return await _last_id(db)

    since = _with_db(settings, seed)
    try:
        res = web.post(
            f"/m/discovery/bulk/{batch}/confirm", data={"csrf_token": token, "action": "policy"}
        )
        assert res.status_code == 303, res.text

        async def check(db):  # type: ignore[no-untyped-def]
            rows = await _events(db, "monpolicy.authorize", since)
            assert [(r.username, r.after["policy_id"], r.after["scope_value"]) for r in rows] == [
                (operator, pid, batch),
                (operator, None, batch),
            ]
            user = await db.scalar(select(AppUser).where(AppUser.username == operator))
            node = await db.get(Node, node_id)
            node.attrs = {}
            await candidates._after_create(db, node, data, batch, user)
            assert node.attrs["monitor_authorized"]["name"] == operator
            binding = await db.scalar(
                select(MonitoringPolicyBinding).where(MonitoringPolicyBinding.policy_id == pid)
            )
            assert binding.authorized_name == operator
            # «elegir después» decides nothing: no authorizer is written for it
            node.attrs = {}
            await candidates._after_create(db, node, {**data, "manual": True}, batch, user)
            assert "monitor_authorized" not in node.attrs
            await db.rollback()

        _with_db(settings, check)
    finally:

        async def wipe(db):  # type: ignore[no-untyped-def]
            await db.execute(delete(ImportJob).where(ImportJob.batch == batch))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.batch == batch))

        _with_db(settings, wipe)


def test_choose_later_applies_nothing_that_was_not_chosen(
    web: TestClient, settings: Settings, policies: None
) -> None:
    """Review A1/A2: the load's rules and preselected policy never come back on their own."""
    from ztnms.core import candidates

    node_id, _w, _t = _add(web, settings)
    preselected = _policy(settings, "preseleccionada", "protocols", None)
    chosen = _policy(settings, "elegida", "environment", None)
    batch = "batch-later-1"
    data = {
        "policy_id": preselected,
        "rules": [{"category": "protocols"}],
        "manual": True,
        "review": True,
    }

    async def check(db):  # type: ignore[no-untyped-def]
        async def active() -> int:
            stmt = (
                select(func.count())
                .select_from(MonitoredItem)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .where(CatalogItem.node_id == node_id)
            )
            return int(await db.scalar(stmt) or 0)

        user = await db.scalar(select(AppUser).limit(1))
        node = await db.get(Node, node_id)
        node.attrs = {}
        await candidates._after_create(db, node, data, batch, user)
        assert "monitor_rules" not in node.attrs
        assert not await db.scalar(
            select(MonitoringPolicyBinding).where(MonitoringPolicyBinding.scope_value == batch)
        )
        # review closed, then a rediscovery
        node.attrs = {k: v for k, v in node.attrs.items() if k != "import_review"}
        assert await monpolicy.apply_node_categories(db, node) == 0
        assert await monpolicy.apply_bindings(db, node, chosen_only=True) == 0
        assert await active() == 0

        # a node stored by the previous version: rules on it and the unchosen batch binding
        node.attrs = {**node.attrs, "monitor_rules": [{"category": "protocols"}]}
        await monpolicy.add_binding(db, preselected, "lote", batch)
        await db.flush()
        assert await monpolicy.apply_node_categories(db, node) == 0
        by = monpolicy.audit.Actor(user.id, user.username)
        await monpolicy.add_binding(db, chosen, "lote", batch, by=by)
        await candidates.mark_named(db, batch)
        await db.flush()
        await db.refresh(node)
        assert "monitor_rules" not in node.attrs
        bound = await db.scalars(
            select(MonitoringPolicyBinding.policy_id).where(
                MonitoringPolicyBinding.scope_value == batch
            )
        )
        assert list(bound) == [chosen]
        await db.rollback()

    _with_db(settings, check)
