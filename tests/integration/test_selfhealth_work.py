"""The collection decision over the database (ADR-093). Everything happens inside one transaction
that is rolled back: the running poller never sees these items."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import selfnode
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert, AppSetting, CatalogItem, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.selfhealth import work


def isolated(settings: Settings, body: Callable[[AsyncSession, Settings], Awaitable[None]]) -> None:
    own = settings.model_copy(
        update={"modules": "about,snmp,discovery,cli,selfhealth,poller,alerting",
                "poller_shards_total": 1, "poller_spread_starts": False}
    )  # fmt: skip

    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                for statement in (
                    "DELETE FROM monitored_item WHERE origin <> 'internal'",
                    "DELETE FROM poller_cycle",
                    "DELETE FROM app_setting WHERE key LIKE 'poller.%' OR key LIKE 'selfhealth.%'",
                    "UPDATE alert SET state = 'resolved' WHERE dedup_key = 'system:poller'",
                ):
                    await db.execute(text(statement))
                await body(db, own)
                await db.rollback()
        finally:
            await engine.dispose()

    run(go())


async def heartbeat(db: AsyncSession, age_s: int = 0) -> None:
    at = datetime.now(UTC) - timedelta(seconds=age_s)
    row = await db.get(AppSetting, "poller.load.0/1")
    if row is None:
        db.add(AppSetting(key="poller.load.0/1", value={}, updated_at=at))
    else:
        row.updated_at = at
    await db.flush()


async def item(db: AsyncSession, last_s: int, *, source: str = "snmp") -> MonitoredItem:
    site = Site(name=f"tw-work-{last_s}-{source}")
    db.add(site)
    await db.flush()
    node = Node(mgmt_ip=f"198.18.248.{last_s % 250 + 1}", role="otro", site_id=site.id,
                display_name="tw-work", mon_status="up")  # fmt: skip
    db.add(node)
    await db.flush()
    cat = CatalogItem(node_id=node.id, category="base", metric_key="sys.uptime", instance="",
                      oid="1.3.6.1.2.1.1.3.0", value_type="gauge", suggested_interval_s=300,
                      attrs={"source": source})  # fmt: skip
    db.add(cat)
    await db.flush()
    read = datetime.now(UTC) - timedelta(seconds=last_s)
    mon = MonitoredItem(catalog_item_id=cat.id, interval_s=300, enabled=True, origin="auto",
                        last_polled_at=read, poll_slot_at=read, last_at=read,
                        last_value=1.0)  # fmt: skip
    db.add(mon)
    await db.flush()
    return mon


async def open_alerts(db: AsyncSession) -> int:
    stmt = select(func.count()).select_from(Alert).where(
        Alert.dedup_key == work.DEDUP, Alert.state != "resolved"
    )  # fmt: skip
    return int(await db.scalar(stmt) or 0)


def test_an_idle_poller_between_two_reads_is_not_degraded(settings: Settings) -> None:
    async def body(db: AsyncSession, own: Settings) -> None:
        await heartbeat(db)  # no cycle at all: nothing had to be read
        await item(db, 250)
        now = await work.current(db, own)
        assert not now.degraded
        lanes = {x.lane: x for x in now.assessment.lanes}
        assert (lanes["snmp"].state, lanes["cli"].state) == (work.WAITING, work.IDLE)
        assert lanes["snmp"].next_due is not None
        assert lanes["snmp"].next_due > now.assessment.at

    isolated(settings, body)


def test_a_failed_query_is_not_overdue_work(settings: Settings) -> None:
    async def body(db: AsyncSession, own: Settings) -> None:
        await heartbeat(db)
        mon = await item(db, 20)
        mon.last_error = "tiempo de espera agotado"
        await db.flush()
        now = await work.current(db, own)
        assert not now.degraded
        assert [x.state for x in now.assessment.lanes] == [work.FAILED, work.IDLE]

    isolated(settings, body)


def test_overdue_work_raises_one_alert_and_a_sample_confirms_the_recovery(
    settings: Settings,
) -> None:
    async def body(db: AsyncSession, own: Settings) -> None:
        node = await selfnode.ensure_self_node(db)
        await heartbeat(db)
        mon = await item(db, 300 + work.GRACE_S["snmp"] - 20)
        assert await work.publish(db, own, node.id) == ""  # late, but inside the margin
        assert await open_alerts(db) == 0
        mon.poll_slot_at -= timedelta(seconds=60)  # type: ignore[operator]
        await db.flush()
        assert await work.publish(db, own, node.id) == "opened"
        assert await work.publish(db, own, node.id) == ""
        assert await open_alerts(db) == 1
        seen = await work.current(db, own)
        assert seen.degraded
        assert "carril SNMP" in seen.reasons[0]
        assert "El recolector da señal" in seen.check
        assert seen.incident is not None
        expected = datetime.fromisoformat(seen.incident["expected_read_at"])
        assert datetime.fromisoformat(seen.incident["degraded_since"]) == expected + timedelta(
            seconds=work.GRACE_S["snmp"]
        )
        assert seen.incident["signals"][0]["last_signal_at"]
        alert_id = seen.incident["alert_id"]
        # the poller reads it again
        read = datetime.now(UTC)
        mon.poll_slot_at = mon.last_polled_at = mon.last_at = read
        await db.flush()
        assert await work.publish(db, own, node.id) == "recovered"
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        assert alert.state == "resolved"
        assert "muestra válida de sys.uptime" in alert.detail["work_recovery"]
        history = await db.execute(
            text("SELECT kind, message FROM alert_event WHERE alert_id = :a"), {"a": alert_id}
        )
        said = {row.kind: row.message for row in history}
        assert "muestra válida" in said["evidence"]
        assert "recuperación confirmada por sondeo" in said["resolved"]
        assert not (await work.current(db, own)).degraded

    isolated(settings, body)


def test_a_silent_collector_is_said_even_with_nothing_overdue(settings: Settings) -> None:
    async def body(db: AsyncSession, own: Settings) -> None:
        await heartbeat(db, 400)
        await item(db, 60)
        now = await work.current(db, own)
        assert now.degraded
        assert "no da señal" in now.reasons[0]
        assert now.assessment.lanes[0].state == work.WAITING

    isolated(settings, body)


def test_an_item_activated_later_is_not_overdue_for_its_old_slot(settings: Settings) -> None:
    async def body(db: AsyncSession, own: Settings) -> None:
        node = await selfnode.ensure_self_node(db)
        await heartbeat(db)
        await work.publish(db, own, node.id)  # the collector starts watching
        await item(db, 5000)  # enabled again with a reading of long ago
        spread = own.model_copy(update={"poller_spread_starts": True})
        assert not (await work.current(db, spread)).degraded

    isolated(settings, body)


class _Cells(HTMLParser):
    """lane key -> the text of its «Ítems» cell, as the browser shows it."""

    def __init__(self) -> None:
        super().__init__()
        self.found: dict[str, str] = {}
        self.lane = ""
        self.inside = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        if tag == "tr":
            self.lane = given.get("data-lane") or ""
        self.inside = tag == "td" and given.get("class") == "lane-items" and bool(self.lane)
        if self.inside:
            self.found[self.lane] = ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "td":
            self.inside = False

    def handle_data(self, data: str) -> None:
        if self.inside:
            self.found[self.lane] += data.strip()


def test_each_lane_shows_how_many_items_it_has(settings: Settings) -> None:
    async def per_lane() -> dict[str, int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    text(
                        "SELECT CASE WHEN c.attrs->>'source' = 'cli' THEN 'cli' ELSE 'snmp' END, "
                        "count(*) FROM monitored_item m JOIN catalog_item c "
                        "ON c.id = m.catalog_item_id WHERE m.enabled AND c.gone_at IS NULL "
                        "AND m.origin <> 'internal' GROUP BY 1"
                    )
                )
                return {"snmp": 0, "cli": 0} | {row[0]: row[1] for row in rows}
        finally:
            await engine.dispose()

    async def change(add: bool) -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                if add:
                    for seconds, source in ((11, "snmp"), (12, "snmp"), (13, "snmp"), (14, "cli")):
                        await item(db, seconds, source=source)
                else:
                    await db.execute(text("DELETE FROM node WHERE display_name = 'tw-work'"))
                    await db.execute(text("DELETE FROM site WHERE name LIKE 'tw-work-%'"))
                await db.commit()
        finally:
            await engine.dispose()

    own = settings.model_copy(update={"poller_shards_total": 1})
    run(change(False))
    try:
        before = run(per_lane())
        run(change(True))
        with client_for(
            own, load_modules(["about", "snmp", "discovery", "selfhealth", "poller"])
        ) as client:
            login(client, make_user(own, UserRole.VIEWER, tag="lanes"))
            page = _Cells()
            page.feed(client.get("/m/selfhealth/panels").text)
            api = client.get("/api/v1/system/health").json()["collection"]["lanes"]
        expected = {"snmp": before["snmp"] + 3, "cli": before["cli"] + 1}
        assert run(per_lane()) == expected
        assert page.found == {f"0/1:{lane}": str(n) for lane, n in expected.items()}
        assert {x["lane"]: x["items"] for x in api} == expected
    finally:
        run(change(False))
        cleanup(settings)


async def _one_item(settings: Settings, add: bool) -> None:
    """An item never read: nothing can confirm the recovery of its lane yet."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            if add:
                mon = await item(db, 15)
                mon.last_at = mon.last_value = None
            else:
                await db.execute(text("DELETE FROM node WHERE display_name = 'tw-work'"))
                await db.execute(text("DELETE FROM site WHERE name LIKE 'tw-work-%'"))
            await db.commit()
    finally:
        await engine.dispose()


