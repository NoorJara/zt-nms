"""Screenshot of the home page summary of one alarm in the isolated alarm-cycle copy.

python3 cycle_shot.py <url> <user> <password> <alarm id> <png>
"""

import sys

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, ALARM, SHOT = sys.argv[1:6]

with sync_playwright() as p:
    page = p.chromium.launch().new_page(viewport={"width": 1366, "height": 900})
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')
    page.goto(f"{BASE}/?falla={ALARM}#home-chat")
    page.wait_for_selector(f'#chat-brief[data-alert="{ALARM}"]')
    page.wait_for_timeout(700)
    page.locator("#chat-brief").screenshot(path=SHOT)
    print(page.locator("#chat-brief").inner_text())
