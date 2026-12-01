"""Inside the Playwright container: the «Sistema» page (and an alert) as the operator reads them,
and the status of the health API. ``python3 stall_shot.py <url> <password> <name> [alert id]``."""

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, PASSWORD, NAME = sys.argv[1:4]
ALERT = sys.argv[4] if len(sys.argv) > 4 else ""
out: dict[str, object] = {}
with sync_playwright() as p:
    browser = p.chromium.launch()
    for size, (width, height) in {"escritorio": (1440, 900), "movil": (390, 844)}.items():
        page = browser.new_context(viewport={"width": width, "height": height}).new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        page.goto(f"{BASE}/login")
        page.fill('input[name="username"]', "stall")
        page.fill('input[name="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_load_state()
        page.goto(f"{BASE}/m/selfhealth/")
        page.screenshot(path=f"/shots/{NAME}-{size}.png", full_page=True, caret="initial")
        over = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        api = page.request.get(f"{BASE}/api/v1/system/health")
        out[size] = {"overflow": over, "errors": errors, "api": api.status,
                     "api_collection": api.json()["collection"]["status"]}  # fmt: skip
        if size == "escritorio":
            out["banner"] = page.inner_text("p.banner")
            out["card"] = page.inner_text("#card-collection")
            Path(f"/shots/{NAME}-sistema.txt").write_text(f"{out['banner']}\n\n{out['card']}\n")
            if ALERT:
                page.goto(f"{BASE}/m/alerting/alert/{ALERT}")
                page.screenshot(path=f"/shots/{NAME}-alerta.png", full_page=True, caret="initial")
                out["alert"] = page.inner_text("main")
                Path(f"/shots/{NAME}-alerta.txt").write_text(str(out["alert"]))
    browser.close()
print(json.dumps(out, ensure_ascii=False))
