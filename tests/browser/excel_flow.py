# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of the whole node route against the development stack,
with the lab nodes: Inventario → Nodos → Importar nodos → cargar Excel → asignar columnas → vista
previa (sitio del archivo / por nomenclatura / corregido) → confirmar → descubrir → elegir qué
monitorear en masa → verificar muestras → filtrar por sitio → cambiar de sitio en masa (el sitio que
queda vacío se quita solo) → borrar nodos (sus sitios vacíos se quitan). Screenshots of every
screen go to <shots_dir>.
usage: excel_flow.py <base_url> <user> <password> <credential_name> <xlsx> <shots_dir>"""

import re
import sys
import time

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, CRED, XLSX, SHOTS = sys.argv[1:7]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def selected(page: Page, target: str) -> str:
    return page.evaluate(
        "(t) => { const s = document.querySelector(`select[name=map_${t}]`); return s && s.selectedOptions[0] ? s.selectedOptions[0].textContent : ''; }",
        target,
    )


def current_step(page: Page) -> str:
    return page.locator('.batch-steps [aria-current="step"]').inner_text()


def node_rows(page: Page) -> int:
    return page.locator(".node-pick").count()


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()

    # 1. Inventario → Nodos → «Importar nodos» (no independent POP administration in the menu)
    page.goto(f"{BASE}/inventory/nodes")
    ok(page.locator('nav a[href="/inventory/pops"]').count() == 0, "the menu has no «POPs» entry")
    page.click('a:has-text("Importar nodos")')
    page.wait_for_load_state()
    ok(page.url.endswith("/m/discovery/bulk"), "Inventario → Nodos has the «Importar nodos» entry")
    html = page.content()
    ok("Solo POPs" not in html and 'value="pops"' not in html, "no «Solo POPs planificados» mode")
    ok(
        'name="policy_id"' not in html and 'name="use_base"' not in html,
        "step 1 (cargar): no monitoring selection",
    )
    page.click("details.adv summary")
    adv = page.inner_text("details.adv")
    ok(
        "Qué monitorear" not in adv and "política" not in adv.lower(),
        "«Avanzado» has no monitoring selection either",
    )
    shot(page, "1-cargar")

    ok(current_step(page) == "Importar", "import: the current step is visible from the menu")
    # 2. upload the Excel (with the saved credential chosen for the batch)
    page.set_input_files('input[name="file"]', XLSX)
    page.select_option('select[name="snmp1"]', label=f"{CRED} (v2c)")
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()
    ok("/bulk/map/" in page.url, "the Excel goes to «asignar columnas»")
    html = page.content()
    ok("3 filas" in html, "the screen reads the sheet: 3 rows")
    ok(selected(page, "ip") == "EQUIPO_IP", "EQUIPO_IP → IP de gestión")
    ok(selected(page, "nombre") == "EQUIPO_NOMBRE", "EQUIPO_NOMBRE → hostname")
    ok(selected(page, "modelo") == "EQUIPO_MPU", "EQUIPO_MPU → modelo")
    ok(selected(page, "region") == "EQUIPO_REGION", "EQUIPO_REGION → región")
    ok(selected(page, "pop") == "EQUIPO_POP", "EQUIPO_POP → sitio")
    ok(selected(page, "vendor") == "VENDOR", "VENDOR → vendor")
    ok(
        "Sitio (nemónico)" in html and "obtenerlo del nombre del nodo" in html,
        "the screen speaks of «sitio» and of the nomenclature rules",
    )
    ok(
        'name="policy_id"' not in html
        and 'name="use_base"' not in html
        and "Qué se puede monitorear" not in html,
        "«asignar columnas»: no policy and no «Qué monitorear» table",
    )
    ok('name="mode" value="pops"' not in html, "no «solo POPs» option on the mapping screen")
    ok(current_step(page) == "Importar", "column mapping remains in the import step")
    shot(page, "2-asignar-columnas")
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()

    # 3. revisar y confirmar: the site of every row, where it came from, and a way to correct it
    html = page.content()
    body = page.inner_text("body")
    ok("del archivo" in body, "row 1: the site comes from the file")
    ok("por nomenclatura" in body and "ZL508" in body, "row 2: the nomenclature rule gives ZL508")
    ok(
        "sin sitio" in body and "1 fila(s) no tienen sitio" in body,
        "row 3: no site, and the screen says so",
    )
    ok("built-in method" not in html, "preview: no template artefact in the counts")
    ok(current_step(page) == "Importar", "the preview remains in the import step")
    shot(page, "3a-vista-previa-sin-sitio")
    page.fill('input[aria-label="Sitio de la línea 4"]', "txx02")
    page.click('form:has(input[aria-label="Sitio de la línea 4"]) >> button:has-text("Corregir")')
    page.wait_for_load_state()
    body = page.inner_text("body")
    ok(
        "corregido" in body and "no tienen sitio" not in body,
        "row 3 corrected in the preview to TXX02: nothing left without a site",
    )
    ok(body.count("se agregará") == 3, "preview: 3 rows «se agregará»")
    ok(
        page.evaluate("() => !document.querySelector('details.adv').open"),
        "preview: thresholds and sample check are folded away (optional)",
    )
    shot(page, "3b-vista-previa")
    page.click('button:has-text("Importar y descubrir")')
    page.wait_for_load_state()

    # 4. descubrir: the progress screen follows the job; «Elegir qué monitorear» is visible
    ok("/progress" in page.url, "confirming goes to the progress screen")
    ok(current_step(page) in ("Importar", "Descubrir"), "progress shows the actual job phase")
    batch = page.url.split("/bulk/")[1].split("/")[0]
    deadline = time.time() + 240
    while time.time() < deadline:
        txt = page.inner_text("#import-progress")
        m = re.search(r"completo (\d+) · parcial (\d+) · falló (\d+)", txt)
        if "Terminada" in txt and m and int(m.group(1)) + int(m.group(2)) + int(m.group(3)) == 3:
            break
        time.sleep(4)
        page.reload()
    txt = page.inner_text("#import-progress")
    ok(
        "Terminada" in txt and "3 nodos creados" in txt,
        f"the import finished with 3 nodes created ({txt[:60]!r})",
    )
    ok(current_step(page) == "Descubrir", "finished discovery keeps the current step visible")
    ok(
        page.locator('#import-progress a[href$="/review"]').count() == 1,
        "discovery offers the next action for a batch with nodes",
    )
    shot(page, "4-progreso-terminado")

    # the nodes landed in the sites the preview showed (list filtered by site)
    for code, expected in (("TXX01", 1), ("ZL508", 1), ("TXX02", 1)):
        page.goto(f"{BASE}/inventory/nodes?pop={code}")
        ok(node_rows(page) == expected, f"Nodos filtered by sitio {code}: {expected} node")
    page.goto(f"{BASE}/inventory/nodes?q=ZL508")
    ok(node_rows(page) == 1, "the search «ZL508» finds the node by its site too")
    ok("sitio" in page.inner_text("table thead").lower(), "the node list has a «Sitio» column")
    shot(page, "5-nodos-por-sitio")

    # 5. nothing was activated by the scan; then «elegir qué monitorear» on what was observed
    page.goto(f"{BASE}/m/discovery/bulk/{batch}/results")
    m = re.search(
        r'<span class="tile-n">(\d+)</span><span class="tile-l">esperando', page.content()
    )
    ok(
        m is not None and int(m.group(1)) == 0,
        "«Verificar el resultado»: 0 active items after the scan",
    )
    page.goto(f"{BASE}/m/discovery/bulk/{batch}/progress")
    page.click('a:has-text("Elegir qué monitorear")')
    page.wait_for_load_state()
    html = page.content()
    ok(
        "catálogo que ya guardó el discovery" in html
        and "no vuelve a consultar los equipos" in html,
        "the selection screen works on the saved catalog, no new scan",
    )
    ok(
        "Encontrada" in html
        and "No observada" in html
        and "Pendiente" in html
        and page.locator('select[name="policy"]').count() == 1,
        "columns Encontrada / No observada / Pendiente and a saved policy",
    )
    ok(current_step(page) == "Elegir qué monitorear", "review shows the current step")
    shot(page, "6a-elegir")
    page.check('input[name="cap_base__uptime"]')
    page.click('button:has-text("Ver qué se activaría")')
    page.wait_for_load_state()
    m = re.search(
        r"se activarían <strong>(\d+)</strong> ítems en <strong>(\d+)</strong> nodos",
        page.content(),
    )
    ok(
        m is not None and int(m.group(1)) > 0,
        f"the plan says how many items and nodes would be activated ({m.group(0) if m else ''})",
    )
    page.click('button:has-text("Confirmar y activar")')
    page.wait_for_load_state()
    ok("ítems activados" in page.content(), "confirming activates the chosen items")
    ok(
        "/results" in page.url and current_step(page) == "Verificar muestras",
        "activation goes directly to the samples step",
    )
    shot(page, "6b-activado")

    # 6. verificar muestras: the poller reads the activated items; the first valid samples show up
    page.goto(f"{BASE}/m/discovery/bulk/{batch}/results")
    deadline = time.time() + 240
    measuring = 0
    while time.time() < deadline:
        m = re.search(
            r'<span class="tile-n">(\d+)</span><span class="tile-l">midiendo', page.content()
        )
        measuring = int(m.group(1)) if m else 0
        if measuring > 0:
            break
        time.sleep(8)
        page.reload()
    ok(
        measuring > 0,
        f"verify: {measuring} item(s) already «midiendo» (first valid samples from the lab)",
    )
    shot(page, "7-verificar-muestras")
    page.set_viewport_size({"width": 390, "height": 844})
    ok(
        current_step(page) == "Verificar muestras"
        and page.locator(".batch-steps").evaluate("(list) => list.scrollWidth <= list.clientWidth"),
        "the step list fits on a narrow screen",
    )
    page.set_viewport_size({"width": 1400, "height": 1000})

    # 7. the site is a node datum: change it for several nodes at once; the emptied site goes on its own
    page.goto(f"{BASE}/inventory/nodes?pop=ZL508")
    page.click("#node-pick-all")
    page.fill('input[name="nemonico"]', "txx01")
    page.click('button:has-text("Cambiar de sitio los seleccionados")')
    page.wait_for_load_state()
    body = page.inner_text("body")
    ok(
        "TXX01" in body
        and "Sitios que quedarían sin nodos (1)" in body
        and "ZL508" in body
        and "se quitará" in body,
        "the confirmation says ZL508 would be left empty and removed on its own",
    )
    shot(page, "8a-cambiar-sitio")
    page.click('button:has-text("Cambiar de sitio")')
    page.wait_for_load_state()
    body = page.inner_text("body")
    ok(
        "pasaron al sitio TXX01" in body and "Sitios quitados por quedar vacíos (1)" in body,
        "result: moved, and the emptied ZL508 was removed (no second cleanup)",
    )
    page.goto(f"{BASE}/inventory/nodes?pop=TXX01")
    ok(node_rows(page) == 2, "TXX01 now has 2 nodes")
    page.goto(f"{BASE}/inventory/pops?q=ZL508")
    ok("No hay sitios" in page.inner_text("body"), "the site ZL508 no longer exists")

    # 8. delete the nodes: their (now empty) sites are offered, ticked, and go with them
    page.goto(f"{BASE}/inventory/nodes?q=172.31.10.")
    page.click("#node-pick-all")
    page.click('button:has-text("Borrar los seleccionados")')
    page.wait_for_load_state()
    body = page.inner_text("body")
    ok(
        "Borrar 3 nodos" in body and "Sitios que quedarían sin nodos (2)" in body,
        "deleting the 3 nodes offers the 2 sites they leave empty",
    )
    ok(
        page.is_checked('input[name="also_pops"]'),
        "«Eliminar también los sitios que queden vacíos» is ticked by default",
    )
    shot(page, "9a-borrar")
    page.click('button:has-text("Borrar")')
    page.wait_for_load_state()
    body = page.inner_text("body")
    ok("3" in body and "Sitios borrados (2)" in body, "result: the nodes and their 2 sites deleted")
    page.goto(f"{BASE}/inventory/pops?q=TXX")
    ok("No hay sitios" in page.inner_text("body"), "no leftover sites to clean afterwards")

    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
