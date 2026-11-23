"""Verify independent SSH/Telnet LLDP and SNMP actions against real simulators."""

import os
import re
import sys

from playwright.sync_api import expect, sync_playwright


def select_detail(page, value):
    menu = page.locator("#topo-picker-menu")
    if menu.get_attribute("open") is None:
        menu.locator("summary").click()
    page.locator("#topo-elements").select_option(value)
    page.get_by_role("button", name="Ver detalle", exact=True).click()


base, username, password = sys.argv[1:]
with sync_playwright() as playwright:
    context = playwright.chromium.launch().new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    page.clock.install()
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(username)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    expect(page.get_by_role("heading", name="Disponibilidad de nodos")).to_be_visible()
    expect(page.locator("#topo-shell, #cy")).to_have_count(0)
    for label in ("Importar nodos", "Agregar nodo", "Ver topología"):
        expect(page.locator(".overview-actions").get_by_role("link", name=label)).to_have_count(1)
    with page.expect_response(lambda response: "/ui/home/panels" in response.url) as refresh:
        page.clock.fast_forward(31_000)
    assert refresh.value.ok
    assert not any(
        re.search(r"/api/v1/topology/|cytoscape|/static/js/topology\.js", url) for url in requests
    ), requests
    page.screenshot(path="/shots/topologia-inicio.png", full_page=True)
    page.get_by_role("link", name="Ver topología", exact=True).click()
    first = page.locator("#topo-elements optgroup[label='Nodos'] option[value^='n']").first
    expect(first).to_be_attached()
    page.goto(f"{base}/m/topology/?focus={first.get_attribute('value')}")
    expect(page.locator("#topo-panel")).to_be_visible()
    expect(page.get_by_role("button", name="Cerrar detalle")).to_be_focused()
    expect(page.get_by_role("tab", name="Datos", exact=True)).to_have_count(0)
    expect(page.get_by_role("tab", name="Alertas", exact=True)).to_have_count(0)
    assert (
        page.locator("#topo-context-tabs").bounding_box()["y"]
        >= page.locator("#cy").bounding_box()["y"] + page.locator("#cy").bounding_box()["height"]
    )
    tab = page.get_by_role("tab", name="Resumen", exact=True)
    tab.focus()
    page.keyboard.press("ArrowRight")
    expect(page.get_by_role("tab", name="Capacidades")).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("link", name="Abrir catálogo")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#topo-panel")).to_be_hidden()
    page.locator("nav.nav").get_by_role("link", name="Inicio", exact=True).click()

    page.locator("nav.nav").get_by_text("Transporte", exact=True).click()
    page.locator("nav.nav").get_by_role("link", name="Topología", exact=True).click()
    detail = page.locator("#detail")

    def link(peer: str, local: str = "PE-RAN-LAB1") -> None:
        picker = page.locator("#topo-elements")
        options = picker.locator("optgroup[label='Enlaces'] option")
        option = options.filter(has_text=re.compile(f"{local}.*{peer}|{peer}.*{local}"))
        expect(option).to_have_count(1)
        select_detail(page, option.get_attribute("value"))
        page.get_by_role("tab", name="LLDP", exact=True).click()
        expect(detail.get_by_role("button", name="Actualizar vecinos LLDP")).to_be_visible()

    def neighbours() -> list[dict]:
        return page.request.get(f"{base}/api/v1/topology/lldp").json()["neighbours"]

    expect(page.locator("#topo-status")).to_contain_text("enlaces")
    interactions = []
    page.on("request", lambda request: interactions.append(request.url))
    page.locator("#topo-search").fill("CSG-ATN-LAB-TXL03")
    expect(page.locator("#topo-status")).to_contain_text("coincidencias")
    page.locator("#topo-search").fill("")
    page.locator("#topo-controls > summary").click()
    page.get_by_label("Capas del mapa").click()
    isolated = page.get_by_label("Incluir nodos sin vecinos")
    isolated.uncheck()
    isolated.check()
    page.get_by_label("Capas del mapa").click()
    page.get_by_role("button", name="Acercar", exact=True).click()
    page.get_by_role("button", name="Ajustar mapa").click()
    page.get_by_role("button", name="Mostrar navegación").click()
    page.get_by_role("button", name="Contraer navegación").click()
    expect(page.locator("#app-sidebar")).to_have_class(re.compile("sidebar-collapsed"))
    page.get_by_role("button", name="Mostrar navegación").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#app-sidebar")).not_to_have_class(re.compile("sidebar-collapsed"))
    assert not [url for url in interactions if "/api/v1/topology/" in url], interactions
    print("PASS Inicio sin grafo y Topología con búsqueda, filtros, zoom y navegación")

    sites = page.locator("#topo-elements optgroup[label='Sitios'] option")
    expect(sites.first).to_be_attached()
    select_detail(page, sites.first.get_attribute("value"))
    expect(detail).to_contain_text("Disponibilidad guardada")
    collapse = page.get_by_role("button", name="Contraer sitio")
    if collapse.count():
        collapse.click()
    page.get_by_role("button", name="Expandir sitio").click()
    expect(page.get_by_role("button", name="Contraer sitio")).to_be_focused()
    page.get_by_role("button", name="Enfocar impacto").click()
    expect(page.get_by_role("button", name="Quitar enfoque")).to_have_attribute(
        "aria-pressed", "true"
    )
    page.get_by_role("button", name="Quitar enfoque").click()
    page.get_by_role("button", name="Contraer sitio").click()
    page.keyboard.press("Escape")

    geometry = page.locator("#cy").bounding_box()
    link("CSG-ATN-LAB-TXL03")
    expect(page.locator("#topo-selection-evidence")).to_contain_text("PE-RAN-LAB1")
    expect(page.locator("#topo-selection-evidence")).to_contain_text("CSG-ATN-LAB-TXL03")
    assert page.locator("#cy").bounding_box()["width"] == geometry["width"]
    expect(page.get_by_text("Ancho del detalle", exact=True)).to_have_count(0)
    selected = page.locator("#topo-elements").input_value()
    page.get_by_role("button", name="Centrar selección").focus()
    page.keyboard.press("Enter")
    full = page.get_by_role("button", name="Pantalla completa", exact=True)
    full.click()
    expect(page.get_by_role("button", name="Salir de pantalla completa")).to_have_attribute(
        "aria-pressed", "true"
    )
    select_detail(page, sites.first.get_attribute("value"))
    expect(detail).to_contain_text("Disponibilidad guardada")
    first_node = page.locator("#topo-elements optgroup[label='Nodos'] option[value^='n']").first
    select_detail(page, first_node.get_attribute("value"))
    expect(page.get_by_role("tab", name="Resumen")).to_have_attribute("aria-selected", "true")
    page.get_by_role("tab", name="Capacidades").click()
    expect(detail.get_by_role("link", name="Abrir catálogo")).to_be_visible()
    page.screenshot(path="/shots/topologia-nodo.png", full_page=True)
    link("CSG-ATN-LAB-TXL03")
    expect(page.get_by_role("tab", name="LLDP")).to_be_in_viewport()
    expect(detail.get_by_role("button", name="Actualizar vecinos LLDP")).to_be_in_viewport()
    page.screenshot(path="/shots/topologia-fullscreen.png", full_page=True)
    page.keyboard.press("Escape")
    expect(full).to_have_attribute("aria-pressed", "false")
    expect(detail.get_by_role("button", name="Actualizar vecinos LLDP")).to_be_visible()
    page.get_by_role("button", name="Ajustar mapa").click()
    page.screenshot(path="/shots/topologia-1440.png", full_page=True)
    for width in (1040, 390):
        page.set_viewport_size({"width": width, "height": 900})
        expect(detail.get_by_role("button", name="Actualizar vecinos LLDP")).to_be_visible()
        assert page.locator("#topo-elements").input_value() == selected
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.get_by_role("button", name="Ajustar mapa").click()
        page.screenshot(path=f"/shots/topologia-{width}.png", full_page=True)
    page.set_viewport_size({"width": 1440, "height": 1000})
    before = neighbours()
    expect(detail).to_contain_text("2020-01-01")
    expect(detail.get_by_role("region", name="Lecturas de puertos")).to_have_count(0)
    page.get_by_role("tab", name="Interfaces", exact=True).click()
    detail.get_by_role("button", name="Leer estado de puertos en vivo").click()
    expect(detail.get_by_role("region", name="Lecturas de puertos")).to_contain_text("up")
    assert before == neighbours(), "SNMP changed stored LLDP observations"
    page.get_by_role("tab", name="LLDP", exact=True).click()
    detail.get_by_role("button", name="Actualizar vecinos LLDP").click()
    expect(detail).to_contain_text("SSH · puerto 22", timeout=45000)
    expect(detail).to_contain_text("TELNET · puerto 23")
    expect(detail.get_by_text("Enlace observado", exact=False)).to_have_count(2)
    assert before != neighbours(), "successful CLI did not update LLDP observations"
    expect(detail).to_contain_text("SNMP · Completa")
    page.screenshot(path="/shots/topologia-ssh-telnet-snmp.png", full_page=True)
    print("PASS SSH y Telnet efectivos en L2, puertos SNMP y marcas LLDP independientes")

    link("PE-RAN-LAB2")
    page.get_by_role("tab", name="LLDP", exact=True).click()
    detail.get_by_role("button", name="Actualizar vecinos LLDP").click()
    expect(detail).to_contain_text("Consulta no ejecutada", timeout=45000)
    expect(detail).to_contain_text("Enlace observado")
    expect(detail).to_contain_text("Se conserva la información guardada de este extremo")
    page.get_by_role("tab", name="Interfaces", exact=True).click()
    detail.get_by_role("button", name="Leer estado de puertos en vivo").click()
    expect(detail).to_contain_text("SNMP · Fallida", timeout=45000)
    expect(detail).to_contain_text("Lectura incompleta")
    expect(detail.get_by_role("region", name="Lecturas de puertos")).to_contain_text("up")
    expect(detail.get_by_text("DOWN", exact=True)).to_have_count(0)
    page.screenshot(path="/shots/topologia-fallo-parcial.png", full_page=True)
    print("PASS identidad SSH pendiente y fallo SNMP remoto no se muestran como caída")

    link("CSG-ACSR-LAB-TXL04", local="CSG-ATN-LAB-TXL03")
    prior = [row for row in neighbours() if row["node"] == "CSG-ACSR-LAB-TXL04"]
    assert prior
    page.get_by_role("tab", name="LLDP", exact=True).click()
    detail.get_by_role("button", name="Actualizar vecinos LLDP").click()
    expect(detail).to_contain_text("Falló la consulta", timeout=45000)
    expect(detail).to_contain_text("Enlace observado")
    assert prior == [row for row in neighbours() if row["node"] == "CSG-ACSR-LAB-TXL04"]
    print("PASS autenticación Telnet rechazada conserva LLDP del extremo fallido")

    empty = page.context.new_page()
    empty.route(
        "**/api/v1/topology/graph?*",
        lambda route: route.fulfill(
            json={
                "elements": {"nodes": [], "edges": []},
                "meta": {"filters": {"sites": [], "vendors": []}},
            }
        ),
    )
    empty.goto(f"{base}/m/topology/")
    expect(empty.get_by_role("heading", name="Tu red empieza aquí")).to_be_visible()
    expect(empty.get_by_role("link", name="Agregar nodo")).to_be_visible()
    expect(empty.locator("#topo-toolbar")).to_be_hidden()
    expect(empty.locator("#topo-status")).to_be_hidden()
    expect(empty.get_by_role("tablist")).to_have_count(0)
    assert 300 <= empty.locator("#cy").bounding_box()["height"] <= 380
    empty.screenshot(path="/shots/topologia-vacia.png", full_page=True)
    empty.close()
    page.goto(f"{base}/m/topology/")
    expect(page.locator("#topo-status")).to_contain_text("enlaces visibles")
    page.locator("#topo-controls > summary").click()
    page.locator("#topo-filters select[name=status]").select_option("down")
    expect(page.get_by_role("heading", name="No hay resultados para estos filtros")).to_be_visible()
    expect(page.get_by_role("link", name="Agregar nodo")).to_have_count(0)
    page.get_by_role("button", name="Restablecer filtros").click()
    expect(page.locator("#topo-status")).to_be_visible()

    synthetic = page.context.new_page()
    sites_fixture = ["Acceso de laboratorio", "Núcleo de laboratorio", "Transporte de laboratorio"]
    types = [
        ("P", "PE"),
        ("agregacion", "ATN"),
        ("agregacion", "ACSR"),
        ("acceso", ""),
        ("transporte", "R6K"),
        ("servidor", "SERVER"),
        ("", ""),
    ]
    fixture_nodes = [
        {
            "data": {
                "id": f"n{n + 1}",
                "node_id": n + 1,
                "label": f"Lab {n + 1:02d}",
                "site_id": n // 8 + 1,
                "site": sites_fixture[n // 8],
                "role": types[n % 7][0],
                "tipo": types[n % 7][1],
                "status": ("up", "warning", "down")[n % 3],
                "checked_at": "2026-11-21T12:00:00Z",
                "alerts": {"warning": 1} if n % 6 == 0 else {},
            },
            "classes": "",
        }
        for n in range(24)
    ]
    fixture_edges = [
        {
            "data": {
                "id": f"f{n}",
                "source": f"n{n}",
                "target": f"n{n + 1}",
                "label": f"Puerto {n}",
                "kind": "transport" if n % 6 == 0 else "lldp",
                "state": "ok",
                "lldp_active": n % 5 != 0,
                "both_sides": n % 4 != 0,
            },
            "classes": "transport"
            if n % 6 == 0
            else "stale"
            if n % 5 == 0
            else "oneway"
            if n % 4 == 0
            else "ok",
        }
        for n in range(1, 24)
    ]
    synthetic.route(
        "**/api/v1/topology/graph?*",
        lambda route: route.fulfill(
            json={
                "elements": {"nodes": fixture_nodes, "edges": fixture_edges},
                "meta": {"filters": {"sites": sites_fixture, "vendors": []}},
            }
        ),
    )
    synthetic.goto(f"{base}/m/topology/")
    expect(synthetic.locator("#topo-status")).to_contain_text("24 nodos")
    for site_id in range(1, 4):
        select_detail(synthetic, f"site:{site_id}")
        synthetic.get_by_role("button", name="Expandir sitio").click()
    synthetic.get_by_role("button", name="Cerrar detalle").click()
    synthetic.get_by_role("heading", name="Topología de red").evaluate(
        "(heading) => { heading.textContent = 'Topología sintética · 24 equipos'; }"
    )
    synthetic.screenshot(path="/shots/topologia-sintetica-24.png", full_page=True)
    synthetic.close()
    print("PASS fullscreen con contexto, estados vacíos y composición sintética de 24 equipos")

    def graph_fixture(graph_calls, payload):
        def fulfill(route):
            graph_calls.append(route.request.url)
            route.fulfill(json=payload)

        return fulfill

    for count in (100, 1000) if os.environ.get("ZTNMS_NOC_MAP_SCALE") == "1" else ():
        names = [f"Sitio sintético {i:02d}" for i in range(count // 20)]
        nodes = [
            {
                "data": {
                    "id": f"n{i + 1}",
                    "node_id": i + 1,
                    "label": f"Equipo sintético {i:04d}",
                    "site_id": i // 20 + 1,
                    "site": names[i // 20],
                    "status": "down" if i < 40 else "up",
                    "checked_at": None if i == 1 else "2026-11-21T10:00:00Z",
                    "sample_at": None,
                    "collection_closed": i == 0,
                    "alerts": {"critical": 1} if i < 2 else {},
                },
                "classes": "down" if i < 40 else "up",
            }
            for i in range(count)
        ]
        edges = [
            {
                "data": {
                    "id": f"l{i}",
                    "source": f"n{i}",
                    "target": f"n{i + 1}",
                    "label": f"GigabitEthernet0/3/{i}",
                    "kind": "lldp",
                    "state": "unknown",
                    "lldp_active": True,
                    "both_sides": i % 3 == 0,
                    "neighbour_id": i,
                },
                "classes": "unknown" if i % 3 == 0 else "unknown oneway",
            }
            for i in range(1, count - 1)
        ]
        edges.append({**edges[0], "data": {**edges[0]["data"], "id": "l-parallel"}})
        synthetic = page.context.new_page()
        graph_calls = []

        synthetic.route(
            "**/api/v1/topology/graph?*",
            graph_fixture(
                graph_calls,
                {
                    "elements": {"nodes": nodes, "edges": edges},
                    "meta": {"filters": {"sites": names, "vendors": []}},
                },
            ),
        )
        cdp = page.context.new_cdp_session(synthetic)
        cdp.send("Performance.enable")
        synthetic.goto(f"{base}/m/topology/")
        expect(synthetic.locator("#topo-status")).to_contain_text("enlaces visibles")
        ready = synthetic.evaluate("performance.now()")
        site_picker = synthetic.locator("#topo-elements")
        for site_id, expected in ((1, "Afectación parcial"), (2, "Afectación total")):
            select_detail(synthetic, f"site:{site_id}")
            expect(synthetic.locator("#detail")).to_contain_text(expected)
        select_detail(synthetic, "site:1")
        start = synthetic.evaluate("performance.now()")
        synthetic.get_by_role("button", name="Expandir sitio").click()
        expect(synthetic.get_by_role("button", name="Contraer sitio")).to_be_focused()
        expansion = synthetic.evaluate("performance.now()") - start
        options = site_picker.locator("optgroup[label='Enlaces'] option").filter(
            has_text="GigabitEthernet0/3/1 · Equipo sintético 0001"
        )
        expect(options).to_have_count(2)
        synthetic.keyboard.press("Escape")
        synthetic.locator("#topo-search").fill("Equipo sintético 0003")
        expect(synthetic.locator("#topo-status")).to_contain_text("coincidencias")
        assert len(graph_calls) == 1, graph_calls
        metrics = {
            metric["name"]: metric["value"]
            for metric in cdp.send("Performance.getMetrics")["metrics"]
        }
        print(
            f"SYNTHETIC {count} nodos · {len(edges)} enlaces · listo {ready:.0f} ms "
            f"· expandir {expansion:.0f} ms "
            f"· JS heap {metrics['JSHeapUsedSize'] / 1048576:.1f} MiB "
            f"· hilo principal {metrics['TaskDuration'] * 1000:.0f} ms · 1 petición de grafo"
        )
        synthetic.screenshot(path=f"/shots/topologia-sintetica-{count}.png", full_page=True)
        synthetic.close()
