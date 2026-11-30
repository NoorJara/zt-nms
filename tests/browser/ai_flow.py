"""Real-browser check (Chromium via Playwright) of the operational assistant on desktop and mobile:
the report shows summary, evidence, impact, confidence, missing evidence, sources and safe checks;
the kinds are distinguishable without colour; a document with instructions is shown inert; nothing
overflows horizontally at phone width.
usage: ai_flow.py <base_url> <user> <password> <shots_dir> <escritorio|movil>"""

import sys

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, SHOTS, ONLY = sys.argv[1:6]
CHECKS: list[str] = []


def ok(cond: bool, what: str, page_text: str = "") -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    print(CHECKS[-1])
    if not cond:
        print(page_text)
        sys.exit(1)


def login(page: Page) -> None:
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()


def analyse(page: Page) -> None:
    page.goto(f"{BASE}/m/ai/assistant")
    page.click("#ai-advanced > summary")  # the detailed form is folded
    page.select_option('select[name="node_id"]', label="agg-demo-01 · 198.18.242.1")
    page.fill('input[name="question"]', "polienlace")
    page.fill('input[name="ospf_origin"]', "10.0.0.1")
    page.fill('input[name="ospf_target"]', "10.0.0.3")
    page.click('form.ai-form button[type="submit"]')
    page.wait_for_load_state()


with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, size in (
        ("escritorio", {"width": 1300, "height": 900}),
        ("movil", {"width": 390, "height": 844}),
    ):
        if label != ONLY:
            continue
        ctx = browser.new_context(
            viewport=size, is_mobile=label == "movil", has_touch=label == "movil"
        )
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        login(page)
        page.goto(f"{BASE}/m/ai/assistant")
        page.click("#ai-advanced > summary")  # the detailed form is folded
        ok(
            page.locator("h1:has-text('Asistente operacional')").count() == 1,
            f"[{label}] the assistant page opens",
        )
        page.screenshot(path=f"{SHOTS}/{label}-1-formulario.png", full_page=True)
        analyse(page)
        for heading in (
            "Resumen",
            "Evidencia",
            "Impacto",
            "Evidencia faltante",
            "Fuentes y citas",
            "Comprobaciones seguras",
        ):
            ok(
                page.locator(f"h2:has-text('{heading}')").count() >= 1,
                f"[{label}] section «{heading}» is present",
            )
        ok(
            "Confianza:" in page.inner_text("#confianza"),
            f"[{label}] the overall confidence is shown",
        )
        for kind in ("Hecho observado", "Dato importado", "Inferencia"):
            ok(
                page.locator(f".ai-tag:has-text('{kind}')").count() >= 1,
                f"[{label}] kind «{kind}» is labelled in text",
            )
        body = page.inner_text("main")
        ok(
            "no se declara caído" in body,
            f"[{label}] a down interface does not declare the node down",
        )
        ok(
            "alternativa de costo 10" in body,
            f"[{label}] the alternate OSPF route comes from the saved capture",
        )
        ok(
            "No usada como evidencia" in body and "contiene instrucciones" in body,
            f"[{label}] the document with instructions is inert",
        )
        ok(
            ("ransporte sin confirmar" in body or "no prueba que no haya transporte" in body)
            and "sin ruta" not in body.lower(),
            f"[{label}] transport is «sin confirmar» (or the graph merely lacks the node)",
            body,
        )
        ok(page.locator("a[href^='#ev-E']").count() >= 3, f"[{label}] claims link to their sources")
        ok(page.locator("#ev-E1").count() == 1, f"[{label}] the cited source exists")
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        ok(overflow <= 0, f"[{label}] no horizontal overflow ({overflow}px)")
        ok(not errors, f"[{label}] no JavaScript errors")
        page.screenshot(path=f"{SHOTS}/{label}-2-informe.png", full_page=True)
        ctx.close()
    browser.close()
print("\n".join(CHECKS))
