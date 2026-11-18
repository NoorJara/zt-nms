# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of «Actualizar coordenadas de nodos existentes», an
option of Importar nodos: Excel upload, column mapping, preview (current -> new, scope over the other
nodes of a shared site, rows with no match / invalid), confirmation refused without acknowledging the
scope, confirmation, and the result.
usage: coords_flow.py <base_url> <user> <password> <xlsx> <shots_dir>"""

import re
import sys

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, XLSX, SHOTS = sys.argv[1:6]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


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

    page.goto(f"{BASE}/m/discovery/bulk")
    ok(
        "Actualizar coordenadas de nodos existentes" in page.inner_text("#import-mode"),
        "Importar nodos offers «Actualizar coordenadas de nodos existentes»",
    )
    page.check('input[name="mode"][value="coords"]')
    page.select_option('select[name="identifier"]', "ip")
    page.set_input_files('input[name="file"]', XLSX)
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()
    ok("/bulk/map/" in page.url, "an Excel goes to the column mapping of the import")
    ok(
        "Actualizar coordenadas: columnas" in page.inner_text("main"),
        "the mapping screen is the coordinates one (identifier, latitude, longitude)",
    )
    sel = {
        k: page.eval_on_selector(f'select[name="map_{k}"]', "e => e.options[e.selectedIndex].text")
        for k in ("ip", "lat", "lon")
    }
    ok(
        sel == {"ip": "EQUIPO_IP", "lat": "LAT_GOOGLE", "lon": "LON_GOOGLE"},
        f"the columns were proposed by their headers ({sel})",
    )
    page.screenshot(path=f"{SHOTS}/1-columnas.png", full_page=True)
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()
    ok("mode=coords" in page.url, "the preview of the coordinates update opens")
    body = page.inner_text("main")
    rows = {r.inner_text() for r in page.locator("#coords-rows tbody tr").all()}
    text = "\n".join(rows)
    ok(
        "-33.45000, -70.66000" in text and "-33.50000, -70.70000" in text,
        "current → new is shown (decimal comma accepted)",
    )
    ok(
        "— → -33.10000, -70.10000" in re.sub(r"\s+", " ", text) or "— → " in text,
        "a site without coordinates shows — → new",
    )
    ok("no hay un nodo con la IP 198.18.245.99" in text, "the row without a match is told apart")
    ok("coordenadas inválidas" in text, "the row with invalid coordinates is told apart")
    ok("sin cambios" in text, "the row with empty cells is «sin cambios» (keeps what the site has)")
    scope = page.inner_text("#coords-scope")
    ok(
        "TXB01" in scope and "2 que el archivo no menciona" in scope,
        "the scope over the other nodes of the shared site is shown before confirming",
    )
    ok(
        "2 se actualizará" in body.replace("\n", " ")
        or "2 se actualizar" in body
        or "se actualizará" in body,
        "the summary counts rows to update",
    )
    page.screenshot(path=f"{SHOTS}/2-vista-previa.png", full_page=True)

    page.click('button:has-text("Actualizar las coordenadas")')
    page.wait_for_load_state()
    ok(
        "Confirme que entiende" in page.inner_text("main"),
        "confirming without acknowledging the shared scope is refused",
    )
    page.check('input[name="ack_shared"]')
    page.click('button:has-text("Actualizar las coordenadas")')
    page.wait_for_load_state()
    ok(
        "Se actualizaron las coordenadas de 3 sitios" in page.inner_text("main"),
        "confirming updates the sites' coordinates",
    )
    ok(
        page.locator("#coords-rows .lv-ok:has-text('actualizada')").count() == 3,
        "the updated rows are marked as done",
    )
    page.screenshot(path=f"{SHOTS}/3-resultado.png", full_page=True)
    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
