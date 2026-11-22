"""Selection and fullscreen against deployed assets and read-only application responses."""

import json
import os
import re
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

HOOK = """(() => {
  const fetch = window.fetch.bind(window);
  window.fetch = (...args) => {
    const result = fetch(...args);
    if (args[0] !== window.testDelayEndpoint) return result;
    return new Promise((resolve, reject) => {
      window.testReleaseDetail = () => result.then(resolve, reject);
    });
  };
  Object.defineProperty(window, "cytoscape", {
    configurable: true,
    set(factory) {
      const observed = (...args) => (window.testTopology = factory(...args));
      Object.defineProperty(window, "cytoscape", {value: observed, configurable: true});
    }
  });
})();"""


def follow_snapshot(page, base, data, failure):
    def respond(route):
        url = urlsplit(route.request.url)
        path = url.path + ("?" + url.query if url.query else "")
        if path == failure[0]:
            route.fulfill(status=503, body="Controlled outage")
        elif path in data["pages"]:
            route.fulfill(**data["pages"][path])
        else:
            route.continue_()

    page.route(f"{base}/**", respond)


def capture(page, label):
    canvas = page.locator("#cy").bounding_box()
    if canvas:
        page.mouse.move(canvas["x"] + 4, canvas["y"] + 8)
    page.mouse.move(0, 0)
    page.evaluate("document.scrollingElement.scrollTop = 0")
    page.screenshot(path=f"/shots/{label}.png", full_page=True)


def element_id(page, selector):
    return page.evaluate("(selector) => testTopology.elements(selector).first().id()", selector)


def tap(page, id_, *, mouse=True):
    where = page.evaluate(
        """(id) => {
          const element = testTopology.getElementById(id);
          return element.isNode() ? element.renderedPosition() : element.renderedMidpoint();
        }""",
        id_,
    )
    if mouse:
        page.locator("#cy").click(position=where)
    else:
        page.evaluate("(id) => testTopology.getElementById(id).emit('tap')", id_)


def summary(page, label):
    expect(page.locator("#topo-context-prompt")).to_be_hidden()
    expect(page.get_by_role("tab", name="Resumen", exact=True)).to_have_attribute(
        "aria-selected", "true"
    )
    expect(page.get_by_role("tabpanel", name="Resumen", exact=True)).to_contain_text(label)


def check_demo_links(page):
    links = page.evaluate("""testTopology.edges('[neighbour_id]').map(e =>
        [e.source().data('label'), e.target().data('label')].sort().join(' / '))""")
    assert {
        "PE-RAN-LAB1 / PE-RAN-LAB2",
        "CSG-ATN-LAB-TXL03 / PE-RAN-LAB1",
        "CSG-ATN-LAB-TXL03 / PE-RAN-LAB2",
    } <= set(links)


def check_parallel_paths(context, base, data):
    fixture = deepcopy(data)
    graph_path = "/api/v1/topology/graph?isolated=1&view=map"
    graph = json.loads(fixture["pages"][graph_path]["body"])
    nodes = graph["elements"]["nodes"]
    pe = [node["data"]["id"] for node in nodes if node["data"]["label"].startswith("PE-RAN-")]
    edges = graph["elements"]["edges"]
    original = next(
        edge for edge in edges if {edge["data"]["source"], edge["data"]["target"]} == set(pe)
    )
    synthetic = deepcopy(original)
    synthetic["data"].update(
        id="fixture-parallel",
        source=original["data"]["target"],
        target=original["data"]["source"],
        label="Puertos sintéticos del fixture",
    )
    synthetic["data"].pop("neighbour_id")
    edges.append(synthetic)
    fixture["pages"][graph_path]["body"] = json.dumps(graph)
    page = context.new_page()
    follow_snapshot(page, base, fixture, [None])
    page.goto(f"{base}/m/topology/")
    expect(page.locator("#topo-shell")).to_have_class(re.compile("topo-ready"))
    page.locator("h1").evaluate(
        "(el) => { el.textContent += ' · Fixture sintético de paralelos'; }"
    )
    actual = original["data"]["id"]
    midpoints, offsets = page.evaluate(
        """ids => {
        const links = ids.map(id => testTopology.getElementById(id));
        return [links.map(edge => edge.renderedMidpoint()),
                links.map(edge => edge.data('parallelOffset'))];
    }""",
        [actual, "fixture-parallel"],
    )
    assert len(set(offsets)) == 2
    assert sum(offsets) == 0
    assert abs(midpoints[0]["y"] - midpoints[1]["y"]) > 6, midpoints
    capture(page, "fixture-paralelos-1440")

    site_id = next(node["data"]["site_id"] for node in nodes if node["data"]["id"] == pe[0])
    tap(page, f"site:{site_id}", mouse=False)
    page.get_by_role("button", name="Contraer sitio").click()
    bundle = page.evaluate(
        """original => testTopology.edges('.bundled').filter(edge =>
        edge.data('members').some(link => link.id === original)).first().id()""",
        actual,
    )
    members, label = page.evaluate(
        """id => {
        const link = testTopology.getElementById(id);
        return [link.data('members').map(member => member.id), link.style('label')];
    }""",
        bundle,
    )
    assert set(members) == {actual, "fixture-parallel"}
    assert label == "\u00d72"
    tap(page, bundle, mouse=False)
    summary(page, "2 enlaces guardados")
    expect(page.locator("#detail li")).to_have_count(2)
    capture(page, "fixture-resumen-x2-1440")
    page.close()


