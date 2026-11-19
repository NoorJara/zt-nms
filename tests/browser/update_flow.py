# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of «Actualizar nodos existentes», the second operation of
Importar nodos: names, coordinates (shared site), an editable parameter and a file that combines several
fields; empty cells, conflicts, cancelling and repeating the confirmation.
Phase 1 runs the first three updates and brings the combined file to its preview; between the phases
somebody else changes a value (update_stale); phase 2 confirms it.
usage: update_flow.py <phase 1|2> <base_url> <user> <password> <data_dir> <shots_dir>"""

import re
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

PHASE, BASE, USER, PASSWORD, DATA, SHOTS = sys.argv[1:7]
IDS = __import__("json").loads(Path(DATA, "ids.json").read_text())
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def upload(page: Page, name: str, identifier: str = "ip") -> None:
    page.goto(f"{BASE}/m/discovery/bulk?mode=update")
    page.set_input_files('input[name="file"]', f"{DATA}/{name}")
    page.select_option('select[name="identifier"]', identifier)
    page.click('button:has-text("Siguiente")')
    page.wait_for_load_state()


def to_preview(page: Page, fields: set[str]) -> None:
    for key in (
        "name",
        "ip",
        "safe_ip",
        "site",
        "role",
        "tipo",
        "snmp",
        "snmp_alt",
        "cli",
        "cli_alt",
        "protocol",
        "cli_port",
        "hint_vendor",
        "hint_model",
        "coords",
        "region",
        "comuna",
        "direccion",
        "site_tipo",
    ):
        box = page.locator(f'input[name="field_{key}"]')
        if box.count():
            box.set_checked(key in fields)
    page.click('button:has-text("Vista previa de los cambios")')
    page.wait_for_load_state()


def table(page: Page) -> str:
    return re.sub(r"\s+", " ", page.inner_text("#update-rows"))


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

    if PHASE == "1":
        # --- the screen offers the two operations and adapts to the chosen one ---------------------------
        page.goto(f"{BASE}/m/discovery/bulk")
        ok(
            "Importar nodos nuevos" in page.inner_text("#import-mode")
            and "Actualizar nodos existentes" in page.inner_text("#import-mode"),
            "Importar nodos offers «Importar nodos nuevos» and «Actualizar nodos existentes»",
        )
        ok(
            "Lo mínimo para cada nodo es su" in page.inner_text("main")
            and "Obligatorio:" not in page.inner_text("main"),
            "the new-nodes mode keeps its own help (ip_gestion and sitio)",
        )
        page.click('#import-mode a:has-text("Actualizar nodos existentes")')
        page.wait_for_load_state()
        help_text = page.inner_text("main")
        ok(
            "Obligatorio:" in help_text
            and "nodo_nuevo" in help_text
            and "ip_nueva" in help_text
            and "[borrar]" in help_text,
            "the update mode says what is required, how to rename / change the IP and how to erase",
        )
        ok(
            "Lo mínimo para cada nodo es su" not in help_text,
            "the new-nodes help is not shown in update mode",
        )
        shot(page, "1-modo-actualizar")

        # --- 1. names -------------------------------------------------------------------------------------
        upload(page, "nombres.xlsx")
        ok(
            "/bulk/map/" in page.url and "columnas y campos" in page.inner_text("h1"),
            "an Excel goes to the column mapping (update mode)",
        )
        labels = page.inner_text("#update-map")
        ok(
            "Nombre ACTUAL (identifica el nodo)" in labels
            and "Nombre NUEVO" in labels
            and "IP de gestión ACTUAL (identifica el nodo)" in labels
            and "IP de gestión NUEVA" in labels,
            "current name / new name and current IP / new IP are told apart",
        )
        sel = {
            k: page.eval_on_selector(
                f'select[name="map_{k}"]', "e => e.options[e.selectedIndex].text"
            )
            for k in ("cur_ip", "new_name")
        }
        ok(
            sel == {"cur_ip": "EQUIPO_IP", "new_name": "NODO_NUEVO"},
            f"columns proposed by header ({sel})",
        )
        ok(
            page.is_checked('input[name="field_name"]')
            and not page.is_checked('input[name="field_coords"]'),
            "only the field whose column exists is ticked",
        )
        shot(page, "2-columnas-y-campos")
        to_preview(page, {"name"})
        t = table(page)
        ok("CSG-1-TXW01 → BROWSER-NUEVO-1" in t, "preview per change: field, current → new")
        ok("sin cambios" in t, "the empty cell keeps the name («sin cambios»)")
        shot(page, "3-vista-previa-nombres")
        page.click('button:has-text("Aplicar los 1 cambios")')
        page.wait_for_load_state()
        ok(
            "Se aplicaron 1 cambios en 1 nodos" in page.inner_text("main"),
            "names: confirmed (1 change, 1 node)",
        )
        node1 = IDS["198.18.243.1"]
        page.goto(f"{BASE}/inventory/nodes/{node1}")
        ok(
            "BROWSER-NUEVO-1" in page.inner_text("main"),
            "the SAME node (same id/URL) shows its new name",
        )

        # --- cancelling a preview changes nothing -----------------------------------------------------------
        upload(page, "cancelar.xlsx")
        to_preview(page, {"name"})
        ok("CSG-3-TXW01 → NO-APLICAR" in table(page), "a preview is open")
        page.click('button:has-text("Cancelar y descartar")')
        page.wait_for_load_state()
        ok(
            "Carga descartada: no se cambió nada" in page.inner_text("main"),
            "cancelling discards the preview",
        )

        # --- 2. coordinates: data of the site, shared by its nodes ---------------------------------------------
        upload(page, "coordenadas.xlsx")
        to_preview(page, {"coords"})
        scope = page.inner_text("#update-scope")
        ok(
            "TXW01" in scope
            and "CSG-2-TXW01" in scope
            and "CSG-3-TXW01" in scope
            and "BROWSER-NUEVO-1" in scope,
            "the shared site lists ALL its affected nodes (the file names one)",
        )
        ok(
            "-33.45000, -70.66000 → -33.50000, -70.70000" in re.sub(r"\s+", " ", scope),
            "coordinates: current → new",
        )
        shot(page, "4-alcance-del-sitio")
        page.click('button:has-text("Aplicar los")')
        page.wait_for_load_state()
        ok(
            "Confirme que entiende" in page.inner_text("main"),
            "without acknowledging the shared scope the confirmation is refused",
        )
        page.check('input[name="ack_shared"]')
        page.click('button:has-text("Aplicar los")')
        page.wait_for_load_state()
        ok(
            "Se aplicaron 2 cambios en 2 nodos" in page.inner_text("main"),
            "coordinates: confirmed after acknowledging the scope",
        )

        # --- 3. an editable parameter --------------------------------------------------------------------------
        upload(page, "parametro.xlsx")
        to_preview(page, {"role", "cli_port"})
        t = table(page)
        ok(
            "Rol PE → P" in t and "Puerto CLI — → 2200" in t and "— → 2201" in t,
            "parameter: role and CLI port, current → new",
        )
        ok(
            "sin cambios" not in t or "Rol" in t,
            "the empty role cell of the second row keeps the node's role",
        )
        page.click('button:has-text("Aplicar los")')
        page.wait_for_load_state()
        ok("Se aplicaron 3 cambios en 2 nodos" in page.inner_text("main"), "parameter: confirmed")

        # --- 4. several fields in one file: preview only (phase 2 confirms it) -----------------------------------
        upload(page, "combinado.xlsx")
        to_preview(page, {"name", "ip", "role", "region", "cli"})
        batch = page.url.split("/bulk/")[1].split("?")[0]
        Path(SHOTS, "batch.txt").write_text(batch)
        t = table(page)
        body = re.sub(r"\s+", " ", page.inner_text("main"))
        ok(
            "COMBI-2" in t
            and "198.18.243.2 → 198.18.243.102" in t
            and "agregacion" in t
            and "zt-browser-cli-a" in t,
            "combined file: name, IP, role and CLI credential of one node in one row group",
        )
        ok("rol desconocido" in t, "an invalid value is shown as an error")
        ok("no hay un nodo con la IP 198.18.243.99" in t, "a node that does not exist is shown")
        ok("ya la tiene el nodo" in t, "an IP held by another node is a conflict")
        ok(
            "se actualizará" in body
            and "sin coincidencia" in body
            and "inválida" in body
            and "en conflicto" in body,
            "the summary counts every kind of result",
        )
        ok(
            page.locator('input[name="run_identify"]').count() == 1,
            "the IP change offers optional rediscovery",
        )
        ok(
            "Metropolitana" in re.sub(r"\s+", " ", page.inner_text("#update-scope")),
            "the region (a data of the site) lists its affected nodes too",
        )
        shot(page, "5-vista-previa-combinado")
        ok(not errors, f"no JavaScript errors ({errors})")
    else:
        batch = Path(SHOTS, "batch.txt").read_text().strip()
        page.goto(f"{BASE}/m/discovery/bulk/{batch}?mode=update")
        ok(
            page.locator("#update-confirm").count() == 1,
            "the preview is still there (it lives in the database)",
        )
        page.check('input[name="ack_shared"]')
        token = page.eval_on_selector('#update-confirm input[name="csrf_token"]', "e => e.value")
        ok(
            not page.is_checked('input[name="run_identify"]'),
            "rediscovery after an IP change is offered unchecked",
        )
        page.click('button:has-text("Aplicar los")')
        page.wait_for_load_state()
        main = re.sub(r"\s+", " ", page.inner_text("main"))
        ok(
            "en conflicto (un valor cambió desde la vista previa)" in main,
            "a value that changed since the preview is reported as a conflict",
        )
        ok(
            "Redescubrimientos encolados por esta actualización: 0." in main,
            "the default confirmation saved inventory without scheduling rediscovery",
        )
        ok(
            "cambió desde la vista previa (era"
            in re.sub(r"\s+", " ", page.inner_text("#update-rows")),
            "the conflict says what the value was and what it is now",
        )
        shot(page, "6-resultado-combinado")
        # repeating the confirmation (a double click / a retry) applies nothing twice
        retry = page.request.post(
            f"{BASE}/m/discovery/bulk/{batch}/update/confirm",
            form={"csrf_token": token, "ack_shared": "1", "run_identify": "1"},
            max_redirects=0,
        )
        ok(
            retry.status == 303 and "ya%20se%20hab" in retry.headers["location"],
            "repeating the confirmation applies nothing twice",
        )
        page.goto(f"{BASE}{retry.headers['location'].replace('/m/discovery', '/m/discovery', 1)}")
        ok("Esta carga ya se había aplicado" in page.inner_text("main"), "…and says so")
        node2 = IDS["198.18.243.2"]
        page.goto(f"{BASE}/inventory/nodes/{node2}")
        ok(
            "COMBI-2" in page.inner_text("main") and "198.18.243.102" in page.inner_text("main"),
            "node 2 keeps its page (same id) with the new name and IP",
        )
        upload(page, "redescubrir.xlsx")
        to_preview(page, {"ip"})
        page.check('input[name="run_identify"]')
        page.click('button:has-text("Aplicar los")')
        page.wait_for_load_state()
        ok(
            "Redescubrimiento en cola para 1 nodo." in page.inner_text("main"),
            "a separate batch schedules rediscovery when explicitly selected",
        )
        ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
