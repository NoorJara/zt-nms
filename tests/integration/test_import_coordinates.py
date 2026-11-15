"""Import (nodes and POPs): the POP of a row is its mnemonic, coordinates can come in the same row
or in a second load and can be corrected on request (with a preview), a node always has a POP, and a
POP export can be edited and imported again."""

import re

from sqlalchemy import delete, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TXC%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXC%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _site(settings: Settings, nemo: str) -> Site | None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await pops.by_nemonico(db, nemo)
    finally:
        await engine.dispose()


async def _node_pop(settings: Settings, ip: str) -> str | None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (await db.execute(select(Node).where(Node.mgmt_ip == ip))).scalar_one_or_none()
            if row is None:
                return "NO-NODE"
            site = await db.get(Site, row.site_id)
            return site.nemonico if site else None
    finally:
        await engine.dispose()


async def _make_pop(settings: Settings, nemo: str, **fields: object) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name=f"{nemo} sitio")
            await pops.apply_fields(db, site, nemonico=nemo, **fields)  # type: ignore[arg-type]
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


def _paste(c, token: str, text: str, **extra: str):  # type: ignore[no-untyped-def]
    data = {"csrf_token": token, "list": text, "role": "otro", **extra}
    return c.post("/m/discovery/bulk", data=data)


def _confirm_nodes(c, location: str, **extra: str):  # type: ignore[no-untyped-def]
    prev = c.get(location)
    assert prev.status_code == 200, prev.text
    r = c.post(
        location.split("?")[0] + "/confirm", data={"csrf_token": csrf_from(prev.text), **extra}
    )
    assert r.status_code == 303, r.text
    return prev, r


def test_nodes_with_their_pop_by_mnemonic_and_coordinates_in_the_same_row(
    settings: Settings,
) -> None:
    cleanup(settings)
    run(_wipe(settings))
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, make_user(settings, UserRole.ADMIN))
            text = (
                "ip,pop,rol,tipo,lat,lon,pop_nombre\n"
                '198.18.231.1,txc001,acceso,POP,"-33,45","-70,66",Sitio uno\n'  # decimal comma
                "198.18.231.2,TXC001,acceso,,,,\n"  # the same POP, second node
                "198.18.231.3,TXC002,PE,RE,-20.5,-69.1,\n"
            )
            r = _paste(c, token, text, create_sites="1")
            assert r.status_code == 303, r.text
            prev, _ = _confirm_nodes(c, r.headers["location"], create_sites="1")
            assert "198.18.231.1" in prev.text
            one = run(_site(settings, "TXC001"))
            assert one is not None
            assert one.name == "Sitio uno"  # the POP is created by its mnemonic
            assert (one.lat, one.lon) == (-33.45, -70.66)  # a decimal comma is understood
            assert one.tipo == "POP"
            two = run(_site(settings, "TXC002"))
            assert two is not None
            assert (two.lat, two.lon, two.tipo) == (-20.5, -69.1, "RE")  # R/E: a site type
            assert run(_node_pop(settings, "198.18.231.1")) == "TXC001"
            assert run(_node_pop(settings, "198.18.231.2")) == "TXC001"
            assert run(_node_pop(settings, "198.18.231.3")) == "TXC002"
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_bad_coordinates_and_rows_without_a_pop_are_explained_in_the_preview(
    settings: Settings,
) -> None:
    cleanup(settings)
    run(_wipe(settings))
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, make_user(settings, UserRole.ADMIN))
            text = (
                "ip,pop,lat,lon\n"
                "198.18.231.11,TXC011,95,-70\n"  # latitude out of range
                "198.18.231.12,TXC012,-33.4,\n"  # only one of the two
                "198.18.231.13,TXC013,-70.6,-33.4\n"  # valid numbers but swapped: not in Chile
                "198.18.231.14,,-33.4,-70.6\n"  # no POP at all
            )
            r = _paste(c, token, text, create_sites="1")
            prev = c.get(r.headers["location"])
            html = prev.text
            assert "coordenadas" in html
            assert "fuera de Chile" in html  # a note, not an error
            assert "invertidas" in html
            assert "sin POP" in html  # a node needs a POP
            _confirm_nodes(c, r.headers["location"], create_sites="1")
            assert run(_node_pop(settings, "198.18.231.13")) == "TXC013"  # the note does not block
            for ip in ("198.18.231.11", "198.18.231.12", "198.18.231.14"):
                assert run(_node_pop(settings, ip)) == "NO-NODE", ip  # invalid rows are not created
    finally:
        run(_wipe(settings))
        cleanup(settings)


def _pops_import(c, token: str, text: str, **overrides: str):  # type: ignore[no-untyped-def]
    r = _paste(c, token, text, mode="pops")
    assert r.status_code == 303, r.text
    assert r.headers["location"].endswith("?mode=pops")
    page = c.get(r.headers["location"])
    assert 'name="mode" value="pops" checked' in page.text  # the chosen mode is kept
    form = {
        "csrf_token": csrf_from(page.text),
        "mode": "pops",
        "extract": "0",
        "on_existing": "update",
    }
    for sel in re.finditer(r'<select name="(map_\w+)">(.*?)</select>', page.text, re.S):
        chosen = re.search(r'<option value="(\d+)" selected', sel.group(2))
        if chosen:
            form[sel.group(1)] = chosen.group(1)
    form.update(overrides)
    applied = c.post(r.headers["location"].split("?")[0], data=form)
    assert applied.status_code == 303, applied.text
    return page, applied.headers["location"]


