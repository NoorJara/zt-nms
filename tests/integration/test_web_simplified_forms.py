"""POP and node forms: the essentials in view, the rest behind «Avanzado»; the POP list shows only
what is used by default (the rest one click away)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


async def _seed(settings: Settings) -> tuple[int, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name=f"{PREFIX}forms")
            await pops.apply_fields(
                db, site, nemonico="TFM01", comuna="Comuna X", lat=-33.1, lon=-70.1
            )
            bare = await inv.save_site(db, site=None, name=f"{PREFIX}forms sin coord")
            await pops.apply_fields(db, bare, nemonico="TFM02")
            from_graph = await pops.by_nemonico(db, "TFM01")
            assert from_graph is not None
            from_graph.attrs = {**from_graph.attrs, pops.COORDS_SOURCE_KEY: "datasource:lab"}
            node = await inv.create_node(
                db, mgmt_ip="198.18.230.1", site_id=site.id, role=inv.NodeRole.OTHER,
                snmp_credential_id=None,
            )  # fmt: skip
            await db.commit()
            return site.id, node.id
    finally:
        await engine.dispose()


def _before(html: str, first: str, then: str) -> bool:
    return 0 <= html.index(first) < html.index(then)


def test_the_pop_list_shows_only_what_is_used_and_the_rest_is_one_click_away(
    web: TestClient, settings: Settings
) -> None:
    run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    html = web.get("/inventory/pops", params={"q": "TFM0"}).text
    for col in (
        "<th>Nemónico</th>",
        "<th>Nombre</th>",
        "<th>Tipo</th>",
        "<th>Coordenadas</th>",
        "<th>Nodos</th>",
    ):
        assert col in html, col
    for col in (
        "<th>Región</th>",
        "<th>Comuna</th>",
        "<th>Dirección</th>",
        "<th>Perfil SNMP</th>",
        "<th>CLI</th>",
    ):
        assert col not in html, col
    assert "Ver región, comuna, dirección y herencia SNMP/CLI" in html
    assert "· grafo" in html  # the coordinates came from a data source: say so
    assert 'title="Sin coordenadas: no aparece en el mapa"' in html  # TFM02
    full = web.get("/inventory/pops", params={"q": "TFM0", "cols": "all"}).text
    for col in (
        "<th>Región</th>",
        "<th>Comuna</th>",
        "<th>Dirección</th>",
        "<th>Perfil SNMP</th>",
        "<th>CLI</th>",
    ):
        assert col in full, col
    assert "Comuna X" in full
    assert "Ocultar región, comuna, dirección y herencia" in full


def test_the_pop_form_has_the_essentials_up_front_and_the_rest_in_advanced(
    web: TestClient, settings: Settings
) -> None:
    sid, _node = run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    for url in (f"/inventory/pops/{sid}",):  # the site form is only for editing (ADR-063)
        html = web.get(url).text
        start = html.index("<summary>Avanzado")  # the POP form's own «Avanzado»
        for essential in (
            'name="nemonico"',
            'name="name"',
            'name="tipo"',
            'name="lat"',
            'name="lon"',
        ):
            assert (
                html.index(essential, html.index("Guardar POP") - 6000) < start
                or essential in html[:start]
            ), essential
        advanced = html[start : html.index("</details>", start)]
        for field in (
            'name="region"',
            'name="comuna"',
            'name="direccion"',
            'name="snmp_credential_id"',
            'name="cli_method"',
            'name="cli_port"',
        ):
            assert field in advanced, field
        assert "Avanzado" in advanced
        for essential in ('name="lat"', 'name="lon"'):
            assert essential not in advanced  # coordinates are not hidden: the map needs them
    editing = web.get(f"/inventory/pops/{sid}").text
    assert 'class="advanced" open' in editing  # a POP that has advanced data shows it open


def test_the_node_forms_ask_for_ip_pop_role_and_snmp_and_hide_the_rest(
    web: TestClient, settings: Settings
) -> None:
    _sid, node = run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    html = web.get("/m/discovery/nodes/new").text
    start = html.index("<summary>Avanzado")
    end = html.index("</details>", start)
    advanced = html[start:end]
    assert 'name="display_name"' in html[:start]  # the name is asked up front, by IP and site
    for field in (
        'name="snmp_credential_alt_id"',
        'name="hint_vendor"',
        'name="hint_model"',
    ):
        assert field in advanced, field
    # SSH/Telnet is configured during onboarding (444a247) in its own block, shown only when the
    # ``cli`` module is loaded: it is never hidden in «Avanzado»
    for field in ('name="cli_method"', 'name="cli_port"'):
        assert field not in advanced, field
    for field in (
        'name="mgmt_ip"',
        'name="pop"',
        'name="role"',
        'name="snmp_credential_id"',
    ):
        assert field in html
        assert field not in advanced, field  # these stay in view
    assert 'data-new-credential="/inventory/credentials/new"' in html[:start]
    assert 'name="community"' not in html
    assert "Lo mínimo" in html
    edit = web.get(f"/inventory/nodes/{node}/edit").text
    start = edit.index("<summary>Avanzado")
    advanced = edit[start : edit.index("</details>", start)]
    assert 'name="cli_method"' in advanced
    assert 'name="cli_port"' in advanced
    for field in ('name="mgmt_ip"', 'name="pop"', 'name="role"', 'name="snmp_credential_id"'):
        assert field in edit
        assert field not in advanced, field
