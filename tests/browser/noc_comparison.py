"""Capture the same empty-inventory surfaces of both revisions in Chromium."""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

base, user, password, revision = sys.argv[1:]
paths = {
    "inicio": "/",
    "nodos": "/inventory/nodes",
    "alta": "/m/discovery/nodes/new",
    "importacion": "/m/discovery/bulk",
    "topologia": "/m/topology/",
}

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for device, options in [
        ("desktop", {"viewport": {"width": 1440, "height": 1000}}),
        ("mobile", playwright.devices["iPhone 13"]),
    ]:
        context = browser.new_context(**options)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
        page.goto(f"{base}/login")
        page.locator('input[name="username"]').fill(user)
        page.locator('input[name="password"]').fill(password)
        page.locator('button[type="submit"]').click()
        nav_toggle = page.get_by_role("button", name="Mostrar navegación")
        if nav_toggle.is_visible():
            nav_toggle.click()
        expect(page.locator("nav.nav")).to_be_visible()
        summary = page.locator(".nav-group summary").filter(has_text="Inventario")
        if device == "desktop" and revision == "after":
            summary.hover()
            expect(summary).to_have_attribute("aria-expanded", "false")
        summary.click()
        expect(summary).to_have_attribute("aria-expanded", "true")
        page.keyboard.press("Escape")
        expect(summary).to_have_attribute("aria-expanded", "false")
        close = page.get_by_role("button", name="Contraer navegación")
        if close.is_visible():
            close.click()
        page.mouse.move(1, 399)
        for name, path in paths.items():
            response = page.goto(base + path)
            assert response, name
            assert response.ok, (name, response.status)
            expect(page.locator("main h1")).to_be_visible()
            if name == "topologia":
                expect(page.locator("#topo-status")).to_contain_text("nodos")
            overflow = page.evaluate(
                "() => Math.max(0, document.body.scrollWidth - "
                "document.documentElement.clientWidth)"
            )
            page.screenshot(path=Path("/shots", f"{revision}-{device}-{name}.png"), full_page=True)
            if overflow > 1:
                print(f"OVERFLOW {revision} {device} {name}: {overflow} px", flush=True)
                assert revision == "before", (device, name, overflow)
        assert not errors, errors
        context.close()
        print(f"PASS Chromium {browser.version} {revision} {device}: 5 vistas, menú y ancho")
