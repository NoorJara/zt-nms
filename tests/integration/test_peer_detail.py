"""BGP neighbours: the action on the node page, the neighbour detail (header, state history,
samples) and what the manual «Agregar ítem» does today."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.test_choose_monitoring import _add, _db
from tests.integration.test_choose_monitoring import web as web
from tests.integration.webtools import run
from ztnms.core import charts, series
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem
from ztnms.core.series import StatusPoint

HEALTHY = frozenset({"established"})
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
START = NOW - timedelta(hours=24)


def test_one_reading_is_a_dot_and_missing_time_is_not_a_state() -> None:
    first = NOW - timedelta(hours=1)
    svg, legend = charts.state_history(
        [StatusPoint(first, "established")], START, NOW, HEALTHY,
        last_seen=first, interval_s=60, title="bgp",
    )  # fmt: skip
    assert svg.count("state-dot") == 1
    assert "state-gap" in svg  # before the first reading and after the last one
    assert "Sin muestras" in legend
    assert "Established" in legend
    assert "estado esperado" in legend


def test_a_state_lasts_until_the_last_reading_and_changes_are_drawn() -> None:
    pts = [
        StatusPoint(NOW - timedelta(hours=6), "established"),
        StatusPoint(NOW - timedelta(hours=3), "idle"),
    ]
    svg, legend = charts.state_history(
        pts, START, NOW, HEALTHY, last_seen=NOW - timedelta(minutes=1), interval_s=300, title="bgp"
    )
    assert "state-dot" not in svg
    assert 'class="state-ok"' in svg
    assert 'class="state-bad"' in svg
    assert "Idle" in legend
    assert "estado no esperado" in legend
    assert svg.count('class="state-gap"') == 1  # only before the first reading


def test_a_silent_item_is_all_gap() -> None:
    svg, _legend = charts.state_history([], START, NOW, HEALTHY, last_seen=None, interval_s=60)
    assert "state-gap" in svg
    assert "state-ok" not in svg
    assert "state-dot" not in svg


def _peer_item(settings: Settings, node_id: int, instance: str) -> int:
    async def read() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return int(
                    await db.scalar(
                        select(CatalogItem.id).where(
                            CatalogItem.node_id == node_id,
                            CatalogItem.instance == instance,
                            CatalogItem.metric_key == "bgp.peer_state",
                        )
                    )
                    or 0
                )
        finally:
            await engine.dispose()

    return run(read())


def _first_reading(settings: Settings, item_id: int) -> datetime:
    async def go() -> datetime:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                at = datetime.now(UTC) - timedelta(minutes=1)
                await series.write_status(db, at, [(item_id, "established")])
                mon = await db.scalar(
                    select(MonitoredItem).where(MonitoredItem.catalog_item_id == item_id)
                )
                assert mon is not None
                mon.last_text, mon.last_at, mon.last_polled_at = "established", at, at
                await db.commit()
                return at
        finally:
            await engine.dispose()

    return run(go())


def test_node_action_and_neighbour_detail(web: TestClient, settings: Settings) -> None:
    node_id, _where, token = _add(web, settings)
    page = web.get(f"/inventory/nodes/{node_id}").text
    assert "Ver y elegir los 2 vecinos BGP" in page
    assert f"/inventory/nodes/{node_id}/catalog?category=protocols#cat-protocols" in page
    assert "0 de 2 en monitoreo · 2 sin seleccionar" in page
    assert (
        "Avanzado: agregar un ítem por OID o por comando CLI" in page or "monitor-section" in page
    )

    chosen = _peer_item(settings, node_id, "192.0.2.2")
    form = {"csrf_token": token, "start": [str(chosen)], f"interval_{chosen}": "60"}
    web.post(f"/inventory/nodes/{node_id}/selection/apply", data=form)
    at = _first_reading(settings, chosen)
    page = web.get(f"/inventory/nodes/{node_id}").text
    assert "1 de 2 en monitoreo · 1 sin seleccionar" in page
    assert "192.0.2.2" in page
    assert "Ver detalle" in page

    detail = web.get(
        f"/inventory/nodes/{node_id}/data/instance",
        params={"category": "protocols", "instance": "192.0.2.2", "range": "24h"},
    ).text
    for text in (
        "Vecino BGP 192.0.2.2", "IP del vecino", "AS remoto", "65000", "Último estado observado",
        "Established", "Intervalo de consulta", "cada 60 s", "ROUTER-ELEGIR",
        at.strftime("%Y-%m-%d %H:%M:%S UTC"), "Historial de estados", "Sin muestras", "Muestras",
        "primera lectura guardada",
    ):  # fmt: skip
        assert text in detail, text
    assert "state-dot" in detail  # one reading: a dot

    other = web.get(
        f"/inventory/nodes/{node_id}/data/instance",
        params={"category": "protocols", "instance": "192.0.2.4"},
    )
    assert other.status_code == 404  # not selected: no detail, no invented data


def test_agregar_item_creates_and_monitors_in_one_step(web: TestClient, settings: Settings) -> None:
    node_id, _where, token = _add(web, settings)
    r = web.post(
        f"/m/discovery/nodes/{node_id}/items",
        data={"csrf_token": token, "name": "sysName prueba", "oid": "1.3.6.1.2.1.1.5.0",
              "value_type": "text", "unit": "", "interval_s": "300", "gap": ""},
    )  # fmt: skip
    assert r.status_code == 200
    assert "agregado y en monitoreo" in r.text
    _name, _attrs, items = _db(settings, node_id)
    custom = [i for i in items if i[1] == ""]
    assert [on for _i, _n, on in custom] == [True]  # enabled with no review step
