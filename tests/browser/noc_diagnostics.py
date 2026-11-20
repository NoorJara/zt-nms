"""Review the partial/failed import states and simulate a dropped HTMX refresh."""

from __future__ import annotations

import re
import sys

from playwright.sync_api import Route, expect, sync_playwright

base, user, password = sys.argv[1:]
draft = (
    "ip_gestion,nodo,sitio,credencial_snmp_primaria\n"
    "172.31.10.11,NOC-PARCIAL,TXP01,lab-huawei\n"
    "172.31.10.118,NOC-SIN-RESPUESTA,TXF01,lab-huawei\n"
)

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page()
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(user)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    page.get_by_text("Inventario", exact=True).click()
    page.get_by_role("link", name="Nodos", exact=True).click()
    page.get_by_role("link", name="Importar nodos", exact=True).click()
    page.locator('[name="list"]').fill(draft)
    page.get_by_role("button", name="Vista previa", exact=True).click()
    if "/map/" in page.url:
        page.get_by_role("button", name="Vista previa", exact=True).click()

    aborted: list[str] = []

    def drop_first_refresh(route: Route) -> None:
        if not aborted and route.request.headers.get("hx-request") == "true":
            aborted.append(route.request.url)
            route.abort("failed")
        else:
            route.continue_()

    page.route("**/progress", drop_first_refresh)
    page.get_by_role("button", name="Importar y descubrir", exact=True).click()
    notice = page.locator("#import-progress-notice")
    expect(notice).to_be_visible(timeout=12000)
    expect(page.locator("#import-progress progress")).to_be_visible()
    page.screenshot(path="/shots/progreso-conexion.png", full_page=True)
    expect(notice).to_be_hidden(timeout=12000)
    expect(page.locator("#import-progress")).to_contain_text(
        re.compile(r"parcial 1 · falló 1"), timeout=120000
    )
    page.screenshot(path="/shots/discovery-parcial-fallido.png", full_page=True)
    print("PASS aviso HTMX y recuperación; discovery parcial y fallido")
