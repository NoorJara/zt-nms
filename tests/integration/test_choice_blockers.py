"""Two blockers of the main flow: (1) a policy chosen on purpose applies alone, never together
with the ones inherited from the vendor/site/role; (2) the selection forms of a big catalog (more
than 1000 fields) are accepted."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text

from tests.integration.test_choose_monitoring import _add, _db
from tests.integration.test_choose_monitoring import web as web
from tests.integration.webtools import PREFIX, login, make_user, run
from ztnms.core import monitor_choice, monpolicy
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, MonitoringPolicy, Node
from ztnms.core.roles import UserRole


def _with_db(settings: Settings, fn):  # type: ignore[no-untyped-def]
    async def go():  # type: ignore[no-untyped-def]
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                out = await fn(db)
                await db.commit()
                return out
        finally:
            await engine.dispose()

    return run(go())


@pytest.fixture
def policies(settings: Settings) -> Iterator[None]:
    async def wipe(db):  # type: ignore[no-untyped-def]
        await db.execute(delete(MonitoringPolicy).where(MonitoringPolicy.name.like(f"{PREFIX}%")))

    _with_db(settings, wipe)
    yield
    _with_db(settings, wipe)


def _policy(settings: Settings, name: str, category: str, bind: tuple[str, str] | None) -> int:
    async def make(db):  # type: ignore[no-untyped-def]
        p = await monpolicy.create_policy(
            db, f"{PREFIX}{name}", "", [{"category": category, "match": {"select": "all"}}],
            user_id=None,
        )  # fmt: skip
        if bind:
            await monpolicy.add_binding(db, p.id, *bind)
        return int(p.id)

    return int(_with_db(settings, make))


def test_chosen_policy_applies_alone(web: TestClient, settings: Settings, policies: None) -> None:
    inherited = _policy(settings, "heredada", "protocols", ("vendor", "huawei"))
    chosen = _policy(settings, "elegida", "base", None)
    node_id, _w, _t = _add(web, settings, monitoring="policy", policy_id=str(chosen))
    _name, attrs, items = _db(settings, node_id)
    assert attrs[monitor_choice.KEY] == monitor_choice.NAMED
    # the vendor policy (BGP) did not decide for it; the chosen one has nothing to turn on here
    assert [on for _i, _n, on in items] == [None, None]
    assert inherited != chosen


def test_chosen_policy_still_turns_its_items_on(
    web: TestClient, settings: Settings, policies: None
) -> None:
    _policy(settings, "heredada-base", "base", ("vendor", "huawei"))
    chosen = _policy(settings, "elegida-bgp", "protocols", None)
    node_id, _w, _t = _add(web, settings, monitoring="policy", policy_id=str(chosen))
    _name, _attrs, items = _db(settings, node_id)
    assert [on for _i, _n, on in items] == [True, True]


def test_applying_a_policy_to_a_manual_node_does_not_bring_back_the_inherited(
    web: TestClient, settings: Settings, policies: None
) -> None:
    _policy(settings, "heredada-hw", "protocols", ("vendor", "huawei"))
    chosen = _policy(settings, "elegida-base", "base", None)
    node_id, _w, token = _add(web, settings)
    assert _db(settings, node_id)[1][monitor_choice.KEY] == monitor_choice.MANUAL
    r = web.post(
        "/policies/apply",
        data={"csrf_token": token, "policy_id": str(chosen), "scope_type": "nodes",
              "node_ids": [str(node_id)], "save_binding": "1"},
    )  # fmt: skip
    assert r.status_code < 400, r.text[:200]
    attrs = _db(settings, node_id)[1]
    assert attrs[monitor_choice.KEY] == monitor_choice.NAMED  # not back to «inherited applies»
    assert [on for _i, _n, on in _db(settings, node_id)[2]] == [None, None]


def test_a_policy_bound_to_the_batch_makes_its_manual_nodes_follow_it(
    web: TestClient, settings: Settings, policies: None
) -> None:
    node_id, _w, _t = _add(web, settings)

    async def put_batch(db):  # type: ignore[no-untyped-def]
        node = await db.get(Node, node_id)
        node.attrs = {**node.attrs, "import_batch": "batch-blocker"}
        p = await monpolicy.create_policy(
            db, f"{PREFIX}lote", "", [{"category": "protocols", "match": {"select": "all"}}],
            user_id=None,
        )  # fmt: skip
        await monpolicy.add_binding(db, p.id, "lote", "batch-blocker")
        from ztnms.core import candidates

        return await candidates.mark_named(db, "batch-blocker")

    assert _with_db(settings, put_batch) == 1
    assert _db(settings, node_id)[1][monitor_choice.KEY] == monitor_choice.NAMED


def test_big_catalog_selection_is_accepted(web: TestClient, settings: Settings) -> None:
    node_id, _w, token = _add(web, settings)
    total = 700

    async def fill(db):  # type: ignore[no-untyped-def]
        for n in range(total):
            db.add(CatalogItem(
                node_id=node_id, category="interfaces", metric_key="if.oper_status",
                instance=f"Gi0/0/{n}", oid="1.3.6.1.2.1.2.2.1.8", value_type="enum",
                suggested_interval_s=300,
            ))  # fmt: skip
        await db.flush()
        return list(
            await db.scalars(
                select(CatalogItem.id).where(
                    CatalogItem.node_id == node_id, CatalogItem.category == "interfaces"
                )
            )
        )

    ids = _with_db(settings, fill)
    assert len(ids) == total
    form: dict[str, object] = {"csrf_token": token, "shown": [str(i) for i in ids]}
    form["item"] = [str(i) for i in ids]
    form.update({f"interval_{i}": "300" for i in ids})  # 3 fields per item: 2100 in all
    r = web.post(f"/inventory/nodes/{node_id}/selection/review", data=form)
    assert r.status_code == 200, r.text[:200]
    assert f"Activar monitoreo de {total} ítems" in r.text
    apply_form: dict[str, object] = {"csrf_token": token, "start": [str(i) for i in ids]}
    apply_form.update({f"interval_{i}": "300" for i in ids})
    r = web.post(f"/inventory/nodes/{node_id}/selection/apply", data=apply_form)
    assert r.status_code == 303, r.text[:200]
    assert f"applied={total}-0-0" in r.headers["location"]

    async def on(db):  # type: ignore[no-untyped-def]
        return len(
            list(
                await db.scalars(
                    select(MonitoredItem.id)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == node_id, MonitoredItem.enabled.is_(True))
                )
            )
        )

    assert _with_db(settings, on) == total
    web.cookies.clear()
    viewer = login(web, make_user(settings, UserRole.VIEWER))
    bad = web.post(
        f"/inventory/nodes/{node_id}/selection/review",
        data={**form, "csrf_token": "x" * 20 + viewer[20:]},
    )
    assert bad.status_code == 403  # the token is still checked on a big form


def test_a_batch_policy_does_not_override_the_choice_to_review_first(
    web: TestClient, settings: Settings, policies: None
) -> None:
    """«Importar y descubrir» with a policy preselected: the nodes wait for the operator; only
    «aplicar la política» (no manual mark) makes the policy decide on its own."""
    from ztnms.core import candidates

    node_id, _w, _t = _add(web, settings)  # starts manual

    async def run_cases(db):  # type: ignore[no-untyped-def]
        node = await db.get(Node, node_id)
        p = await monpolicy.create_policy(
            db, f"{PREFIX}lote-previo", "", [{"category": "protocols", "match": {"select": "all"}}],
            user_id=None,
        )  # fmt: skip
        out = {}
        for label, data in (
            ("review", {"policy_id": p.id, "manual": True, "review": True}),
            ("review_rules", {"rules": [{"category": "base"}], "manual": True}),
            ("policy", {"policy_id": p.id}),
            ("rules", {"rules": [{"category": "base"}]}),
        ):
            node.attrs = {}
            await candidates._after_create(db, node, data, "batch-x")
            out[label] = node.attrs.get(monitor_choice.KEY)
        return out

    got = _with_db(settings, run_cases)
    assert got == {
        "review": monitor_choice.MANUAL,
        "review_rules": monitor_choice.MANUAL,
        "policy": monitor_choice.NAMED,
        "rules": monitor_choice.NAMED,
    }


def test_pending_rows_follow_the_operators_later_decision(
    web: TestClient, settings: Settings, policies: None
) -> None:
    """A resumed import: «aplicar la política» clears the earlier «review first» marks, and a
    policy bound to the batch reaches the rows that are not nodes yet (the hold stays)."""
    from ztnms.core import candidates
    from ztnms.core.models import NodeCandidate

    node_id, _w, _t = _add(web, settings)
    batch = "batch-resumed-1"

    async def go(db):  # type: ignore[no-untyped-def]
        node = await db.get(Node, node_id)
        pol = await monpolicy.create_policy(
            db, f"{PREFIX}reanudado", "", [{"category": "base", "match": {"select": "all"}}],
            user_id=None,
        )  # fmt: skip
        marks = {"manual": True, "review": True, "policy_id": pol.id}
        for n in (1, 2):
            db.add(NodeCandidate(
                batch=batch, source="bulk", line_no=n, mgmt_ip=f"198.18.77.{n}",
                data=dict(marks), status="pending",
            ))  # fmt: skip
        db.add(NodeCandidate(
            batch=batch, source="bulk", line_no=3, mgmt_ip="198.18.77.3",
            data={"action": "update", "manual": True}, status="pending",
        ))  # fmt: skip
        await db.flush()

        async def rows():  # type: ignore[no-untyped-def]
            found = await db.scalars(
                select(NodeCandidate).where(NodeCandidate.batch == batch).order_by(NodeCandidate.id)
            )
            return [dict(r.data) for r in found]

        out = {}
        await db.execute(text("SELECT 1"))
        await candidates.mark_named(db, batch)
        await db.refresh(node)
        out["named"] = await rows()
        for r in await db.scalars(select(NodeCandidate).where(NodeCandidate.batch == batch)):
            if r.line_no != 3:
                r.data = dict(marks)
        await db.flush()
        await candidates.clear_review_choice(db, batch)
        out["cleared"] = await rows()
        await db.execute(delete(NodeCandidate).where(NodeCandidate.batch == batch))
        node.attrs = {}
        await candidates._after_create(db, node, out["named"][0], batch)
        out["attrs"] = dict(node.attrs)
        return out

    got = _with_db(settings, go)
    for row in got["named"][:2]:
        assert row.get("named") is True
        assert "manual" not in row
        assert row["review"] is True
    assert got["named"][2] == {"action": "update", "manual": True}  # existing nodes: untouched
    for row in got["cleared"][:2]:
        assert "manual" not in row
        assert "review" not in row
    assert got["cleared"][2] == {"action": "update", "manual": True}
    assert got["attrs"][monitor_choice.KEY] == monitor_choice.NAMED
    assert got["attrs"]["import_review"] is True


def test_batch_review_belongs_to_whoever_prepared_the_batch(
    settings: Settings, policies: None
) -> None:
    """Every review screen, the OID probe and the policy scope «lote» refuse another operator;
    the creator and an administrator are let in."""
    from tests.integration.webtools import cleanup, client_for
    from ztnms.core.models import AppUser, NodeCandidate
    from ztnms.core.modules import load_modules

    cleanup(settings)
    mods = load_modules(["about", "snmp", "discovery"])
    owner = make_user(settings, UserRole.OPERATOR, tag="dueno")
    other = make_user(settings, UserRole.OPERATOR, tag="otro")
    admin = make_user(settings, UserRole.ADMIN, tag="adm")
    batch = "batch-ownership-1"
    pid = str(_policy(settings, "propiedad", "base", None))

    async def seed(db):  # type: ignore[no-untyped-def]
        uid = await db.scalar(select(AppUser.id).where(AppUser.username == owner))
        db.add(NodeCandidate(batch=batch, source="bulk", line_no=1, mgmt_ip="198.18.88.1",
                             data={}, status="pending", created_by=uid))  # fmt: skip

    _with_db(settings, seed)
    base = f"/m/discovery/bulk/{batch}"
    reads = [f"{base}/review", f"{base}/gap", f"{base}/found", f"{base}/results"]
    posts = [f"{base}/review/apply", f"{base}/review/save-policy", f"{base}/review/close",
             f"{base}/review/retry", f"{base}/oid/probe"]  # fmt: skip
    scope = {"scope_type": "lote", "scope_value": batch}
    try:
        with client_for(settings, mods) as c:
            token = login(c, other)
            for url in reads:
                assert c.get(url).status_code == 403, url
            for url in posts:
                assert c.post(url, data={"csrf_token": token}).status_code == 403, url
            assert c.get("/policies/apply", params=scope).status_code == 403
            assert c.get("/policies/preview", params={**scope, "policy_id": pid}).status_code == 403
            res = c.post("/policies/apply", data={"csrf_token": token, "policy_id": pid, **scope})
            assert res.status_code == 403
        for who in (owner, admin):
            with client_for(settings, mods) as c:
                token = login(c, who)
                for url in reads:
                    assert c.get(url).status_code != 403, (who, url)
                for url in posts:
                    assert c.post(url, data={"csrf_token": token}).status_code != 403, (who, url)
    finally:
        _with_db(
            settings,
            lambda db: db.execute(delete(NodeCandidate).where(NodeCandidate.batch == batch)),
        )
        cleanup(settings)


def test_unknown_owner_empty_batch_and_foreign_probe_nodes_are_refused(
    web: TestClient, settings: Settings, policies: None
) -> None:
    """Not knowing who owns a batch grants nothing; an empty «lote» is not a scope; an OID probe of
    a batch only takes that batch's nodes."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from ztnms.core import custom_items
    from ztnms.core.models import NodeCandidate
    from ztnms.modules.discovery import oid_probe, ownership

    node_id, _w, _t = _add(web, settings)
    operator = SimpleNamespace(user=SimpleNamespace(id=-5, role=UserRole.OPERATOR.value))
    admin = SimpleNamespace(user=SimpleNamespace(id=-6, role=UserRole.ADMIN.value))
    pid = _policy(settings, "vacio", "base", None)

    async def go(db):  # type: ignore[no-untyped-def]
        db.add(NodeCandidate(batch="batch-orphan", source="bulk", line_no=1,
                             mgmt_ip="198.18.89.1", data={}, status="pending"))  # fmt: skip
        await db.flush()
        for batch in ("batch-orphan", "batch-purged"):  # no creator / no rows at all
            with pytest.raises(HTTPException):
                await ownership.own_batch(db, operator, batch)
            await ownership.own_batch(db, admin, batch)
        await db.execute(delete(NodeCandidate).where(NodeCandidate.batch == "batch-orphan"))
        with pytest.raises(monpolicy.MonPolicyError):
            await monpolicy.add_binding(db, pid, "lote", "")
        with pytest.raises(monpolicy.MonPolicyError):
            await monpolicy.nodes_for_scope(db, "lote", " ")
        assert monpolicy.linked_windows({("lote", ""): {"a": "b"}}, 1, 1, "pe", None, None) == {}
        spec = custom_items.validate("x", "1.3.6.1.2.1.1.3.0", "gauge", "", "300")
        with pytest.raises(oid_probe.ProbeError):
            await oid_probe.create(db, batch="batch-otro", user_id=None, spec=spec,
                                   name_oid="", node_ids=[node_id])  # fmt: skip

    _with_db(settings, go)


