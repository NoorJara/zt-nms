"""ADR-102 in Chromium: a line assigned with no reference identity stays pending, and a line that
answers as another device is reported. SYNTHETIC data.
usage: <base_url> <admin_access_file> <shots_dir>"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, ACCESS, SHOTS = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
SAID = (
    "La consola respondió como C1-25-YYY. Se esperaba C1-24-XXX. "
    "Revise la asignación o el cableado de la línea 2001"
)
failed = False


def check(ok: bool, what: str) -> None:
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900})
    user, password = (x.split(": ", 1)[1] for x in ACCESS.read_text().splitlines())
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', user)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')
    page.wait_for_url(lambda url: "/login" not in url)

    # 1. an association saved with neither a name nor a sysName
    page.goto(f"{BASE}/inventory/nodes?q=198.18.101.40")
    done = page.locator('a[href^="/inventory/nodes/"]', has_text="198.18.101.40")
    if done.count():  # created by an earlier run
        page.goto(f"{BASE}{done.first.get_attribute('href')}")
    else:
        page.goto(f"{BASE}/m/discovery/nodes/new")
        page.fill('input[name="mgmt_ip"]', "198.18.101.40")
        page.fill('input[name="pop"]', "ZDLAB01")
        page.locator('select[name="cli_method"]').select_option("none")
        page.locator("#new-node-console summary").first.click()
        page.fill("#new-node-console-server", "corr-consola-telnet")
        page.fill('input[name="console_port"]', "2005")
        page.locator("#node-form button[type=submit]").first.click()
        page.wait_for_url("**/inventory/nodes/**added=1")
    pending = page.url.split("?")[0]
    section = page.locator("#consola")
    section.screenshot(path=str(SHOTS / "1-pendiente.png"))
    text = section.inner_text()
    check(
        "2005" in text and "Pendiente de verificación" in text,
        "sin nombre ni sysName: la asociación se guarda como pendiente de verificación",
    )

    # 2. what is expected on line 2001, then the diagnosis asked in the chat
    page.goto(f"{BASE}/inventory/nodes/3")
    text = page.locator("#consola-identidad").inner_text()
    check(
        "Equipo esperado en esta línea: C1-24-XXX" in text and "inventario" in text,
        "la ficha dice el equipo esperado y de dónde sale",
    )
    page.goto(f"{BASE}/m/ai/assistant?nodo=3")
    page.wait_for_timeout(1500)  # the chat script binds after the fragment arrives
    page.fill("#chat-question", "Diagnostica C1-24-XXX ahora")
    page.locator('#chat-form button[type="submit"]').first.click()
    page.locator("#chat-log", has_text="Se esperaba C1-24-XXX").wait_for(timeout=120_000)
    page.screenshot(path=str(SHOTS / "2-chat.png"), full_page=True)
    body = page.locator("main").inner_text()
    check(SAID in body, "el asistente muestra el mensaje pedido")
    check("desconocido" in body, "el estado de C1-24-XXX queda desconocido")
    page.goto(f"{BASE}/inventory/nodes/3")
    banner = page.locator("#consola-otro-equipo")
    banner.wait_for()
    page.locator("#consola").screenshot(path=str(SHOTS / "3-ficha.png"))
    text = banner.inner_text()
    check(SAID in text, "la ficha muestra el mensaje pedido")
    check(
        all(x in text for x in ("corr-consola-telnet", "2001", "UTC", "desconocido")),
        "con servidor, puerto y hora",
    )
    print(f"FICHA pendiente {pending}")
    print(f"FICHA otro equipo {BASE}/inventory/nodes/3")
    print(f"ASISTENTE {BASE}/m/ai/assistant?nodo=3")
    browser.close()
sys.exit(1 if failed else 0)
