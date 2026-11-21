"""Verify independent SSH/Telnet LLDP and SNMP actions against real simulators."""

import re
import sys

from playwright.sync_api import expect, sync_playwright

base, username, password = sys.argv[1:]
with sync_playwright() as playwright:
    page = playwright.chromium.launch().new_page(viewport={"width": 1440, "height": 1000})
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(username)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    expect(page.locator("#topo-shell.topo-compact")).to_be_visible()
    expect(page.locator("#topo-status")).to_contain_text("enlaces")
    page.screenshot(path="/shots/topologia-inicio.png", full_page=True)
    expect(page.locator("#topo-filters")).to_have_count(0)
    expect(page.locator("#topo-panel")).to_have_count(0)
    forwarded = page.locator('#topo-summary a[href*="focus=n"]').first
    forwarded.focus()
    forwarded.press("Enter")
    expect(page.locator("#topo-panel")).to_be_visible()
    expect(page.get_by_role("button", name="Cerrar detalle")).to_be_focused()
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
        picker.select_option(option.get_attribute("value"))
        page.get_by_role("button", name="Ver detalle", exact=True).click()
        expect(detail.get_by_role("button", name="Actualizar vecinos LLDP")).to_be_visible()

    def neighbours() -> list[dict]:
        return page.request.get(f"{base}/api/v1/topology/lldp").json()["neighbours"]

    expect(page.locator("#topo-status")).to_contain_text("enlaces")
    interactions = []
    page.on("request", lambda request: interactions.append(request.url))
    page.locator("#topo-search").fill("CSG-ATN-LAB-TXL03")
    expect(page.locator("#topo-status")).to_contain_text("coincidencias")
    page.locator("#topo-search").fill("")
    page.get_by_text("Filtros y disposición", exact=True).click()
    isolated = page.get_by_label("Incluir nodos sin vecinos")
    isolated.check()
    isolated.uncheck()
    page.get_by_text("Filtros y disposición", exact=True).click()
    page.get_by_role("button", name="Acercar", exact=True).click()
    page.get_by_role("button", name="Ajustar mapa").click()
    page.get_by_role("button", name="Contraer navegación").click()
    expect(page.locator("nav.nav")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("nav.nav")).to_be_visible()
    assert not [url for url in interactions if "/api/v1/topology/" in url], interactions
    print("PASS mapa compartido y búsqueda, filtros, zoom y navegación sin nuevas consultas")

    geometry = page.locator("#cy").bounding_box()
    link("CSG-ATN-LAB-TXL03")
    assert page.locator("#cy").bounding_box() == geometry
    expect(page.get_by_text("Ancho del detalle", exact=True)).to_have_count(0)
    selected = page.locator("#topo-elements").input_value()
    page.get_by_role("button", name="Centrar selección").focus()
    page.keyboard.press("Enter")
    full = page.get_by_role("button", name="Pantalla completa", exact=True)
    full.click()
    expect(page.get_by_role("button", name="Salir de pantalla completa")).to_have_attribute(
        "aria-pressed", "true"
    )
    page.get_by_role("button", name="Salir de pantalla completa").click()
    expect(full).to_have_attribute("aria-pressed", "false")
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
    detail.get_by_role("button", name="Leer estado de puertos en vivo").click()
    expect(detail.get_by_role("region", name="Lecturas de puertos")).to_contain_text("up")
    assert before == neighbours(), "SNMP changed stored LLDP observations"
    detail.get_by_role("button", name="Actualizar vecinos LLDP").click()
    expect(detail).to_contain_text("SSH · puerto 22", timeout=45000)
    expect(detail).to_contain_text("TELNET · puerto 23")
    expect(detail.get_by_text("Enlace observado", exact=False)).to_have_count(2)
    assert before != neighbours(), "successful CLI did not update LLDP observations"
    expect(detail).to_contain_text("SNMP · Completa")
    page.screenshot(path="/shots/topologia-ssh-telnet-snmp.png", full_page=True)
    print("PASS SSH y Telnet efectivos en L2, puertos SNMP y marcas LLDP independientes")

    link("PE-RAN-LAB2")
    detail.get_by_role("button", name="Actualizar vecinos LLDP").click()
    expect(detail).to_contain_text("Consulta no ejecutada", timeout=45000)
    expect(detail).to_contain_text("Enlace observado")
    expect(detail).to_contain_text("Se conserva la información guardada de este extremo")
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
    detail.get_by_role("button", name="Actualizar vecinos LLDP").click()
    expect(detail).to_contain_text("Falló la consulta", timeout=45000)
    expect(detail).to_contain_text("Enlace observado")
    assert prior == [row for row in neighbours() if row["node"] == "CSG-ACSR-LAB-TXL04"]
    print("PASS autenticación Telnet rechazada conserva LLDP del extremo fallido")