def test_mixed_author_load_and_stored_empty_lote_binding(
    settings: Settings, policies: None
) -> None:
    """A load with rows of two authors is refused to either operator even if the first row is
    theirs; a policy holding an old empty «lote» binding can still be opened and edited."""
    from tests.integration.webtools import cleanup, client_for
    from ztnms.core.models import AppUser, MonitoringPolicyBinding, NodeCandidate
    from ztnms.core.modules import load_modules

    cleanup(settings)
    mods = load_modules(["about", "snmp", "discovery"])
    first = make_user(settings, UserRole.OPERATOR, tag="uno")
    second = make_user(settings, UserRole.OPERATOR, tag="dos")
    admin = make_user(settings, UserRole.ADMIN, tag="adm")
    batch = "batch-mixed-1"
    pid = _policy(settings, "con-lote-vacio", "base", None)

    async def seed(db):  # type: ignore[no-untyped-def]
        for n, who in enumerate((first, second), start=1):
            uid = await db.scalar(select(AppUser.id).where(AppUser.username == who))
            db.add(NodeCandidate(batch=batch, source="bulk", line_no=n, mgmt_ip=f"198.18.90.{n}",
                                 data={}, status="pending", created_by=uid))  # fmt: skip
        # written directly: today's add_binding refuses it
        db.add(MonitoringPolicyBinding(policy_id=pid, scope_type="lote", scope_value=""))

    _with_db(settings, seed)
    base = f"/m/discovery/bulk/{batch}"
    try:
        for who in (first, second):
            with client_for(settings, mods) as c:
                token = login(c, who)
                assert c.get(base).status_code == 403
                for url in (f"{base}/confirm", f"{base}/update/regenerate",
                            f"{base}/update/confirm", f"{base}/update/discard"):  # fmt: skip
                    res = c.post(url, data={"csrf_token": token})
                    assert res.status_code in (403, 404), (who, url, res.status_code)
        with client_for(settings, mods) as c:
            login(c, admin)
            assert c.get(base).status_code == 200
            assert c.get(f"/policies/{pid}/edit").status_code == 200
        assert _with_db(settings, lambda db: monpolicy.bound_nodes(db, pid)) == []
    finally:
        _with_db(
            settings,
            lambda db: db.execute(delete(NodeCandidate).where(NodeCandidate.batch == batch)),
        )
        cleanup(settings)
