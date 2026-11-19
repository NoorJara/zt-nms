"""Chromium check on a test database seeded with 52 Bulk lab nodes in site QABULK."""

import sys

from playwright.sync_api import Page, expect, sync_playwright

base, user, password = sys.argv[1:]


def choose_port(page: Page, port: str) -> None:
    page.locator('[name="cli_port"]').fill(port)
    page.get_by_role("button", name="Vista previa").click()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    context = browser.new_context()
    page = context.new_page()
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(user)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    page.locator("summary").get_by_text("Inventario", exact=True).click()
    page.get_by_role("link", name="Credenciales", exact=True).click()
    page.get_by_role("link", name="Asignar a nodos").click()

    page.locator('form[method="get"] [name="site"]').fill("QABULK")
    page.locator('form[method="get"] [name="q"]').fill("Bulk lab")
    page.get_by_role("button", name="Filtrar").click()
    expect(page.locator("#access-table tbody tr")).to_have_count(50)
    expect(page.get_by_text("Todos los resultados del filtro (52)")).to_be_visible()
    page.get_by_role("checkbox", name="Seleccionar esta página").check()
    expect(page.locator("#access-selected")).to_have_text("50 seleccionados")
    page.get_by_role("checkbox", name="Seleccionar Bulk lab 02", exact=True).uncheck()
    expect(page.locator("#access-selected")).to_have_text("49 seleccionados")
    choose_port(page, "2323")
    expect(page.locator("#access-review-table tbody tr")).to_have_count(49)
    expect(page.get_by_text("22 → 2323", exact=False).first).to_be_visible()
    page.get_by_role("button", name="Cancelar").click()
    expect(page.locator("#access-selected")).to_have_text("49 seleccionados")
    expect(page.locator('form[method="get"] [name="site"]')).to_have_value("QABULK")
    expect(page.locator('form[method="get"] [name="q"]')).to_have_value("Bulk lab")
    expect(page.locator('[name="cli_port"]')).to_have_value("2323")
    expect(page.get_by_text("ssh:22").first).to_be_visible()
    print("PASS filtros, selección de página y parcial, vista previa y cancelación")

    page.get_by_role("link", name="Siguiente").click()
    expect(page.locator("#access-table tbody tr")).to_have_count(2)
    expect(page.locator('form[method="get"] [name="q"]')).to_have_value("Bulk lab")
    page.get_by_role("radio", name="Todos los resultados del filtro (52)").check()
    choose_port(page, "2323")
    expect(page.locator("#access-review-table tbody tr")).to_have_count(52)
    expect(page.get_by_text("Todos los resultados del filtro · 52 nodo(s)")).to_be_visible()
    page.get_by_role("button", name="Cancelar").click()
    expect(page.get_by_role("radio", name="Todos los resultados del filtro (52)")).to_be_checked()
    expect(page.locator("#access-selected")).to_have_text("0 seleccionados")
    page.get_by_role("button", name="Vista previa").click()
    expect(page.locator("#access-review-table tbody tr")).to_have_count(52)

    competitor = context.new_page()
    competitor.goto(f"{base}/m/cli/access?site=QABULK&q=Bulk+lab+01")
    competitor.get_by_role("checkbox", name="Seleccionar Bulk lab 01", exact=True).check()
    choose_port(competitor, "2424")
    competitor.get_by_role("button", name="Confirmar asignación").click()
    expect(competitor.get_by_role("status")).to_have_text(
        "1 aplicados · 0 sin cambios · 0 fallidos"
    )

    page.get_by_role("button", name="Confirmar asignación").click()
    expect(page.get_by_role("status")).to_have_text("51 aplicados · 0 sin cambios · 1 fallidos")
    failed = page.locator("#access-review-table tbody tr").filter(has_text="Fallido")
    expect(failed).to_contain_text("Bulk lab 01")
    expect(failed).to_contain_text("El acceso cambió desde la vista previa.")
    page.get_by_role("button", name="Reintentar fallidos (1)").click()
    expect(page.locator("#access-review-table tbody tr")).to_have_count(1)
    expect(page.get_by_text("2424 → 2323", exact=False).first).to_be_visible()
    page.get_by_role("button", name="Confirmar asignación").click()
    expect(page.get_by_role("status")).to_have_text("1 aplicados · 0 sin cambios · 0 fallidos")
    page.get_by_role("link", name="Volver a la selección").click()
    expect(page.locator("#access-table tbody tr")).to_have_count(2)
    expect(page.get_by_text("ssh:2323").first).to_be_visible()
    print("PASS alcance completo, conflicto, confirmación y reintento exclusivo")
