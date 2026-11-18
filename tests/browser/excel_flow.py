# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of the Excel route against the development stack, with
the lab nodes: Inventario → Importar → cargar Excel → asignar columnas → revisar y confirmar →
escanear → elegir qué monitorear. Screenshots of every screen go to <shots_dir>.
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

    # 1. Inventario → Nodos → «Importar nodos y POPs»
    page.goto(f"{BASE}/inventory/nodes")
    page.click('a:has-text("Importar nodos y POPs")')
    page.wait_for_load_state()
    ok(
        page.url.endswith("/m/discovery/bulk"),
        "Inventario → Nodos has the «Importar nodos y POPs» entry",
    )
    html = page.content()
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

    # 2. upload the Excel (with the saved credential chosen for the batch)
    page.set_input_files('input[name="file"]', XLSX)
    page.select_option('select[name="snmp1"]', label=f"{CRED} (v2c)")
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()
    ok("/bulk/map/" in page.url, "the Excel goes to «asignar columnas»")
    html = page.content()
    ok("Hoja" in html and "3 filas" in html, "the screen reads the sheet: 3 rows")
    ok(selected(page, "ip") == "EQUIPO_IP", "EQUIPO_IP → IP de gestión")
    ok(selected(page, "nombre") == "EQUIPO_NOMBRE", "EQUIPO_NOMBRE → hostname")
    ok(selected(page, "modelo") == "EQUIPO_MPU", "EQUIPO_MPU → modelo")
    ok(selected(page, "region") == "EQUIPO_REGION", "EQUIPO_REGION → región")
    ok(selected(page, "pop") == "EQUIPO_POP", "EQUIPO_POP → POP")
    ok(
        'name="policy_id"' not in html
        and 'name="use_base"' not in html
        and "Qué se puede monitorear" not in html,
        "«asignar columnas»: no policy and no «Qué monitorear» table",
    )
    ok(
        page.locator('details.adv:has-text("Más columnas")').count() == 1,
        "the secondary columns are folded under «Más columnas»",
    )
    ok(
        page.evaluate(
            "() => document.querySelector('select[name=snmp1]').selectedOptions[0].textContent"
        ).startswith(CRED),
        "the credential chosen on the first screen arrives preselected",
    )
    shot(page, "2-asignar-columnas")

    # the operator can correct an assignment: drop the region, then restore it
    page.select_option('select[name="map_region"]', value="")
    ok(
        selected(page, "region") == "(no importar)",
        "an assignment can be corrected before confirming",
    )
    page.select_option('select[name="map_region"]', label="EQUIPO_REGION")
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()

    # 3. revisar y confirmar: simple preview, one clear button
    html = page.content()
    ok(
        "TXX01" in html and "TXX02" in html and html.count("se agregará") == 3,
        "preview: 3 rows «se agregará» with their POPs",
    )
    ok(
        "Qué se puede monitorear" not in html and 'name="use_base"' not in html,
        "preview: no monitoring selection",
    )
    ok(
        "built-in method" not in html and "a actualizar: 0" in page.inner_text("body"),
        "preview: the counts read «a actualizar: 0» (no template artefact)",
    )
    ok(
        page.evaluate("() => !document.querySelector('details.adv').open"),
        "preview: thresholds and sample check are folded away (optional)",
    )
    ok(
        page.locator('button:has-text("Importar y descubrir")').count() == 1,
        "preview: «Importar y descubrir» is the primary action",
    )
    shot(page, "3-vista-previa")
    page.click('button:has-text("Importar y descubrir")')
    page.wait_for_load_state()

    # 4. escanear: the progress screen follows the job; «Elegir qué monitorear» is visible
    ok("/progress" in page.url, "confirming goes to the progress screen")
    ok(
        page.locator('a:has-text("Elegir qué monitorear")').count() == 1,
        "«Elegir qué monitorear» is visible on the progress screen",
    )
    shot(page, "4a-progreso")
    deadline = time.time() + 240
    while time.time() < deadline:
        txt = page.inner_text("#import-progress")
        if "Terminada" in txt and "Resultado:" in txt and re.search(r"completo\s*\d", txt):
            m = re.search(r"completo (\d+) · parcial (\d+) · falló (\d+)", txt)
            if m and int(m.group(1)) + int(m.group(2)) + int(m.group(3)) == 3:
                break
        time.sleep(4)
        page.reload()
    txt = page.inner_text("#import-progress")
    ok(
        "Terminada" in txt and "3 nodos creados" in txt,
        f"the import finished with 3 nodes created ({txt[:80]!r})",
    )
    shot(page, "4b-progreso-terminado")

    # 5. the catalog is saved and NOTHING was activated by the scan
    page.goto(f"{BASE}/m/discovery/bulk/{page.url.split('/bulk/')[1].split('/')[0]}/results")
    html = page.content()
    m = re.search(r'<span class="tile-n">(\d+)</span><span class="tile-l">esperando', html)
    ok(
        m is not None and int(m.group(1)) == 0,
        "«Verificar el resultado»: 0 ítems activos after the scan (nothing was activated)",
    )
    shot(page, "5-verificar-antes")

    # 6. Elegir qué monitorear: by capability, on what was observed (no new scan)
    page.click('a:has-text("Elegir qué monitorear")')
    page.wait_for_load_state()
    html = page.content()
    ok(
        "Elegir qué monitorear" in page.inner_text("h1"),
        "the selection screen opens from the batch result",
    )
    ok(
        "catálogo que ya guardó el discovery" in html
        and "no vuelve a consultar los equipos" in html,
        "it says it works on the saved catalog, no new scan",
    )
    for section in ("Salud", "Interfaces"):
        ok(section in html, f"section «{section}» is there")
    ok(
        "Encontrada" in html and "No observada" in html and "Pendiente" in html,
        "columns Encontrada / No observada / Pendiente",
    )
    ok(
        page.locator('select[name="policy"]').count() == 1,
        "a saved policy can be applied over the observed data",
    )
    shot(page, "6a-elegir")
    page.check('input[name="cap_base__uptime"]')
    page.click('button:has-text("Ver qué se activaría")')
    page.wait_for_load_state()
    html = page.content()
    m = re.search(
        r"se activarían <strong>(\d+)</strong> ítems en <strong>(\d+)</strong> nodos", html
    )
    ok(
        m is not None and int(m.group(1)) > 0,
        f"the plan says how many items and nodes would be activated ({m.group(0) if m else ''})",
    )
    shot(page, "6b-plan")
    page.click('button:has-text("Confirmar y activar")')
    page.wait_for_load_state()
    ok("ítems activados" in page.content(), "confirming activates the chosen items")
    shot(page, "6c-activado")
    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
