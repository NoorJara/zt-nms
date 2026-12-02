# ruff: noqa: E501
"""The alarm as a reader and as an administrator, in Chromium.
usage: <base_url> <admin_access_file> <reader_access_file> <alert_id> <shots_dir>"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, ADMIN, READER, ALERT, SHOTS = (
    sys.argv[1],
    Path(sys.argv[2]),
    Path(sys.argv[3]),
    sys.argv[4],
    Path(sys.argv[5]),
)
failed = False

with sync_playwright() as p:
    browser = p.chromium.launch()
    for role, access, sees in (("lector", READER, False), ("administrador", ADMIN, True)):
        user, password = (x.split(": ", 1)[1] for x in access.read_text().splitlines())
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        page.goto(f"{BASE}/login")
        page.fill('input[name="username"]', user)
        page.fill('input[name="password"]', password)
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: "/login" not in url)
        page.goto(f"{BASE}/m/alerting/alert/{ALERT}")
        print(f"{role}: {page.url} · {page.title()}", flush=True)
        report = page.locator("#correlacion")
        report.screenshot(path=str(SHOTS / f"informe-{role}.png"))
        page.screenshot(path=str(SHOTS / f"alarma-{role}.png"), full_page=True)
        shown = "Auditorías de las últimas 24 h" in report.inner_text()
        in_html = "acredita " in page.content()
        text = report.inner_text()
        episodes = "Episodios y registros anteriores" in text and "Un mismo episodio" in text
        print(
            f"{'PASS' if episodes else 'FAIL'} {role}: la caída vigente y la anterior se ven separadas"
        )
        node_link = page.locator('a[href^="/inventory/nodes/"]').first.get_attribute("href")
        page.goto(f"{BASE}{node_link}")
        card = page.locator("#consola")
        card.screenshot(path=str(SHOTS / f"consola-{role}.png"))
        field = card.locator('input[name="console_expected_name"]').count() == 1
        print(f"{'PASS' if field is sees else 'FAIL'} {role}: campo del nombre esperado={field}")
        failed |= not episodes or field is not sees
        good = shown is sees and in_html is sees
        failed |= not good
        print(
            f"{'PASS' if good else 'FAIL'} {role}: auditorías en pantalla={shown}, en el HTML={in_html}"
        )
        page.close()
    browser.close()
print("RESULT", "FAIL" if failed else "PASS")
sys.exit(1 if failed else 0)