def test_a_second_load_completes_and_then_corrects_the_coordinates(settings: Settings) -> None:
    cleanup(settings)
    run(_wipe(settings))
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, make_user(settings, UserRole.ADMIN))
            # first load: POPs without coordinates
            _, loc = _pops_import(c, token, "pop;nombre del pop\nTXC021;Alfa\nTXC022;Beta")
            prev = c.get(loc)
            assert "TXC021" in prev.text
            c.post(loc.split("?")[0] + "/confirm", data={"csrf_token": csrf_from(prev.text)})
            assert run(_drain_jobs(settings)) == ["done"]
            a = run(_site(settings, "TXC021"))
            assert a is not None
            assert (a.name, a.lat, a.lon) == ("Alfa", None, None)

            # second load: only mnemonic and coordinates complete them
            text = "pop;lat;lon\nTXC021;-33,45;-70,66\nTXC022;-34.1;-71.2"
            _, loc = _pops_import(c, token, text)
            prev = c.get(loc)
            assert "coordenadas" in prev.text  # what will be completed
            c.post(loc.split("?")[0] + "/confirm", data={"csrf_token": csrf_from(prev.text)})
            assert run(_drain_jobs(settings)) == ["done"]
            a = run(_site(settings, "TXC021"))
            assert a is not None
            assert (a.lat, a.lon) == (-33.45, -70.66)

            # correcting them: without the option nothing changes ("sin cambios")...
            text = "pop;lat;lon\nTXC021;-35.0;-72.0"
            _, loc = _pops_import(c, token, text)
            prev = c.get(loc)
            assert "sin cambios" in prev.text
            # ...with it, the preview says old -> new and the confirmation applies it
            _, loc = _pops_import(c, token, text, overwrite_coords="1")
            prev = c.get(loc)
            assert "coordenadas -33.45000, -70.66000 → -35.00000, -72.00000" in prev.text
            c.post(loc.split("?")[0] + "/confirm", data={"csrf_token": csrf_from(prev.text)})
            assert run(_drain_jobs(settings)) == ["done"]
            a = run(_site(settings, "TXC021"))
            assert a is not None
            assert (a.lat, a.lon) == (-35.0, -72.0)
            b = run(_site(settings, "TXC022"))
            assert b is not None
            assert (b.lat, b.lon) == (-34.1, -71.2)  # the other POP was not touched
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_coordinates_from_a_data_source_are_a_fallback_the_file_replaces(
    settings: Settings,
) -> None:
    cleanup(settings)
    run(_wipe(settings))
    run(_make_pop(settings, "TXC031", lat=-33.0, lon=-70.0))

    async def inherit() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await pops.by_nemonico(db, "TXC031")
                assert site is not None
                site.attrs = {**site.attrs, pops.COORDS_SOURCE_KEY: "datasource:grafo"}
                await db.commit()
        finally:
            await engine.dispose()

    run(inherit())
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, make_user(settings, UserRole.ADMIN))
            # no «sobrescribir»: the coordinates were not the operator's, so the file's win anyway
            _, loc = _pops_import(c, token, "pop;lat;lon\nTXC031;-36.5;-72.5")
            prev = c.get(loc)
            c.post(loc.split("?")[0] + "/confirm", data={"csrf_token": csrf_from(prev.text)})
            assert run(_drain_jobs(settings)) == ["done"]
            s = run(_site(settings, "TXC031"))
            assert s is not None
            assert (s.lat, s.lon) == (-36.5, -72.5)
            assert pops.COORDS_SOURCE_KEY not in s.attrs  # now they are the operator's own
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_a_pop_export_can_be_edited_and_imported_again(settings: Settings) -> None:
    cleanup(settings)
    run(_wipe(settings))
    sid = run(_make_pop(settings, "TXC041", lat=-33.1, lon=-70.1, comuna="Comuna Z"))
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, make_user(settings, UserRole.ADMIN))
            csv_text = c.get(f"/inventory/export.csv?what=sites&site={sid}").content.decode(
                "utf-8-sig"
            )
            assert csv_text.splitlines()[0].startswith("POP,Nombre del POP,Tipo")
            assert (
                "TXC041" in csv_text
            )  # the mnemonic is in the export: the key for importing again
            r = _paste(c, token, csv_text, mode="pops")
            page = c.get(r.headers["location"])
            for target in (
                "pop",
                "pop_nombre",
                "tipo",
                "region",
                "comuna",
                "direccion",
                "lat",
                "lon",
            ):
                sel = re.search(rf'<select name="map_{target}">(.*?)</select>', page.text, re.S)
                assert sel, target
                assert re.search(r'<option value="\d+" selected', sel.group(1)), (
                    f"{target} not guessed"
                )
    finally:
        run(_wipe(settings))
        cleanup(settings)
