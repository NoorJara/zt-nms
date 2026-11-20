"""Exercise real SNMP v2c/v3 and Telnet against the existing lab in Chromium."""

from __future__ import annotations

import re
import runpy
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

base, user, password, scenario = sys.argv[1:]
with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(user)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    page.get_by_text("Inventario", exact=True).click()
    page.get_by_role("link", name="Nodos", exact=True).click()
    page.get_by_role("link", name="Agregar nodo", exact=True).click()
    ip = page.locator('[name="mgmt_ip"]')
    primary = page.locator('[name="snmp_credential_id"]')
    result = page.locator("#test-result")
    test = page.get_by_role("button", name="Probar credenciales", exact=True)
    ip.fill("172.31.10.14")
    page.locator('[name="pop"]').fill("TXL05")
    primary.select_option(label="lab-raisecom (v2c)")
    test.click()
    expect(result).to_contain_text("Credenciales OK", timeout=30000)
    primary.select_option(label="lab-huawei (v2c)")
    test.click()
    expect(result).to_contain_text("Sin respuesta", timeout=40000)
    primary.select_option(label="lab-raisecom (v2c)")
    ip.fill("172.31.10.118")
    with page.expect_response(lambda r: r.url.endswith("/m/snmp/test"), timeout=40000):
        test.click()
    expect(result).to_contain_text("Sin respuesta", timeout=40000)
    print(
        "PASS SNMP v2c: perfil correcto, comunidad incorrecta y destino de laboratorio sin agente"
    )

    ip.fill("172.31.10.21")
    picker = page.locator("[data-credential-picker]", has=primary)
    picker.get_by_role("button", name="+ Nueva credencial").click()
    dialog = page.get_by_role("dialog")
    dialog.locator('[name="name"]').fill("noc-snmpv3-noauth")
    dialog.locator('[name="version"]').select_option("v3")
    dialog.locator(".v3-fold summary").click()
    dialog.locator('[name="username"]').fill("ztv3-noauth")
    dialog.locator('[name="security_level"]').select_option("noAuthNoPriv")
    dialog.get_by_role("button", name="Guardar perfil").click()
    expect(dialog).to_have_count(0)
    expect(ip).to_have_value("172.31.10.21")
    expect(page.locator('[name="pop"]')).to_have_value("TXL05")
    expect(primary.locator("option:checked")).to_contain_text("noc-snmpv3-noauth")
    test.click()
    expect(result).to_contain_text("Credenciales OK", timeout=40000)
    expect(result).to_contain_text("v3")
    page.screenshot(path=Path("/shots/11-snmpv3.png"), full_page=True)
    print("PASS SNMPv3: perfil creado desde el alta, borrador conservado y respuesta del agente")

    ip.fill("172.31.10.14")
    primary.select_option(label="lab-raisecom (v2c)")
    page.locator("summary").get_by_text("Avanzado: nombre", exact=False).click()
    page.locator('[name="display_name"]').fill("NOC-ALTA-MANUAL-TXL05")
    page.locator('[name="cli_method"]').select_option("none")
    page.get_by_role("button", name="Agregar e incorporar").click()
    expect(page).to_have_url(re.compile(r"/inventory/nodes/\d+\?added=1"))
    expect(page.locator("main")).to_contain_text("NOC-ALTA-MANUAL-TXL05")
    page.get_by_role("link", name="Acceso CLI y consola de solo lectura").click()
    expect(page.locator("main")).to_contain_text("este nodo no usa SSH")
    print("PASS alta manual con credencial existente y CLI deshabilitada")

    if scenario == "standalone":
        page.goto(f"{base}/m/discovery/nodes/new")
        ip.fill("172.31.10.113")
        page.locator('[name="pop"]').fill("TXL03")
        primary.select_option(label="lab-huawei (v2c)")
        page.locator("summary").get_by_text("Avanzado: nombre", exact=False).click()
        page.locator('[name="display_name"]').fill("CSG-ATN-LAB-TXL03")
        page.locator('[name="cli_method"]').select_option("telnet")
        page.get_by_role("button", name="Agregar e incorporar").click()
        expect(page).to_have_url(re.compile(r"/inventory/nodes/\d+\?added=1"))
        page.get_by_text("Discovery en curso", exact=False).wait_for(state="hidden", timeout=90000)

    page.goto(f"{base}/inventory/nodes?q=172.31.10.113")
    page.get_by_role("link", name="CSG-ATN-LAB-TXL03", exact=True).click()
    page.get_by_role("link", name="Acceso CLI y consola de solo lectura").click()
    access = page.locator('form[action$="/access"]')
    access.locator('[name="cli_method"]').select_option("telnet")
    access.locator('[name="cli_port"]').fill("23")
    access.locator('[name="cred_1"]').select_option(label="lab-cli")
    access.get_by_role("button", name="Guardar", exact=True).click()
    expect(page.locator("main")).to_contain_text("telnet:23")
    console = page.locator('form[hx-target="#console-out"]')
    console.locator('[name="key"]').select_option("version")
    console.get_by_role("button", name="Ejecutar").click()
    expect(page.locator("#console-out .terminal")).to_contain_text("Huawei", timeout=30000)
    page.screenshot(path=Path("/shots/12-telnet-ok.png"), full_page=True)
    print("PASS Telnet: sesión real al Huawei simulado y respuesta de display version")

    access.locator("[data-credential-picker]", has=page.locator('[name="cred_1"]')).get_by_role(
        "button", name="+ Nueva credencial"
    ).click()
    dialog = page.get_by_role("dialog")
    dialog.locator('[name="name"]').fill("noc-cli-invalid")
    dialog.locator('[name="username"]').fill("ztlab")
    dialog.locator('[name="password"]').fill("intentionally-invalid-lab")
    dialog.get_by_role("button", name="Guardar credencial").click()
    expect(dialog).to_have_count(0)
    access.get_by_role("button", name="Guardar", exact=True).click()
    console.locator('[name="key"]').select_option("version")
    console.get_by_role("button", name="Ejecutar").click()
    expect(page.locator("#console-out .alert.error")).to_contain_text(
        re.compile("rechaz|autentic|credencial", re.IGNORECASE), timeout=40000
    )
    page.screenshot(path=Path("/shots/13-telnet-rechazado.png"), full_page=True)
    print("PASS Telnet: credencial incorrecta rechazada y error visible en la consola")

# Exercise the shared selector, cancellation, and import draft with the same isolated account.
sys.argv.pop()
runpy.run_path(str(Path(__file__).with_name("credential_flow.py")), run_name="__main__")