def test_the_page_and_the_api_give_the_incident_the_same_times(settings: Settings) -> None:
    kept = {
        "status": "open", "degraded_since": "2099-06-01T05:32:05+00:00",
        "since_basis": "se cumplieron 5 min sin señal del recolector 0/1",
        "signals": [{"shard": "0/1", "last_signal_at": "2099-06-01T05:27:05+00:00"}],
        "expected_read_at": "2099-06-01T05:31:30+00:00",
        "detected_at": "2099-06-01T05:33:05+00:00", "lanes": ["0/1:snmp"], "reasons": [],
        "first_check": "", "work": [], "waiting": [],
    }  # fmt: skip

    async def keep(value: dict[str, object] | None) -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(text("DELETE FROM app_setting WHERE key = :k"),
                                 {"k": work.STATE_KEY})  # fmt: skip
                if value is not None:
                    db.add(AppSetting(key=work.STATE_KEY, value=value))
                await db.commit()
        finally:
            await engine.dispose()

    own = settings.model_copy(update={"poller_shards_total": 1})
    modules = load_modules(["about", "snmp", "discovery", "selfhealth", "poller"])
    run(keep(None))
    try:
        run(_one_item(settings, True))
        run(keep(kept))
        with client_for(own, modules) as client:
            login(client, make_user(own, UserRole.VIEWER, tag="times"))
            said = client.get("/api/v1/system/health").json()["collection"]["incident"]
            page = client.get("/m/selfhealth/panels").text
            for key in ("degraded_since", "expected_read_at", "detected_at", "signals"):
                assert said[key] == kept[key], key
            assert "Degradado desde el 2099-06-01 05:32:05 UTC" in page
            assert (
                "Última señal recibida del recolector 0/1 antes de la detección: "
                "2099-06-01 05:27:05 UTC" in page
            )
            assert "Lectura que debía ejecutarse: 2099-06-01 05:31:30 UTC" in page
            assert "Detectado: 2099-06-01 05:33:05 UTC" in page
            run(keep({**kept, "degraded_since": None, "since_basis": ""}))
            page = client.get("/m/selfhealth/panels").text
            assert "no consta desde cuándo" in page
            assert "Degradado desde" not in page
    finally:
        run(keep(None))
        run(_one_item(settings, False))
        cleanup(settings)
