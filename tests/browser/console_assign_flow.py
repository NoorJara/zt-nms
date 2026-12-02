"""ADR-100 in Chromium: a node added with its console, a sheet, a conflict and the same sheet again.
SYNTHETIC data. usage: <base_url> <admin_access_file> <shots_dir>"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, ACCESS, SHOTS = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
SERVER = "demo-alta-telnet"  # registered here; points to the console simulator
NODE_IP = "198.18.100.24"
HEADER = "ip_gestion,nodo,servidor_consola,puerto_linea,credencial_safe,nombre_prompt"
SHEET = [HEADER, f"172.31.10.11,,{SERVER},2002,,", ",zd-hub,corr-consola-telnet,2101,corr-equipo,",
         "172.31.10.17,,172.31.10.120,22002,,"]  # fmt: skip
CONFLICT = [HEADER, f"172.31.10.19,,{SERVER},2001,,", "172.31.10.20,,corr-consola-telnet,2102,,",
            ",zd-agg1,corr-consola-telnet,2102,,", "198.18.100.99,,corr-consola-telnet,2103,,",
            "172.31.10.18,,no-existe,2104,,"]  # fmt: skip
failed = False


def check(ok: bool, what: str) -> None:
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)


def upload(page, name: str, rows: list[str], shot: str) -> str:
    sheet = SHOTS / name
    sheet.write_text("\n".join(rows) + "\n")
    page.goto(f"{BASE}/m/discovery/bulk?mode=update")
    page.set_input_files('input[type="file"]', str(sheet))
    page.get_by_role("button", name="Siguiente: asignar columnas").click()
    page.wait_for_url("**/bulk/map/**")
    page.get_by_role("button", name="Vista previa de los cambios").click()
    page.locator("#update-console").wait_for()
    page.screenshot(path=str(SHOTS / f"{shot}.png"), full_page=True)
    return page.locator("#update-console").inner_text()


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900})
    user, password = (x.split(": ", 1)[1] for x in ACCESS.read_text().splitlines())
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', user)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')
    page.wait_for_url(lambda url: "/login" not in url)

    page.goto(f"{BASE}/m/cli/consoles")
    if SERVER not in page.content():
        form = page.locator('form[action="/m/cli/consoles"]')
        form.locator('input[name="name"]').fill(SERVER)
        form.locator('input[name="host"]').fill("172.31.10.140")
        form.locator('select[name="method"]').select_option("telnet")
        form.locator('button[type="submit"]').click()
        page.wait_for_load_state()

    page.goto(f"{BASE}/m/discovery/nodes/new")
    page.fill('input[name="mgmt_ip"]', NODE_IP)
    page.fill('input[name="pop"]', "ZDLAB01")
    page.locator('select[name="cli_method"]').select_option("none")
    page.locator("#new-node-console summary").click()
    page.fill("#new-node-console-server", SERVER)
    page.locator("#new-node-console-preview", has_text="protocolo telnet").wait_for()
    check(True, "el alta muestra dirección y protocolo del servidor elegido")
    page.fill('input[name="console_port"]', "2001")
    page.locator('select[name="console_credential_id"]').select_option(label="corr-equipo")
    page.fill('input[name="console_expected_name"]', "C1-24-XXX")
    page.locator("details.advanced", has=page.locator('input[name="display_name"]')).last.evaluate(
        "e => e.open = true"
    )
    page.fill('input[name="display_name"]', "C1-24-XXX-ALTA")
    page.screenshot(path=str(SHOTS / "1-alta-formulario.png"), full_page=True)
    page.locator("#node-form button[type=submit]").first.click()
    page.wait_for_url("**/inventory/nodes/**added=1")
    node = page.url.split("?")[0]
    card = page.locator("#consola")
    card.screenshot(path=str(SHOTS / "2-alta-ficha.png"))
    text = card.inner_text()
    check(
        SERVER in page.content()
        and card.locator('input[name="console_port"]').input_value() == "2001",
        "la ficha guarda servidor y línea 2001",
    )
    check("Pendiente de credencial SAFE" not in text, "la ficha del alta tiene credencial SAFE")
    print("NODE", node)

    first = upload(page, "consolas-demo.csv", SHEET, "3-planilla-vista-previa")
    check(
        first.count("Asignación nueva") == 3 and "Pendiente de credencial SAFE" in first,
        "planilla: tres asignaciones nuevas, con pendientes de credencial",
    )
    page.get_by_role("button", name="Aplicar los").click()
    page.wait_for_load_state("networkidle")
    page.screenshot(path=str(SHOTS / "4-planilla-aplicada.png"), full_page=True)

    bad = upload(page, "consolas-conflicto.csv", CONFLICT, "5-conflictos")
    for word in (
        "ya está asignada a",
        "la piden varios nodos",
        "no hay un nodo con la IP",
        "servidor de consolas desconocido",
    ):
        check(word in bad, f"conflicto/desconocido marcado: {word}")
    check(
        page.get_by_role("button", name="Aplicar los").count() == 0,
        "no hay nada que aplicar en la carga con conflictos",
    )

    again = upload(page, "consolas-demo.csv", SHEET, "6-segunda-importacion")
    check(
        again.count("Sin cambios") == 3 and "Asignación nueva" not in again,
        "segunda importación del mismo archivo: tres «Sin cambios»",
    )

    page.goto(f"{BASE}/inventory/nodes/1")
    page.locator("#consola").screenshot(path=str(SHOTS / "7-ficha-planilla.png"))
    check(
        "Pendiente de credencial SAFE" in page.locator("#consola").inner_text(),
        "ficha de la planilla: «Pendiente de credencial SAFE»",
    )
    browser.close()
print("RESULT", "FAIL" if failed else "PASS")
sys.exit(1 if failed else 0)
