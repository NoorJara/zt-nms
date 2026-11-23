"""Chromium check for the policy entries, given a URL and a file of test accounts."""

import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

base, accounts = sys.argv[1:]
password, admin, viewer = Path(accounts).read_text().splitlines()


def login(page: Page, username: str) -> None:
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(username)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    page.get_by_role("button", name="Mostrar navegación").click()
    expect(page.locator(".account .who")).to_contain_text(username)


def monitoring_menu(page: Page):
    menu = page.locator(".nav-group").filter(has=page.locator("summary", has_text="Monitoreo"))
    menu.locator("summary").click()
    return menu


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    login(page, admin)
    menu = monitoring_menu(page)
    menu.get_by_role("link", name="Cómo recolectar", exact=True).click()
    expect(page).to_have_url(f"{base}/inventory/policies")
    expect(page.get_by_role("heading", name="Cómo recolectar", exact=True)).to_be_visible()
    expect(page.get_by_text("Presupuesto de discovery", exact=True)).to_be_visible()
    page.get_by_role("link", name="Política global", exact=True).click()
    expect(page.get_by_role("heading", name="Cómo recolectar · Política global")).to_be_visible()
    page.get_by_role("link", name="Volver a Cómo recolectar").click()
    expect(page).to_have_url(f"{base}/inventory/policies")
    print("PASS administración abre y vuelve desde los ajustes de recolección")

    menu = monitoring_menu(page)
    menu.get_by_role("link", name="Qué monitorear", exact=True).click()
    expect(page).to_have_url(f"{base}/policies")
    expect(page.get_by_role("heading", name="Qué monitorear", exact=True)).to_be_visible()
    page.get_by_role("link", name="+ Nueva política").click()
    expect(page.get_by_role("heading", name="Nueva política de monitoreo")).to_be_visible()
    page.get_by_role("link", name="Cancelar").click()
    expect(page).to_have_url(f"{base}/policies")
    print("PASS administración abre la selección de monitoreo y cancela sin guardar")

    phone = browser.new_page(viewport={"width": 390, "height": 844})
    login(phone, viewer)
    menu = monitoring_menu(phone)
    expect(menu.locator('a[href="/inventory/policies"]')).to_have_count(0)
    menu.get_by_role("link", name="Qué monitorear", exact=True).click()
    expect(phone.get_by_role("heading", name="Qué monitorear", exact=True)).to_be_visible()
    expect(phone.get_by_role("link", name="+ Nueva política")).to_have_count(0)
    response = phone.goto(f"{base}/inventory/policies")
    assert response is not None
    assert response.status == 403
    print("PASS lectura a 390 px, con edición oculta y URL restringida")
