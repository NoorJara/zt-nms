# ruff: noqa: F811
"""Audit #8: the alert thresholds of an import batch are drafts until the import is confirmed, one
per batch/metric/severity/operator, and they reach only their batch (below the node, above the
global one). Synthetic data (198.18.241.0/24)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from tests.integration.test_custom_items_web import _preview, _wipe, web  # noqa: F401
from tests.integration.webtools import csrf_from, login, make_user, run
from ztnms.core.alert_rules import RuleSpec
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AlertRule, ImportJob
from ztnms.core.roles import UserRole
from ztnms.modules.alerting.evaluator import Evaluator, operator_rules

DEFAULT = RuleSpec(
    id="cpu-w", metric="cpu.usage", op="gt", trigger=80, recover=70, severity="warning"
)
FORM = {
    "metric": "cpu.usage",
    "op": "gt",
    "trigger": "70",
    "for_s": "60",
    "severity": "warning",
    "enabled": "1",
}


@pytest.fixture(autouse=True)
def _no_import_jobs_left(settings: Settings) -> Iterator[None]:
    """Confirming an import queues a job nobody runs here: remove the ones these tests created, or a
    later test that drains the queue (the Excel import flow) would run them too."""
    from sqlalchemy import func

    async def top() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return int(
                    (
                        await db.execute(select(func.coalesce(func.max(ImportJob.id), 0)))
                    ).scalar_one()
                )
        finally:
            await engine.dispose()

    async def drop(above: int) -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(delete(ImportJob).where(ImportJob.id > above))
                await db.commit()
        finally:
            await engine.dispose()

    before = run(top())
    yield
    run(drop(before))


async def _rules(settings: Settings, batch: str | None = None) -> list[AlertRule]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            q = select(AlertRule).where(AlertRule.scope_kind == "lote")
            if batch:
                q = q.where(AlertRule.scope_value == batch)
            return list((await db.execute(q.order_by(AlertRule.id))).scalars())
    finally:
        await engine.dispose()


async def _in_force(settings: Settings) -> list[AlertRule]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return [r for r in await operator_rules(db) if r.scope_kind == "lote"]
    finally:
        await engine.dispose()


def test_discarding_the_import_means_the_threshold_never_took_effect(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    base, page = _preview(web, token)
    batch = base.rsplit("/", 1)[1]
    ok = web.post(f"/m/alerting/batch/{batch}/rules", data={**FORM, "csrf_token": csrf_from(page)})
    assert ok.status_code == 303
    (rule,) = run(_rules(settings, batch))
    assert rule.draft is True  # written on the preview: a draft
    assert run(_in_force(settings)) == []  # the evaluator does not see it
    assert "borrador" in web.get(base).text  # and the page says so
    assert (
        "entra en vigor al confirmar" in web.get(base).text.lower()
        or "Entran en vigor al confirmar" in web.get(base).text
    )
    # the global list of rules does not show a draft as a rule in force
    assert "cpu.usage (lote)" not in web.get("/m/alerting/rules").text
    web.post(f"{base}/discard", data={"csrf_token": csrf_from(page)})
    assert run(_rules(settings, batch)) == []  # discarded with the import
    assert run(_in_force(settings)) == []


def test_confirming_twice_leaves_one_rule_per_batch_metric_severity_and_operator(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    base, page = _preview(web, token)
    batch = base.rsplit("/", 1)[1]
    csrf = csrf_from(page)
    web.post(f"/m/alerting/batch/{batch}/rules", data={**FORM, "csrf_token": csrf})
    web.post(
        f"/m/alerting/batch/{batch}/rules", data={**FORM, "trigger": "75", "csrf_token": csrf}
    )  # sent again: updated, not duplicated
    (rule,) = run(_rules(settings, batch))
    assert rule.trigger == 75.0
    # a different severity or operator is another rule
    web.post(
        f"/m/alerting/batch/{batch}/rules",
        data={**FORM, "severity": "critical", "trigger": "95", "csrf_token": csrf},
    )
    assert len(run(_rules(settings, batch))) == 2

    # the database itself refuses a duplicate
    async def duplicate() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                db.add(
                    AlertRule(
                        name="dup",
                        metric_key="cpu.usage",
                        scope_kind="lote",
                        scope_value=batch,
                        op="gt",
                        trigger=1.0,
                        severity="warning",
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    with pytest.raises(IntegrityError):
        run(duplicate())
    # confirm: the drafts take effect; confirming again changes nothing
    first = web.post(f"{base}/confirm", data={"csrf_token": csrf})
    assert first.status_code == 303
    assert all(not r.draft for r in run(_rules(settings, batch)))
    assert len(run(_in_force(settings))) == 2
    web.post(f"{base}/confirm", data={"csrf_token": csrf})  # twice
    assert len(run(_rules(settings, batch))) == 2
    # after the import was confirmed a threshold takes effect at once, and still one per slot
    web.post(f"/m/alerting/batch/{batch}/rules", data={**FORM, "trigger": "65", "csrf_token": csrf})
    rules = run(_rules(settings, batch))
    assert len(rules) == 2
    assert all(not r.draft for r in rules)
    assert sorted(r.trigger for r in rules if r.severity == "warning") == [65.0]


def _trigger(
    ev: Evaluator, operator: list[AlertRule], node_id: int, batch: str | None
) -> float | None:
    rules = ev.rules_for("cpu.usage", {}, [], operator, node_id, 0, batch)
    return rules[0].trigger if rules else None


def test_the_rule_reaches_the_right_batch_respects_node_exceptions_and_removal_restores_the_global(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    base, page = _preview(web, token)
    batch = base.rsplit("/", 1)[1]
    csrf = csrf_from(page)
    web.post(f"/m/alerting/batch/{batch}/rules", data={**FORM, "csrf_token": csrf})
    web.post(f"{base}/confirm", data={"csrf_token": csrf})  # now in force
    web.post(
        "/m/alerting/rules",
        data={
            "csrf_token": csrf,
            "name": "global cpu",
            "metric": "cpu.usage",
            "op": "gt",
            "trigger": "90",
            "severity": "warning",
            "scope": "global",
        },
    )

    async def add_rules() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                if not (
                    await db.execute(
                        select(AlertRule).where(
                            AlertRule.scope_kind == "global", AlertRule.metric_key == "cpu.usage"
                        )
                    )
                ).first():
                    db.add(
                        AlertRule(
                            name="global cpu",
                            metric_key="cpu.usage",
                            scope_kind="global",
                            op="gt",
                            trigger=90.0,
                            recover=85.0,
                            severity="warning",
                        )
                    )
                db.add(
                    AlertRule(
                        name="node 8 exception",
                        metric_key="cpu.usage",
                        scope_kind="node",
                        scope_id=8,
                        op="gt",
                        trigger=50.0,
                        recover=45.0,
                        severity="warning",
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(add_rules())
    try:
        _check_reach(web, settings, csrf, batch)
    finally:
        run(_drop_test_rules(settings))


def _check_reach(web: TestClient, settings: Settings, csrf: str, batch: str) -> None:
    ev = Evaluator(None, defaults=[DEFAULT])  # type: ignore[arg-type]
    operator = run(_in_force_all(settings))
    assert _trigger(ev, operator, 7, batch) == 70.0  # a node of the batch: the batch threshold
    assert _trigger(ev, operator, 7, "otro-lote") == 90.0  # another batch: the global one
    assert _trigger(ev, operator, 7, None) == 90.0  # a node with no batch: the global one
    assert _trigger(ev, operator, 8, batch) == 50.0  # the node's own exception beats the batch
    # removing the batch rule: the global one applies again where it belongs
    (rule,) = [r for r in run(_rules(settings, batch)) if r.severity == "warning"]
    web.post(f"/m/alerting/batch/{batch}/rules/{rule.id}/delete", data={"csrf_token": csrf})
    operator = run(_in_force_all(settings))
    assert _trigger(ev, operator, 7, batch) == 90.0
    assert _trigger(ev, operator, 8, batch) == 50.0  # the exception stays


async def _drop_test_rules(settings: Settings) -> None:
    from sqlalchemy import delete

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(
                delete(AlertRule).where(AlertRule.name.in_(("global cpu", "node 8 exception")))
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _in_force_all(settings: Settings) -> list[AlertRule]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await operator_rules(db)
    finally:
        await engine.dispose()
