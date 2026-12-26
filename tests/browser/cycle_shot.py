"""Screenshots of one alarm in the isolated alarm-cycle copy: the home summary, the alarm page and
the home activity, in Spanish (``<prefix>.png``) and in English (``<prefix>-en.png``). Prints what
the Spanish ones say as one JSON line.

    python3 cycle_shot.py <url> <user> <password> <alarm id> <png prefix>
"""

import json
import sys

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, ALARM, SHOT = sys.argv[1:6]


def shoot(browser, lang: str, suffix: str) -> dict[str, str]:  # type: ignore[no-untyped-def]
    context = browser.new_context(viewport={"width": 1366, "height": 900})
    context.add_cookies([{"name": "ztnms_lang", "value": lang, "url": BASE}])
    page = context.new_page()
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')
    page.goto(f"{BASE}/?falla={ALARM}#home-chat")
    page.wait_for_selector(f'#chat-brief[data-alert="{ALARM}"]')
    page.wait_for_timeout(700)
    page.locator("#chat-brief").screenshot(path=f"{SHOT}{suffix}.png")
    said = {"home": page.locator("#chat-brief").inner_text()}
    page.goto(f"{BASE}/m/alerting/alert/{ALARM}")
    page.locator("section.card").first.screenshot(path=f"{SHOT}{suffix}-ficha.png")
    said["record"] = page.locator("section.card").first.inner_text()
    page.goto(f"{BASE}/?ver=actividad")
    page.wait_for_selector("tr[data-activity]")
    table = page.locator("table", has=page.locator("tr[data-activity]")).first
    table.screenshot(path=f"{SHOT}{suffix}-actividad.png")
    said["activity"] = table.inner_text()
    context.close()
    return said


with sync_playwright() as p:
    browser = p.chromium.launch()
    spanish = shoot(browser, "es", "")
    shoot(browser, "en", "-en")
    print(json.dumps(spanish, ensure_ascii=False))
