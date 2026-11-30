"""Chromium against a DEPLOYED instance (no fixtures of its own): a case with evidence, a case with
insufficient data and, when asked, a document with instructions shown inert.
usage: ai_live_flow.py <base_url> <user> <password> <shots_dir> <tag> <viewport> <with_doc 0|1>"""

import sys

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, SHOTS, TAG, VIEW, WITH_DOC = sys.argv[1:8]
SIZES = {"escritorio": (1440, 900), "movil": (390, 844)}
FAILED = False


def ok(cond: bool, what: str) -> None:
    global FAILED
    print(("PASS " if cond else "FAIL ") + f"[{TAG} {VIEW}] {what}")
    FAILED = FAILED or not cond


def submit(page: Page, node: str | None, question: str) -> str:
    page.goto(f"{BASE}/m/ai/assistant")
    page.click("#ai-advanced > summary")  # the detailed form is folded
    if node:
        page.select_option('select[name="node_id"]', value=node)
    page.fill('input[name="question"]', question)
    page.click('form.ai-form button[type="submit"]')
    page.wait_for_load_state()
    return page.inner_text("main")


def common(page: Page, case: str, body: str) -> None:
    for heading in ("Resumen", "Evidencia", "Impacto", "Evidencia faltante", "Fuentes y citas"):
        ok(page.locator(f"h2:has-text('{heading}')").count() >= 1, f"{case}: section «{heading}»")
    over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    ok(over <= 0, f"{case}: no horizontal overflow ({over}px)")
    ok(PASSWORD not in body and "hunter2" not in body, f"{case}: no secret in the page")
    page.screenshot(path=f"{SHOTS}/{TAG}-{VIEW}-{case}.png", full_page=True)


with sync_playwright() as p:
    browser = p.chromium.launch()
    w, h = SIZES[VIEW]
    ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=VIEW == "movil")
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('form[action="/login"] button[type="submit"], main button[type="submit"]')
    page.wait_for_load_state()
    page.goto(f"{BASE}/m/ai/assistant")
    page.click("#ai-advanced > summary")  # the detailed form is folded
    ok(
        page.locator("h1:has-text('Asistente operacional')").count() == 1,
        "page opens from the menu route",
    )
    menu_link = page.locator("a[href='/m/ai/assistant']").count()
    ok(menu_link >= 1, "navigation lists «Asistente operacional»")
    options = page.eval_on_selector_all(
        'select[name="node_id"] option', "els => els.map(e => [e.value, e.textContent])"
    )
    nodes = [v for v, label in options if v and "808" not in label]
    if WITH_DOC == "1":
        nodes = [v for v, label in options if "198.18.242.1" in label]
    if nodes:
        body = submit(page, nodes[0], "polienlace" if WITH_DOC == "1" else "")
        common(page, "evidencia", body)
        ok(
            "Confianza:" in body and "Hecho observado" in body,
            "evidencia: observed facts with confidence",
        )
        ok(
            "ransporte sin confirmar" in body or "no prueba que no haya transporte" in body,
            "evidencia: transport is unconfirmed, never «sin ruta»",
        )
        ok("sin ruta" not in body.lower(), "evidencia: no «sin ruta»")
        if WITH_DOC == "1":
            ok(
                "No usada como evidencia" in body and "contienen instrucciones" in body,
                "documento: instructions are inert, not evidence",
            )
            page.screenshot(path=f"{SHOTS}/{TAG}-{VIEW}-documento-inerte.png", full_page=True)
    else:
        ok(False, "the instance has no node to analyse")
    body = submit(page, None, "zzqxjwnada")
    common(page, "insuficiente", body)
    ok("Datos insuficientes" in body, "insuficiente: declared as insufficient data")
    ok(not errors, "no JavaScript errors")
    browser.close()
sys.exit(1 if FAILED else 0)
