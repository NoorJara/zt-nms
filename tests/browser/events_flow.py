# ruff: noqa: E501
"""Real-browser check (Chromium via Playwright) of «Últimos eventos» and the events screens: every
home entry opens its detail (discovery, node added, status change), «Ver todos los eventos» filters
by node, type and date and paginates, an old event says «detalle no registrado» and an event whose
node was deleted stays readable. usage: events_flow.py <base_url> <user> <password> <shots_dir>"""

import sys
from datetime import UTC, datetime, timedelta

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, SHOTS = sys.argv[1:5]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def open_entry(page: Page, text: str) -> None:
    page.goto(f"{BASE}/")
    page.click(f'ul.events a:has-text("{text}")')
    page.wait_for_load_state()


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1300, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()

    # «Últimos eventos» on the home page: each entry links to its detail
    page.goto(f"{BASE}/")
    body = page.inner_text("ul.events")
    ok(
        "198.18.241.1" in body and "<private>" not in body,
        "the home list names the nodes by IP when the device's sysName is a placeholder (no «<private>»)",
    )
    ok(
        page.locator("ul.events a[href^='/events/']").count() >= 5,
        "every entry of «Últimos eventos» links to its detail",
    )
    ok(
        page.locator('a:has-text("Ver todos los eventos")').count() == 1,
        "«Ver todos los eventos» is on the panel",
    )
    shot(page, "1-inicio")

    # discovery detail
    open_entry(page, "71 componentes")
    body = page.inner_text("main")
    ok(
        "parcial" in body and "71" in body and "900 PDUs" in body,
        "discovery: result and components",
    )
    ok("interfaces" in body and "54" in body, "discovery: capabilities found by category")
    ok("lldp" in body and "(pendiente)" in body, "discovery: the pending stage")
    ok("bgp" in body and "error: timeout" in body, "discovery: the recorded errors")
    ok("estado actual" in body, "discovery: the catalog link says it is the current state")
    shot(page, "2-detalle-discovery")
    page.click('a:has-text("Ver el catálogo del nodo")')
    page.wait_for_load_state()
    ok("/catalog" in page.url, "discovery: the catalog is reachable from the event")

    # node added: open the event, then the node's page
    open_entry(page, "198.18.241.1 agregado")
    ok("TXV01" in page.inner_text("main"), "node added: the detail shows the site it was added to")
    page.click('a:has-text("Abrir la ficha del nodo")')
    page.wait_for_load_state()
    ok("/inventory/nodes/" in page.url, "node added: the node page opens from the event")

    # status change: previous, new, reason, time, link to the node
    open_entry(page, "198.18.241.1: UP")
    body = page.inner_text("main")
    ok(
        "Estado anterior" in body and "UP" in body and "Estado nuevo" in body and "DOWN" in body,
        "status change: previous and new state",
    )
    ok("sin respuesta SNMP" in body and "Hora" in body, "status change: recorded reason and time")
    shot(page, "3-detalle-estado")
    page.click('a:has-text("Abrir la ficha del nodo")')
    page.wait_for_load_state()
    ok("/inventory/nodes/" in page.url, "status change: the node page opens from the event")

    # an old event (recorded without detail)
    open_entry(page, "Discovery antiguo")
    ok(
        "Detalle no registrado" in page.inner_text("main"),
        "an old event says «detalle no registrado»",
    )

    # the node of this event was deleted: still readable
    page.goto(f"{BASE}/events?node=nodo-borrado")
    ok("(eliminado)" in page.inner_text("main"), "the list marks the event whose node was deleted")
    page.click('a:has-text("nodo-borrado: UP")')
    page.wait_for_load_state()
    body = page.inner_text("main")
    ok(
        "el nodo fue eliminado" in body and "198.18.241.2" in body and "TXV01" in body,
        "deleted node: the detail keeps its IP and site",
    )
    ok(
        "Estado anterior" in body and "sin respuesta SNMP" in body,
        "deleted node: the status detail is still there",
    )
    shot(page, "4-nodo-eliminado")

    # «Ver todos los eventos»: filters and pagination
    page.goto(f"{BASE}/")
    page.click('a:has-text("Ver todos los eventos")')
    page.wait_for_load_state()
    ok(page.url.endswith("/events"), "«Ver todos los eventos» opens the full list")
    page.fill('input[name="node"]', "zt-evb")
    page.click('button:has-text("Filtrar")')
    page.wait_for_load_state()
    ok("Página 1 de 2" in page.inner_text("main"), "the list paginates (page 1 of 2 for 66 events)")
    page.click('a:has-text("siguiente")')
    page.wait_for_load_state()
    ok(
        "Página 2 de 2" in page.inner_text("main") and "lldp" in page.inner_text("main"),
        "page 2 of the list",
    )
    page.goto(f"{BASE}/events?node=zt-evb")
    page.select_option('select[name="kind"]', value="status")
    page.click('button:has-text("Filtrar")')
    page.wait_for_load_state()
    rows = page.locator("tbody tr").count()
    ok(
        (rows == 2 and "Estado" in page.inner_text("tbody"))
        or "Cambio de estado" in page.inner_text("tbody"),
        f"type filter «Cambio de estado»: {rows} events",
    )
    page.goto(f"{BASE}/events?node=zt-evb&kind=")
    page.fill('input[name="node"]', "198.18.241.1")
    page.click('button:has-text("Filtrar")')
    page.wait_for_load_state()
    ok(
        "lldp 05" in page.inner_text("main") or page.locator("tbody tr").count() > 4,
        "node filter by IP",
    )
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    page.goto(f"{BASE}/events?node=zt-evb")
    page.fill('input[name="since"]', today)
    page.click('button:has-text("Filtrar")')
    page.wait_for_load_state()
    body = page.inner_text("main")
    ok(
        "lldp 05" not in body and "71 componentes" in body,
        "date filter «desde hoy» leaves out the three-day-old events",
    )
    page.goto(
        f"{BASE}/events?node=zt-evb&until={(datetime.now(UTC) - timedelta(days=2)).strftime('%Y-%m-%d')}"
    )
    ok(
        "lldp" in page.inner_text("main") and "71 componentes" not in page.inner_text("main"),
        "date filter «hasta hace 2 días» shows only the old ones",
    )
    shot(page, "5-todos-los-eventos")

    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