def check_roles(page):
    capture(page, "demo-funciones-1440")
    for name, role, label, shot in (
        ("PE-RAN-LAB1", "provider_edge", "Router PE · Provider Edge", "pe1"),
        ("PE-RAN-LAB2", "provider_edge", "Router PE · Provider Edge", "pe2"),
        ("CSG-ATN-LAB-TXL03", "access_extension", "Extensión ATN", "atn"),
        ("CSG-ACSR-LAB-TXL04", "external", "Vecino externo", "externo"),
    ):
        node = element_id(page, f'node[label = "{name}"]')
        evidence = page.evaluate("(id) => testTopology.getElementById(id).data()", node)
        assert evidence["functional_role"] == role
        assert evidence["functional_label"] == label
        assert evidence["role_source"] in {"explicit", "discovered"}
        if role != "external":
            assert evidence["location_name"]
            assert evidence["role_evidence"]
        tap(page, node)
        summary(page, label)
        expect(page.get_by_role("tabpanel", name="Resumen", exact=True)).to_contain_text("Fuente:")
        capture(page, f"demo-{shot}-1440")
        print(
            f"{name}: {role}, {evidence['role_source']}, {evidence['role_evidence']}, "
            f"{evidence['location_name']}, {evidence['location_type']}"
        )
    tap(page, element_id(page, "node.site-group"))
    summary(page, "Disponibilidad guardada")
    capture(page, "demo-sitio-1440")


