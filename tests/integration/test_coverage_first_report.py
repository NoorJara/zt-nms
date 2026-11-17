# ruff: noqa: F811
"""Audit #5, cold start: two shards are configured, only ``0/2`` is started. ``1/2`` never reported,
and it must not be invisible: it is expected from the deployment's configuration, shown as «sin
primer reporte» (degraded coverage, not a node failure) and recovers with its first cycle."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.test_coverage import MODULES, SHARDS, _seed, _site_id, _states, _wipe, web  # noqa: F401
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import coverage
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, PollerCycle
from ztnms.core.roles import UserRole


async def _cycles(settings: Settings, *shards: str) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(PollerCycle).where(PollerCycle.shard.in_(SHARDS)))
            for shard in shards:
                db.add(PollerCycle(shard=shard, nodes=1, items=1, samples=1, errors=0,
                                   duration_ms=1, lag_s=0))  # fmt: skip
            await db.commit()
    finally:
        await engine.dispose()


async def _mon_status(settings: Settings, node_id: int) -> str:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return str(
                (await db.execute(select(Node.mon_status).where(Node.id == node_id))).scalar_one()
            )
    finally:
        await engine.dispose()


async def _layout(settings: Settings, expected: int) -> coverage.Shards | None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await coverage.shards(db, expected)
    finally:
        await engine.dispose()


def test_a_configured_shard_that_never_reported_is_visible_and_recovers(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    two = settings.model_copy(update={"poller_shards_total": 2})
    # nothing has reported at all (a fresh deployment): the layout still exists from the config
    run(_cycles(settings))
    lay = run(_layout(settings, 2))
    assert lay is not None
    assert (lay.total, lay.never) == (2, {0, 1})
    assert run(_layout(settings, 0)) is None  # without the setting nothing is known (the old gap)

    # stage 1: only 0/2 started
    run(_cycles(settings, "0/2"))
    states, covered = run(_states(two, ids))
    assert states["s0"] == "ok"
    assert states["s1"] == "no_first_report"
    assert ids["s0"] in covered
    assert ids["s1"] not in covered  # the fallback check keeps covering it
    assert run(_mon_status(settings, ids["s1"])) == "up"  # not shown as down because of this
    with client_for(two, MODULES) as c:
        login(c, make_user(two, UserRole.VIEWER))
        page = c.get(f"/inventory/nodes?site={run(_site_id(two))}").text
        assert "sin primer reporte" in page
        assert "recolector caído" not in page
        frag = c.get(f"/inventory/nodes/{ids['s1']}/status").text
        assert "sin primer reporte" in frag
        assert "cobertura degradada" in frag
        assert "al día" in c.get(f"/inventory/nodes/{ids['s0']}/status").text
        api = c.get("/api/v1/system/health")
        assert api.status_code == 503
        body = api.json()
        assert body["coverage"]["shards"] == {
            "expected": 2, "alive": [0], "dead": [1], "never_reported": [1]
        }  # fmt: skip
        assert body["coverage"]["nodes"]["no_first_report"] >= 1
        assert body["coverage"]["nodes"]["collector_down"] == 0
        print("\nstage 1 health:", body["status"], body["coverage"]["shards"],
              body["subsystems"]["coverage"]["reasons"])  # fmt: skip

        # stage 2: 1/2 starts and sends its first cycle
        run(_cycles(settings, "0/2", "1/2"))
        states, covered = run(_states(two, ids))
        assert (states["s1"], states["s0"]) == ("ok", "ok")
        assert ids["s1"] in covered
        api = c.get("/api/v1/system/health")
        body = api.json()
        assert body["coverage"]["shards"] == {
            "expected": 2, "alive": [0, 1], "dead": [], "never_reported": []
        }  # fmt: skip
        assert "coverage" not in body["subsystems"]
        print("stage 2 health:", api.status_code, body["status"], body["coverage"]["shards"])
    cleanup(settings)


@pytest.mark.xfail(
    strict=True,
    reason="#5 pending, scale-down 2 -> 1: the layout is max(configured, total seen in the "
    "last day), "
    "so the cycles of the old 2-shard layout keep expecting shard 1 for a day after the "
    "operator "
    "set ZTNMS_POLLER_SHARDS_TOTAL=1. When the setting is non-zero it should win over the "
    "history.",
)
def test_scaling_down_from_two_shards_to_one_does_not_leave_a_phantom_shard(
    web: TestClient, settings: Settings
) -> None:
    run(_seed(settings))
    one = settings.model_copy(update={"poller_shards_total": 1})
    run(_cycles(settings, "0/2", "1/2"))  # the old layout reported a moment ago
    run(_cycles(settings, "0/2", "1/2", "0/1"))  # ...and the single shard now reports as 0/1
    lay = run(_layout(settings, one.poller_shards_total))
    assert lay is not None
    assert (lay.total, lay.dead) == (1, [])
