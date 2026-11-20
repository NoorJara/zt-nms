"""Manual onboarding via the ordinary menu, against the existing simulated devices."""

import re
import sys

from playwright.sync_api import expect, sync_playwright

base, user, password = sys.argv[1:]
with sync_playwright() as playwright:
    page = playwright.chromium.launch().new_page(viewport={"width": 1440, "height": 1000})
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(user)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    for ip, method in [("172.31.10.110", "ssh"), ("172.31.10.113", "telnet")]:
        page.get_by_text("Inventario", exact=True).click()
        page.locator("nav.nav").get_by_role("link", name="Agregar nodo", exact=True).click()
        page.locator('[name="mgmt_ip"]').fill(ip)
        page.locator("#new-node-site").fill("TXCLI")
        page.locator("#new-node-site").press("Tab")
        page.locator('[name="snmp_credential_id"]').select_option(label="lab-huawei (v2c)")
        preview = page.locator("#new-node-cli-preview")
        expect(preview).to_contain_text("lab-cli")
        expect(preview).to_contain_text("sitio")
        access = page.locator(".new-node-cli")
        access.locator('[name="cli_method"]').select_option(method)
        access.locator('[name="cred_1"]').select_option(label="lab-cli")
        if method == "ssh":
            picker = access.locator("[data-credential-picker]").first
            picker.get_by_role("button", name="+ Crear credencial").click()
            dialog = page.get_by_role("dialog")
            dialog.get_by_role("button", name="Cancelar").click()
            expect(access.locator('[name="cred_1"] option:checked')).to_have_text("lab-cli")
            picker.get_by_role("button", name="+ Crear credencial").click()
            dialog.locator('[name="name"]').fill("manual-cli-ssh")
            dialog.locator('[name="username"]').fill("ztlab")
            dialog.locator('[name="password"]').fill("zt-lab-cli-pass")
            dialog.locator('[name="enable"]').fill("fixture-opcional")
            dialog.get_by_role("button", name="Guardar credencial").click()
            expect(dialog).to_have_count(0)
            expect(page.locator('[name="mgmt_ip"]')).to_have_value(ip)
            expect(access.locator('[name="cred_1"] option:checked')).to_have_text("manual-cli-ssh")
            expect(preview).to_contain_text("manual-cli-ssh")
        else:
            access.locator('[name="cli_port"]').fill("23")
            access.get_by_text("Credenciales de respaldo", exact=True).click()
            access.locator('[name="cred_2"]').select_option(label="manual-cli-ssh")
        page.screenshot(path=f"/shots/alta-{method}.png", full_page=True)
        page.get_by_role("button", name="Agregar e incorporar").click()
        expect(page).to_have_url(re.compile(r"/inventory/nodes/\d+\?added=1"))
        node_id = re.search(r"/nodes/(\d+)", page.url)[1]
        page.get_by_role("link", name="Acceso CLI y consola de solo lectura").click()
        expect(page.locator("main")).to_contain_text("manual-cli-ssh")
        if method == "ssh":
            observed = page.get_by_role("button", name="Leer la clave del equipo ahora")
            observed.click()
            expect(page.locator("#identidad")).to_contain_text("Clave SSH nueva")
            page.locator("#identidad").get_by_role("link", name="Cancelar").click()
            expect(page.locator("#identidad")).to_contain_text("Clave SSH nueva")
            page.locator("#identidad").get_by_role("button", name="Confiar y continuar").click()
            expect(page.locator("#identidad")).to_contain_text("clave aceptada")
        for _ in range(35):
            if page.locator("#console-out").count():
                break
            page.wait_for_timeout(2000)
            page.reload()
        console = page.locator('form[hx-target="#console-out"]')
        console.locator('[name="key"]').select_option("version")
        console.get_by_role("button", name="Ejecutar").click()
        expect(page.locator("#console-out .terminal")).to_contain_text("Huawei", timeout=30000)
        page.screenshot(path=f"/shots/consola-{method}.png", full_page=True)
        page.goto(f"{base}/m/topology/neighbours?state=active")
        expected = "PE-RAN-LAB1" if method == "ssh" else "CSG-ATN-LAB-TXL03"
        for _ in range(35):
            if expected in page.locator("main").inner_text():
                break
            page.wait_for_timeout(2000)
            page.reload()
        expect(page.locator("tbody")).to_contain_text(expected, timeout=15000)
        print(f"PASS alta {method}, acceso persistido, autenticación y LLDP")
        if method == "telnet":
            page.goto(f"{base}/m/cli/nodes/{node_id}")
            access_form = page.locator('form[action$="/access"]')
            access_form.locator("[data-credential-picker]").first.get_by_role(
                "button", name="+ Nueva credencial"
            ).click()
            dialog = page.get_by_role("dialog")
            dialog.locator('[name="name"]').fill("manual-cli-incorrecta")
            dialog.locator('[name="username"]').fill("ztlab")
            dialog.locator('[name="password"]').fill("incorrecta-laboratorio")
            dialog.get_by_role("button", name="Guardar credencial").click()
            expect(dialog).to_have_count(0)
            access_form.locator('[name="cred_2"]').select_option("")
            access_form.get_by_role("button", name="Guardar", exact=True).click()
            console.locator('[name="key"]').select_option("version")
            console.get_by_role("button", name="Ejecutar").click()
            expect(page.locator("#console-out .alert.error")).to_be_visible(timeout=40000)
            page.screenshot(path="/shots/telnet-credencial-incorrecta.png", full_page=True)
            print("PASS credencial Telnet incorrecta produce un error visible")
