"""ADR-101 in Chromium: the existing conflict resolved by hand, a node added with a new console
server, an import with and without console, and an update by sheet. SYNTHETIC data.
usage: <base_url> <admin_access_file> <shots_dir> <new_server_address>"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, ACCESS, SHOTS, SERVER = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
NEW = ["ip_gestion,sitio,nodo,servidor_consola,puerto_linea,protocolo_consola,credencial_safe",
       f"198.18.101.31,ZDLAB01,DEMO-IMPORT-CON,{SERVER},2002,telnet,",
       "198.18.101.32,ZDLAB01,DEMO-IMPORT-SIN,,,,"]  # fmt: skip
UPDATE = ["ip_gestion,nodo,servidor_consola,puerto_linea,credencial_safe,nombre_prompt",
          f"172.31.10.19,,{SERVER},2003,corr-equipo,"]  # fmt: skip
failed = False


def check(ok: bool, what: str) -> None:
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)


def sheet(page, url: str, name: str, rows: list[str]) -> None:
    path = SHOTS / name
    path.write_text("\n".join(rows) + "\n")
    page.goto(f"{BASE}{url}")
    page.set_input_files('input[type="file"]', str(path))


def update_preview(page, shot: str) -> str:
    sheet(page, "/m/discovery/bulk?mode=update", "actualizacion.csv", UPDATE)
    page.get_by_role("button", name="Siguiente: asignar columnas").click()
    page.wait_for_url("**/bulk/map/**")
    page.get_by_role("button", name="Vista previa de los cambios").click()
    page.locator("#update-console").wait_for()
    page.screenshot(path=str(SHOTS / f"{shot}.png"), full_page=True)
    return page.locator("#update-console").inner_text()


def ficha(page, node_id: str, shot: str) -> str:
    page.goto(f"{BASE}/inventory/nodes/{node_id}")
    page.locator("#consola").screenshot(path=str(SHOTS / f"{shot}.png"))
    print(f"FICHA {shot} {BASE}/inventory/nodes/{node_id}")
    return page.locator("#consola").inner_text()


def node_id(page, name: str) -> str:
    page.goto(f"{BASE}/inventory/nodes?q={name}")
    href = page.locator('a[href^="/inventory/nodes/"]', has_text=name).first.get_attribute("href")
    return str(href).split("?")[0].rsplit("/", 1)[1]


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900})
    user, password = (x.split(": ", 1)[1] for x in ACCESS.read_text().splitlines())
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', user)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')
    page.wait_for_url(lambda url: "/login" not in url)

    # 0. the conflict the previous demo left: identified, then resolved by a person
    page.goto(f"{BASE}/m/cli/consoles")
    page.screenshot(path=str(SHOTS / "0a-conflicto-servidores.png"), full_page=True)
    block = page.locator("#console-conflicts")
    check(
        block.count() == 1 and "C1-24-XXX-ALTA" in block.inner_text(),
        "el conflicto existente se identifica en «Consolas SAFE»",
    )
    block.get_by_role("link", name="C1-24-XXX-ALTA").click()
    page.locator("#consola-conflicto").wait_for()
    page.locator("#consola").screenshot(path=str(SHOTS / "0b-conflicto-ficha.png"))
    page.get_by_role("button", name="Quitar la línea de este nodo").click()
    page.wait_for_load_state("networkidle")
    check(
        page.locator("#consola-conflicto").count() == 0, "resuelto al quitar la línea en la ficha"
    )
    page.goto(f"{BASE}/m/cli/consoles")
    check(page.locator("#console-conflicts").count() == 0, "ya no quedan líneas duplicadas")

    # 1. a node by hand, with a console server typed for the first time
    page.goto(f"{BASE}/m/discovery/nodes/new")
    page.fill('input[name="mgmt_ip"]', "198.18.101.30")
    page.fill('input[name="pop"]', "ZDLAB01")
    page.locator('select[name="cli_method"]').select_option("none")
    page.locator("#new-node-console summary").first.click()
    page.fill("#new-node-console-server", SERVER)
    page.locator("#new-node-console-preview", has_text="Servidor nuevo").wait_for()
    page.fill('input[name="console_port"]', "2001")
    page.locator("details.advanced", has=page.locator('input[name="display_name"]')).last.evaluate(
        "e => e.open = true"
    )
    page.fill('input[name="display_name"]', "DEMO-ALTA-MANUAL")
    page.screenshot(path=str(SHOTS / "1a-alta-formulario.png"), full_page=True)
    page.locator("#node-form button[type=submit]").first.click()
    page.wait_for_url("**/inventory/nodes/**added=1")
    manual = page.url.split("?")[0].rsplit("/", 1)[1]
    text = ficha(page, manual, "1b-ficha-alta")
    check(
        f"{SERVER}:2001" in text and "telnet" in text and "Pendiente de credencial SAFE" in text,
        "alta manual: servidor nuevo, Telnet, 2001, pendiente de credencial",
    )

    # 2. import: one new node with console and one without
    sheet(page, "/m/discovery/bulk", "importacion.csv", NEW)
    page.get_by_role("button", name="Vista previa").click()
    page.locator("#import-console").wait_for()
    page.screenshot(path=str(SHOTS / "2a-importacion-vista-previa.png"), full_page=True)
    preview = page.locator("#import-console").inner_text()
    check(
        "se reutiliza" in preview
        and "sin consola" in preview
        and "Pendiente de credencial SAFE" in preview,
        "vista previa: reutiliza el servidor, una fila sin consola, credencial pendiente",
    )
    page.get_by_role("button", name="Solo crear los nodos").click()
    page.wait_for_url("**/progress")
    for _ in range(30):
        page.wait_for_timeout(2000)
        page.reload()
        if "2 nodos creados" in page.inner_text("body"):
            break
    page.screenshot(path=str(SHOTS / "2b-importacion-terminada.png"), full_page=True)
    with_console = node_id(page, "DEMO-IMPORT-CON")
    without = node_id(page, "DEMO-IMPORT-SIN")
    check(
        f"{SERVER}:2002" in ficha(page, with_console, "2c-ficha-importado-con"),
        "importado con consola: la ficha la muestra",
    )
    check(
        "sin línea asignada" in ficha(page, without, "2d-ficha-importado-sin"),
        "importado sin consola: sin línea",
    )

    # 3. an existing node, by sheet; then the same sheet again
    first = update_preview(page, "3a-actualizacion-vista-previa")
    check("Asignación nueva" in first, "actualización: asignación nueva")
    page.get_by_role("button", name="Aplicar los").click()
    page.wait_for_load_state("networkidle")
    zd = node_id(page, "zd-y")
    check(
        f"{SERVER}:2003" in ficha(page, zd, "3b-ficha-actualizado"),
        "actualizado: la ficha muestra la línea",
    )
    again = update_preview(page, "3c-repetida")
    check(
        "Sin cambios" in again and "Asignación nueva" not in again, "misma planilla: «Sin cambios»"
    )
    browser.close()
print("RESULT", "FAIL" if failed else "PASS")
sys.exit(1 if failed else 0)
