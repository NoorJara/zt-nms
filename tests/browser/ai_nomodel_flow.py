"""Real-browser check (Chromium via Playwright) of the assistant when the model is NOT usable.
``unconfigured``: the selector offers the model disabled and says why. ``unreachable``: the model is
configured but does not answer; choosing it still gives an answer, from the rules, that says the
model was not used. Both must look normal (no error page) and not overflow.
usage: ai_nomodel_flow.py <base_url> <user> <password> <shots_dir> <escritorio|movil> <case>"""

import sys

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, VIEW, CASE = sys.argv[1:7]
SIZE = {"escritorio": (1440, 900), "movil": (390, 844)}[VIEW]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + f"[{VIEW}/{CASE}] {what}")
    print(CHECKS[-1])
    if not cond:
        sys.exit(1)


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": SIZE[0], "height": SIZE[1]})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()
    page.goto(f"{BASE}/m/ai/assistant")
    page.click("#ai-advanced > summary")  # the detailed form is folded
    agent = page.locator('select[name="mode"] option[value="agent"]')
    if CASE == "unconfigured":
        ok(agent.get_attribute("disabled") is not None, "the model option is disabled")
        ok("(no configurado)" in agent.inner_text(), "the option says it is not configured")
        ok("no está configurado" in page.inner_text("#ai-mode-hint"), "the form explains it")
    else:
        ok(
            agent.get_attribute("disabled") is None,
            "the model option is offered (it is configured)",
        )
        page.select_option('select[name="node_id"]', label="agg-demo-01 · 198.18.242.1")
        page.fill('input[name="question"]', "¿Cómo está este nodo?")
        page.select_option("#ai-mode", "agent")
        page.click("#ai-submit", no_wait_after=True)
        page.wait_for_selector("#resumen", timeout=60000)
        page.wait_for_load_state()
        body = page.inner_text("main")
        ok("Motor: rules" in body, "the answer says the rules answered")
        ok("Se respondió con reglas sin modelo" in body, "and says the model was not used")
        ok("el modelo no responde" in body, "and why")
        ok(page.locator(".ai-claim").count() >= 1, "the rules' answer still has evidence")
        ok("Traceback" not in body and "Internal Server Error" not in body, "no error page")
        ok(page.locator("#ai-mode").input_value() == "agent", "the choice stays on the form")
    over = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    ok(over <= 0, f"no horizontal overflow ({over}px)")
    ok(not errors, f"no JavaScript errors ({errors})")
    page.screenshot(path=f"{SHOTS}/sinmodelo-{CASE}-{VIEW}.png", full_page=True)
    browser.close()
print(f"BROWSER OK: {len(CHECKS)} checks")
