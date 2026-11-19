"""Chromium smoke test. Usage: credential_flow.py <url> <admin> <password>."""

import sys
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

base, user, password = sys.argv[1:]
suffix = uuid4().hex[:8]
snmp_name = f"browser-snmp-{suffix}"
cli_name = f"browser-cli-{suffix}"

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(user)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    page.locator("summary").get_by_text("Inventario", exact=True).click()
    page.get_by_role("link", name="Credenciales", exact=True).click()
    tabs = page.get_by_role("navigation", name="Credenciales")
    expect(tabs.get_by_role("link", name="SNMP")).to_have_attribute("aria-current", "page")
    expect(page.get_by_text("nodo → sitio → perfil por defecto", exact=True)).to_be_visible()
    tabs.get_by_role("link", name="SSH/Telnet").click()
    expect(tabs.get_by_role("link", name="SSH/Telnet")).to_have_attribute("aria-current", "page")
    expect(page.get_by_text("nodo → sitio → por defecto", exact=True)).to_be_visible()
    tabs.get_by_role("link", name="Asignar a nodos").click()
    expect(tabs.get_by_role("link", name="Asignar a nodos")).to_have_attribute(
        "aria-current", "page"
    )
    print("PASS navegación de Credenciales")

    page.goto(f"{base}/m/discovery/nodes/new")
    expect(page.get_by_label("Sitio (nemónico; escriba para buscar)")).to_be_visible()
    ip = page.locator('[name="mgmt_ip"]')
    ip.fill("198.18.250.53")
    primary = page.locator(
        "[data-credential-picker]", has=page.locator('[name="snmp_credential_id"]')
    )
    primary.get_by_role("button", name="+ Nueva credencial").click()
    dialog = page.get_by_role("dialog")
    dialog.locator('[name="name"]').fill(snmp_name)
    dialog.get_by_role("button", name="Guardar perfil").click()
    expect(dialog.get_by_role("status")).not_to_have_text("Guardando…")
    expect(dialog).to_be_visible()
    dialog.locator('[name="community"]').fill("test-community")
    dialog.get_by_role("button", name="Guardar perfil").click()
    expect(dialog).to_have_count(0)
    expect(ip).to_have_value("198.18.250.53")
    expect(primary.locator("option:checked")).to_have_text(f"{snmp_name} (v2c)")
    expect(page.locator('[name="snmp_credential_alt_id"] option:checked')).to_have_text("(ninguna)")
    expect(
        page.locator('[name="snmp_credential_alt_id"]').get_by_text(snmp_name, exact=False)
    ).to_have_count(1)
    print("PASS alta de nodo, validación y selección SNMP")

    page.goto(f"{base}/m/discovery/bulk")
    draft = "ip_gestion,sitio\n198.18.250.53,ZTCRED"
    page.locator('[name="list"]').fill(draft)
    file = page.locator('[name="file"]')
    file.set_input_files({"name": "nodes.csv", "mimeType": "text/csv", "buffer": draft.encode()})
    page.locator('[name="snmp1"]').select_option(label=f"{snmp_name} (v2c)")
    protocol = page.locator('[name="protocolo"]')
    protocol.select_option("telnet")
    cli = page.locator("[data-credential-picker]", has=page.locator('[name="cli1"]'))
    cli.get_by_role("button", name="+ Nueva credencial").click()
    dialog.get_by_role("button", name="Cancelar").click()
    expect(dialog).to_have_count(0)
    cli.get_by_role("button", name="+ Nueva credencial").click()
    dialog.locator('[name="name"]').fill(cli_name)
    dialog.locator('[name="username"]').fill("browser")
    dialog.locator('[name="password"]').fill("browser-fixture")
    dialog.get_by_role("button", name="Guardar credencial").click()
    expect(dialog).to_have_count(0)
    expect(page.locator('[name="list"]')).to_have_value(draft)
    expect(file).to_have_value(r"C:\fakepath\nodes.csv")
    expect(protocol).to_have_value("telnet")
    expect(page.locator('[name="snmp1"] option:checked')).to_have_text(f"{snmp_name} (v2c)")
    expect(cli.locator("option:checked")).to_have_text(cli_name)
    expect(page.locator('[name="cli2"] option:checked')).to_have_text("(ninguna)")
    print("PASS importación conserva archivo, texto, protocolo y credenciales")
    assert not errors, errors

    for route, name in (("inventory/credentials", snmp_name), ("m/cli/credentials", cli_name)):
        page.goto(f"{base}/{route}")
        page.get_by_role("row").filter(has_text=name).get_by_role("button", name="Borrar").click()
        expect(page.get_by_role("row").filter(has_text=name)).to_have_count(0)
