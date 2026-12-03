"""ADR-103 in Chromium, with data of ONE run. SYNTHETIC data.
usage: <save|diagnose> <base_url> <admin_access_file> <shots_dir> <run>"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PHASE, BASE, ACCESS, SHOTS, RUN = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5]  # noqa: E501  # fmt: skip
NET = f"198.18.{int(RUN) // 250 % 100 + 150}"
HOST = int(RUN) % 200 + 10
ALTA, IMPORT, DIAG = f"zt-alta-{RUN}", f"zt-imp-{RUN}", f"zt-diag-{RUN}"
LONG = f"L{RUN}" + "x" * 244
SITE = "ZDLAB01"


def ip(n: int) -> str:
    return f"{NET}.{(HOST + n) % 250 + 1}"


NEW = [
    "ip_gestion,sitio,nodo,servidor_consola,puerto_linea,protocolo_consola,credencial_safe",
    f"{ip(1)},{SITE},OK-{RUN},{DIAG},2002,telnet,corr-equipo",
    f"{ip(2)},{SITE},BIEN-{RUN},{DIAG},2001,telnet,corr-equipo",
    f"{ip(3)},{SITE},{LONG}A,{DIAG},2005,telnet,corr-equipo",
    f"{ip(4)},{SITE},SIN-{RUN},,,,",
    f"{ip(5)},{SITE},NUEVO-{RUN},{IMPORT},2102,telnet,",
]
UPDATE = [
    "ip_gestion,nodo,servidor_consola,puerto_linea,credencial_safe",
    f"{ip(4)},,{IMPORT},2103,corr-equipo",
]
failed = False


def check(ok: bool, what: str) -> None:
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)


def shot(page, name: str, selector: str = "") -> None:
    if selector:
        page.locator(selector).screenshot(path=str(SHOTS / f"{name}.png"))
    else:
        page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def sheet(page, url: str, name: str, rows: list[str]) -> None:
    path = SHOTS / name
    path.write_text("\n".join(rows) + "\n")
    page.goto(f"{BASE}{url}")
    page.set_input_files('input[type="file"]', str(path))


def node_id(page, name: str) -> str:
    page.goto(f"{BASE}/inventory/nodes?q={name[:60]}")
    href = page.locator('a[href^="/inventory/nodes/"]', has_text=name[:30]).first
    return str(href.get_attribute("href")).split("?")[0].rsplit("/", 1)[1]


def ficha(page, nid: str, label: str) -> str:
    page.goto(f"{BASE}/inventory/nodes/{nid}")
    shot(page, label, "#consola")
    print(f"ENLACE {label} {BASE}/inventory/nodes/{nid}#consola")
    return page.locator("#consola").inner_text()


def update_preview(page, label: str) -> str:
    sheet(page, "/m/discovery/bulk?mode=update", "actualizacion.csv", UPDATE)
    page.get_by_role("button", name="Siguiente: asignar columnas").click()
    page.wait_for_url("**/bulk/map/**")
    page.get_by_role("button", name="Vista previa de los cambios").click()
    page.locator("#update-console").wait_for()
    shot(page, label)
    return page.locator("#update-console").inner_text()


def ask(page, question: str) -> str:
    before = page.locator(".chat-turn").count()
    page.fill("#chat-question", question)
    page.click("#chat-send")
    for _ in range(600):
        if page.locator(".chat-turn").count() > before and page.locator("#chat-send").is_enabled():
            break
        page.wait_for_timeout(200)
    page.wait_for_timeout(500)
    return page.locator(".chat-turn").last.inner_text()


def assistant(page, nid: str) -> None:
    page.goto(f"{BASE}/m/ai/assistant?nodo={nid}")
    page.wait_for_timeout(1500)  # the chat script binds after the fragment arrives
    page.click("#chat-reset")
    page.select_option("#chat-mode", "rules")


def diagnose(page, nid: str, name: str, label: str) -> str:
    assistant(page, nid)
    text = ask(page, f"Diagnostica {name} ahora")
    shot(page, f"{label}-chat")
    return text + "\n" + ficha(page, nid, f"{label}-ficha")


def save(page) -> None:
    # 1. by hand, with a console server typed for the first time, by Telnet
    page.goto(f"{BASE}/m/discovery/nodes/new")
    page.fill('input[name="mgmt_ip"]', ip(6))
    page.fill('input[name="pop"]', SITE)
    page.locator('select[name="cli_method"]').select_option("none")
    page.locator("#new-node-console summary").first.click()
    page.fill("#new-node-console-server", ALTA)
    page.locator("#new-node-console-protocol").select_option("telnet")
    page.fill('input[name="console_port"]', "2101")
    page.locator("details.advanced", has=page.locator('input[name="display_name"]')).last.evaluate(
        "e => e.open = true"
    )
    page.fill('input[name="display_name"]', f"ALTA-{RUN}")
    shot(page, "1-alta-formulario")
    page.locator("#node-form button[type=submit]").first.click()
    page.wait_for_url("**/inventory/nodes/**added=1")
    text = ficha(page, page.url.split("?")[0].rsplit("/", 1)[1], "1-alta-ficha")
    check(ALTA in text and "2101" in text and "telnet" in text, "alta manual con servidor nuevo")

    # 2. an import that creates a server, with and without console
    sheet(page, "/m/discovery/bulk", "importacion.csv", NEW)
    page.get_by_role("button", name="Vista previa").click()
    page.locator("#import-console").wait_for()
    shot(page, "2-importacion-vista-previa")
    preview = page.locator("#import-console").inner_text()
    check("sin consola" in preview and IMPORT in preview, "vista previa con y sin consola")
    page.get_by_role("button", name="Solo crear los nodos").click()
    page.wait_for_url("**/progress")
    for _ in range(40):
        page.wait_for_timeout(2000)
        page.reload()
        if "5 nodos creados" in page.inner_text("body"):
            break
    shot(page, "2-importacion-terminada")
    check("5 nodos creados" in page.inner_text("body"), "importados los cinco nodos")
    check(IMPORT in ficha(page, node_id(page, f"NUEVO-{RUN}"), "2-importado"), "servidor creado")
    check(
        "sin línea asignada" in ficha(page, node_id(page, f"SIN-{RUN}"), "2-importado-sin"),
        "importado sin consola",
    )

    # 3. an existing node by sheet, and the same sheet again
    first = update_preview(page, "3-actualizacion")
    check("Asignación nueva" in first, "actualización: asignación nueva")
    page.get_by_role("button", name="Aplicar los").click()
    page.wait_for_load_state("networkidle")
    again = update_preview(page, "3-repetida")
    check("Sin cambios" in again and "Asignación nueva" not in again, "repetida: «Sin cambios»")

    page.goto(f"{BASE}/m/cli/consoles")
    shot(page, "4-consolas-safe", "#console-names")
    print(f"ENLACE consolas {BASE}/m/cli/consoles#console-names")


def run_diagnoses(page) -> None:
    ok_id = node_id(page, f"OK-{RUN}")
    text = diagnose(page, ok_id, f"OK-{RUN}", "5-linea-correcta")
    check("respondió como" not in text and "consola" in text.lower(), "línea correcta")

    wrong = node_id(page, f"BIEN-{RUN}")
    said = (
        f"La consola respondió como OTRO-{RUN}. Se esperaba BIEN-{RUN}. "
        "Revise la asignación o el cableado de la línea 2001"
    )
    # the device of line 2001 is another one: reported, and its state stays unknown
    text = diagnose(page, wrong, f"BIEN-{RUN}", "6-otro-equipo")
    check(said in text and "desconocido" in text, "línea conectada a otro equipo")

    # recovery: the operator renames the expected device to the one cabled on another line
    page.goto(f"{BASE}/inventory/nodes/{wrong}")
    page.locator("#consola details").evaluate_all("d => d.forEach(e => e.open = true)")
    page.fill('input[name="console_expected_name"]', f"MAL-{RUN}")
    page.get_by_role("button", name="Guardar nombre").click()
    page.wait_for_load_state("networkidle")
    page.locator("#consola details").evaluate_all("d => d.forEach(e => e.open = true)")
    page.locator('#consola input[name="console_port"]').last.fill("2004")
    page.get_by_role("button", name="Guardar consola").click()
    page.wait_for_load_state("networkidle")
    text = ficha(page, wrong, "7-reasignada")
    check("pendiente de verificación" in text.lower(), "línea nueva: pendiente de verificación")
    text = diagnose(page, wrong, f"BIEN-{RUN}", "8-recuperada")
    check(
        page.locator("#consola-otro-equipo").count() == 0
        and page.locator("#consola-pendiente").count() == 0,
        "recuperación: la línea queda verificada y sin aviso",
    )

    long_id = node_id(page, LONG)
    text = diagnose(page, long_id, f"{LONG}A", "9-nombres-largos")
    check(
        f"{LONG}A" in text and f"{LONG}B" in text and "carácter 254" in text,
        "dos nombres de 254 caracteres: se conservan enteros y se dice dónde difieren",
    )

    # the assistant: free questions, context and citations, no ready-made block
    assistant(page, ok_id)
    check(
        page.locator("#chat-examples").count() == 0
        and "Preguntas listas" not in page.inner_text("main"),
        "sin «Preguntas listas»",
    )
    ask(page, "¿Qué fallas tiene este equipo?")
    ask(page, "¿y las resueltas?")
    check(
        page.locator(".chat-turn").count() == 2 and f"OK-{RUN}" in page.inner_text("#chat-scope"),
        "pregunta libre y seguimiento conservan el contexto",
    )
    shot(page, "10-asistente")
    page.goto(f"{BASE}/m/ai/assistant")
    page.wait_for_timeout(1500)
    page.click("#chat-reset")
    page.select_option("#chat-mode", "rules")
    ask(page, "¿Qué fallas hay ahora?")
    refs = page.locator(".chat-turn details", has_text="Referencias").first
    refs.evaluate("d => d.open = true")
    cites = refs.locator("a[href]").count()
    check(cites > 0, f"respuesta con citas ({cites})")
    shot(page, "11-citas")
    print(f"ENLACE asistente {BASE}/m/ai/assistant?nodo={ok_id}")


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900})
    user, password = (x.split(": ", 1)[1] for x in ACCESS.read_text().splitlines())
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', user)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')
    page.wait_for_url(lambda url: "/login" not in url)
    (save if PHASE == "save" else run_diagnoses)(page)
    browser.close()
print("RESULT", PHASE, "FAIL" if failed else "PASS")
sys.exit(1 if failed else 0)
