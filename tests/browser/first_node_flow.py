"""Chromium walk of the first node of a site against the development stack and ONE lab node:
import a CSV row, discover, choose what to monitor and see the first sample. It only creates its
own node and site and removes nothing (no cleanup of other data).

    python3 first_node_flow.py <url> <user> <password> <shots dir> <node ip> <site> <credential>
"""

import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, IP, SITE, CREDENTIAL = sys.argv[1:8]
FAILED: list[str] = []


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)
        sys.exit(1)


def go(page, action) -> None:  # type: ignore[no-untyped-def]
    with page.expect_navigation():
        action()


def until(page, condition, seconds: float = 240) -> bool:  # type: ignore[no-untyped-def]
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        page.wait_for_timeout(5000)
        page.reload()
    return False


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    page = chromium.new_page(viewport={"width": 1440, "height": 1000})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    go(page, lambda: page.click('button[type="submit"]'))

    page.goto(f"{BASE}/inventory/nodes")
    go(page, lambda: page.click('a:has-text("Importar nodos")'))
    csv = Path(SHOTS) / "ensayo.csv"
    csv.write_text(f"ip_gestion,sitio,nodo,credencial_snmp_primaria\n{IP},{SITE},,{CREDENTIAL}\n")
    page.set_input_files('input[name="file"]', str(csv))
    go(page, lambda: page.click('button:has-text("Vista previa")'))
    if "/bulk/map/" in page.url:
        go(page, lambda: page.click('button:has-text("Vista previa")'))
    ok("se agregará" in page.inner_text("body"), "import preview: the row will be added")
    go(page, lambda: page.click('button:has-text("Importar y descubrir")'))
    batch = page.url.split("/bulk/")[1].split("/")[0]

    def finished() -> bool:
        return "Terminada" in page.inner_text("#import-progress")

    ok(until(page, finished), "discovery finished")
    summary = " ".join(page.inner_text("#import-progress").split())
    print(summary[:300], flush=True)
    ok("completo 1" in summary or "parcial 1" in summary, "the node was discovered")
    go(page, lambda: page.click('a:has-text("Elegir qué monitorear")'))
    page.check('input[name="cap_base__uptime"]')
    go(page, lambda: page.click('button:has-text("Ver qué se activaría")'))
    plan = re.search(r"se activarían (\d+) ítems en (\d+) nodos", page.inner_text("body"))
    ok(plan is not None and int(plan.group(1)) > 0, plan.group(0) if plan else "no plan")
    go(page, lambda: page.click('button:has-text("Confirmar y activar")'))
    ok("ítems activados" in page.inner_text("body"), "items activated")
    page.goto(f"{BASE}/m/discovery/bulk/{batch}/results")

    def measuring() -> bool:
        found = re.search(
            r'<span class="tile-n">(\d+)</span><span class="tile-l">midiendo', page.content()
        )
        return bool(found and int(found.group(1)) > 0)

    ok(until(page, measuring), "first valid sample («midiendo»)")
    page.screenshot(path=f"{SHOTS}/primer-nodo-muestra.png", full_page=True)
    ok(not problems, f"no JavaScript errors {problems[:3]}")
    chromium.close()
print(f"{len(FAILED)} failures")