def check_context_preview(page, width, failure):
    node = element_id(page, 'node[label = "PE-RAN-LAB1"]')
    node_id = page.evaluate("(id) => testTopology.getElementById(id).data('node_id')", node)
    requests = []
    page.on("request", lambda request: requests.append((request.method, request.url)))
    if width == 1440:
        failure[0] = f"/m/topology/panel/node/{node_id}"
    tap(page, node)
    if failure[0]:
        summary(page, "HTTP 503")
        failure[0] = None
        page.get_by_role("button", name="Reintentar", exact=True).click()
    summary(page, "Última comprobación")
    if width == 1440:
        for label in ("Capacidades", "Interfaces", "Alertas", "LLDP", "Datos"):
            page.get_by_role("tab", name=label, exact=True).click()
            panel = page.get_by_role("tabpanel", name=label, exact=True)
            count = panel.locator("tbody tr").count()
            assert 1 <= count <= 10, (label, count)
            expect(panel.get_by_role("link", name=re.compile("Ver todos"))).to_be_visible()
        alert_tab = page.get_by_role("tab", name="Alertas", exact=True)
        alert_tab.click()
        panel = page.get_by_role("tabpanel", name="Alertas", exact=True)
        assert panel.locator('tbody a[href^="/m/alerting/alert/"]').count() > 0
        capture(page, "demo-detalle-escritorio")
        page.get_by_role("button", name="Pantalla completa", exact=True).click()
        expect(page.get_by_role("button", name="Salir de pantalla completa")).to_be_visible()
        expect(alert_tab).to_have_attribute("aria-selected", "true")
        expect(panel).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="Pantalla completa", exact=True)).to_be_visible()
        expect(alert_tab).to_have_attribute("aria-selected", "true")
        expect(page.locator("#topo-detail-title")).to_have_text("PE-RAN-LAB1")
        external = element_id(page, 'node[status = "external"]')
        tap(page, external, mouse=False)
        summary(page, "Elemento externo no administrado")
        expect(page.get_by_role("tab")).to_have_count(1)
    else:
        page.get_by_role("tab", name="Interfaces", exact=True).click()
        panel = page.get_by_role("tabpanel", name="Interfaces", exact=True)
        expect(panel.locator("tbody tr").first).to_be_visible()
        page.locator("#topo-context-tabs").scroll_into_view_if_needed()
        page.screenshot(path="/shots/demo-detalle-movil.png", full_page=True)
    assert all(method == "GET" and "/topology/graph" not in url for method, url in requests)
    print(f"PASS detalle contextual demo {width} px")


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    repro = os.environ.get("ZTNMS_TOPO_REPRO") == "1"
    context_preview = os.environ.get("ZTNMS_TOPO_CONTEXT") == "1"
    environments = (
        ((8496, "demo"),) if repro or context_preview else ((8480, "desarrollo"), (8496, "demo"))
    )
    widths = tuple(map(int, os.environ.get("ZTNMS_TOPO_WIDTHS", "1440,1040,390").split(",")))
    for port, name in environments:
        base = f"http://127.0.0.1:{port}"
        data = json.loads(Path(f"/readout/{name}.json").read_text())
        for width in (1440,) if repro else widths:
            print(f"Chromium {name} {width}")
            context = browser.new_context(viewport={"width": width, "height": 1000})
            context.add_init_script(HOOK)
            page = context.new_page()
            errors = []
            responses = []
            page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
            page.on(
                "response", lambda res, responses=responses: responses.append((res.url, res.status))
            )
            failure = [None]
            follow_snapshot(page, base, data, failure)
            page.goto(f"{base}/m/topology/")
            expect(page.locator("#topo-shell")).to_have_class(re.compile("topo-ready"))
            assert (base + "/static/vendor/tabler/icons.svg", 200) in responses
            if width == 1440:
                sidebar = page.locator("#app-sidebar")
                expect(sidebar.get_by_role("link", name="Inicio", exact=True)).to_be_visible()
                box = sidebar.bounding_box()
                assert box is not None
                assert box["x"] >= 0
                assert box["width"] >= 216
            if not data["managed"]:
                expect(page.locator("#topo-empty")).to_be_visible()
                expect(page.locator("#topo-panel")).to_be_hidden()
                assert not errors, errors
                if width == 1440:
                    capture(page, "desarrollo-vacio-1440")
                context.close()
                continue

            if context_preview:
                check_context_preview(page, width, failure)
                assert not errors, errors
                context.close()
                continue

            if os.environ.get("ZTNMS_TOPO_ROLES") == "1":
                check_roles(page)
                assert not errors, errors
                context.close()
                continue

            node = element_id(page, 'node[label = "PE-RAN-LAB1"]')
            node_id = page.evaluate("(id) => testTopology.getElementById(id).data('node_id')", node)
            endpoint = f"/m/topology/panel/node/{node_id}"
            if repro:
                tap(page, node)
                expect(page.locator("#detail")).to_contain_text("PE-RAN-LAB1")
                page.get_by_role("button", name="Cerrar detalle").click()
                assert not page.evaluate("testTopology.elements(':selected').length"), (
                    "El mapa conserva la selección mientras el mensaje inicial está visible"
                )
                continue

            check_demo_links(page)
            capture(page, f"{name}-general-{width}")
            site = element_id(page, "node.site-group")
            tap(page, site)
            summary(page, "Disponibilidad guardada")
            if width == 1440:
                capture(page, f"{name}-sitio-{width}")
                atn = element_id(page, 'node[label = "CSG-ATN-LAB-TXL03"]')
                tap(page, atn)
                summary(page, "CSG-ATN-LAB-TXL03")
                capture(page, f"{name}-atn-{width}")
            page.evaluate("(url) => { window.testDelayEndpoint = url; }", endpoint)
            tap(page, node)
            summary(page, "Cargando nodo")
            page.evaluate("() => { window.testDelayEndpoint = null; window.testReleaseDetail(); }")
            summary(page, "PE-RAN-LAB1")
            assert (base + endpoint, 200) in responses
            capture(page, f"{name}-nodo-{width}")
            if width == 1440:
                capture(page, f"{name}-navegacion")

            direct = element_id(page, "edge[neighbour_id]")
            neighbour = page.evaluate(
                "(id) => testTopology.getElementById(id).data('neighbour_id')", direct
            )
            link_endpoint = f"/m/topology/panel/link/{neighbour}"
            tap(page, direct, mouse=False)
            summary(page, "LLDP guardado")
            assert (base + link_endpoint, 200) in responses
            capture(page, f"{name}-enlace-{width}")

            external = element_id(page, 'node[status = "external"]')
            page.evaluate("(url) => { window.testDelayEndpoint = url; }", endpoint)
            tap(page, node, mouse=False)
            summary(page, "Cargando nodo")
            tap(page, external, mouse=False)
            summary(page, "Vecino LLDP que no está en zt-nms")
            page.evaluate("""async () => {
                window.testDelayEndpoint = null;
                await window.testReleaseDetail();
                await new Promise(requestAnimationFrame);
            }""")
            summary(page, "Vecino LLDP que no está en zt-nms")
            tap(page, site, mouse=False)
            page.get_by_role("button", name="Contraer sitio").click()
            bundled = element_id(page, "edge.bundled")
            tap(page, bundled, mouse=False)
            summary(page, "enlaces guardados")
            expect(page.locator("#detail button").first).to_be_visible()

            failure[0] = endpoint
            menu = page.locator("#topo-picker-menu")
            menu.locator("summary").click()
            page.locator("#topo-elements").select_option(node)
            page.get_by_role("button", name="Ver detalle").click()
            summary(page, "HTTP 503")
            expect(page.get_by_role("alert").filter(has_text="HTTP 503")).to_be_visible()
            assert (base + endpoint, 503) in responses
            failure[0] = None
            tap(page, node, mouse=False)
            summary(page, "PE-RAN-LAB1")

            print("Paneles, error y carga verificados")
            page.get_by_role("button", name="Pantalla completa", exact=True).click()
            expect(page.get_by_role("button", name="Salir de pantalla completa")).to_be_visible()
            summary(page, "PE-RAN-LAB1")
            assert page.evaluate("""["cy", "topo-toolbar", "topo-context-tabs", "detail"].every(
                    id => document.fullscreenElement.contains(document.getElementById(id)))""")
            for id_, label in (
                (site, "Disponibilidad guardada"),
                (external, "Vecino LLDP"),
                (direct, "LLDP guardado"),
                (node, "PE-RAN-LAB1"),
            ):
                tap(page, id_, mouse=False)
                summary(page, label)
            tap(page, site, mouse=False)
            page.get_by_role("button", name="Contraer sitio").click()
            tap(page, element_id(page, "edge.bundled"), mouse=False)
            summary(page, "enlaces guardados")
            tap(page, site, mouse=False)
            page.get_by_role("button", name="Expandir sitio").click()
            tap(page, node, mouse=False)
            summary(page, "PE-RAN-LAB1")
            tabs = page.get_by_role("tab")
            tabs.filter(has_text="Interfaces").click()
            expect(page.get_by_role("tabpanel", name="Interfaces", exact=True)).to_be_visible()
            tabs.filter(has_text="Resumen").click()
            summary(page, "PE-RAN-LAB1")
            capture(page, f"{name}-fullscreen-{width}")
            print("Detalle en pantalla completa verificado")
            page.keyboard.press("Escape")
            expect(page.get_by_role("button", name="Pantalla completa", exact=True)).to_be_visible()
            summary(page, "PE-RAN-LAB1")
            before = responses.count((base + endpoint, 200))
            with page.expect_response(base + endpoint):
                tap(page, node, mouse=False)
            summary(page, "Identidad")
            assert responses.count((base + endpoint, 200)) == before + 1
            page.get_by_role("button", name="Cerrar detalle").click()
            expect(page.locator("#topo-context-prompt")).to_be_visible()
            assert not page.evaluate("testTopology.elements(':selected, .detail-selected').length")
            assert not errors, errors
            if width == 1440:
                check_parallel_paths(context, base, data)
            print(f"PASS {name} {width}: selección, paneles HTTP, fullscreen, Escape y navegación")
            context.close()
