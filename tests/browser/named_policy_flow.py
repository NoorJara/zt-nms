"""Assign a reusable policy from the ordinary onboarding menus in the lab."""

import re
import sys
import time

from playwright.sync_api import expect, sync_playwright

base, user, password = sys.argv[1:]
policy = "Agregación Huawei laboratorio"
with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    page.goto(f"{base}/login")
    page.locator('[name="username"]').fill(user)
    page.locator('[name="password"]').fill(password)
    page.locator('main button[type="submit"]').click()
    page.locator('main a[href="/m/discovery/bulk"]').click()
    upload = page.locator('input[name="file"]')
    upload.set_input_files(
        {
            "name": "politica-lab.csv",
            "mimeType": "text/csv",
            "buffer": b"ip_gestion,sitio,nodo\n172.31.10.110,TXL01,LAB-POLITICA-LOTE\n",
        }
    )
    page.locator('[name="snmp1"]').select_option(label="lab-huawei (v2c)")
    page.locator('[name="protocolo"]').select_option("none")
    create = page.get_by_role("button", name="+ Nueva política reutilizable")
    create.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Cancelar").click()
    assert upload.evaluate("(input) => input.files[0].name") == "politica-lab.csv"
    create.click()
    dialog.locator('[name="name"]').fill(policy)
    dialog.locator('[name="description"]').fill("Base y óptica según el catálogo descubierto")
    dialog.locator('[name="use_base"]').check()
    dialog.locator('[name="interval_base"]').fill("60")
    dialog.locator('[name="use_optics"]').check()
    dialog.locator('[name="poll_window"]').fill("siempre")
    page.screenshot(path="/shots/politica-crear.png", full_page=True)
    dialog.get_by_role("button", name="Guardar política reutilizable").click()
    expect(dialog).to_have_count(0)
    expect(page.locator('[name="policy_id"] option:checked')).to_have_text(policy)
    assert upload.evaluate("(input) => input.files[0].name") == "politica-lab.csv"
    page.get_by_role("button", name="Vista previa", exact=True).click()
    if page.get_by_role("heading", name="Importar nodos: asignar columnas").count():
        expect(page.locator('[name="policy_id"] option:checked')).to_have_text(policy)
        page.get_by_role("button", name=re.compile("Vista previa", re.I)).click()
    page.get_by_role("button", name=re.compile("aplicar.*política", re.I)).click()
    print("PASS creación y cancelación desde un CSV; archivo y selección conservados")

    page.get_by_text("Inventario", exact=True).click()
    page.locator("nav.nav").get_by_role("link", name="Agregar nodo", exact=True).click()
    page.locator('[name="mgmt_ip"]').fill("172.31.10.113")
    page.locator("#new-node-site").fill("TXL03")
    page.locator("#new-node-site").press("Tab")
    page.locator('[name="snmp_credential_id"]').select_option(label="lab-huawei (v2c)")
    page.locator('[name="cli_method"]').select_option("none")
    page.locator('[name="policy_id"]').select_option(label=policy)
    expect(page.locator('[name="apply_policy"]')).not_to_be_checked()
    page.screenshot(path="/shots/politica-alta.png", full_page=True)
    page.get_by_role("button", name="Agregar e incorporar").click()
    expect(page).to_have_url(re.compile(r"/inventory/nodes/\d+\?added=1"))
    manual_url = page.url
    page.get_by_role("link", name="Editar horarios e intervalos").click()
    window = page.locator("#row-poll_window")
    window.locator('input[name="value"]').fill("siempre")
    window.get_by_role("button", name="Revisar cambio", exact=True).click()
    window.get_by_role("button", name="Confirmar cambio").click()
    expect(window).to_contain_text("propio de este nodo")
    print("PASS reutilización en alta manual sin activación automática implícita")

    page.get_by_text("Inventario", exact=True).click()
    page.locator("nav.nav").get_by_role("link", name="Nodos", exact=True).click()
    for ip in ("172.31.10.110", "172.31.10.113"):
        page.locator("tr", has_text=ip).locator(".node-pick").check()
    apply = page.get_by_role("button", name=re.compile("Aplicar política a"))
    apply.click()
    modal = page.get_by_role("dialog", name="Aplicar política")
    modal.locator('[name="policy_id"]').select_option(label=policy)
    modal.get_by_role("button", name="Revisar aplicación").click()
    expect(modal.locator("#apply-preview")).not_to_contain_text("Elija una política")
    page.screenshot(path="/shots/politica-asignacion.png", full_page=True)
    modal.get_by_role("button", name="Cancelar").click()
    expect(page.locator(".node-pick:checked")).to_have_count(2)
    until = time.monotonic() + 150
    while True:
        status = page.request.get(manual_url.split("?", 1)[0])
        assert status.ok
        if "Abrir catálogo" in status.text():
            break
        assert time.monotonic() < until, "no se publicó el catálogo del alta manual"
        page.wait_for_timeout(2000)
    apply.click()
    modal.locator('[name="policy_id"]').select_option(label=policy)
    modal.get_by_role("button", name="Revisar aplicación").click()
    expect(modal.locator("#apply-preview strong").first).to_have_text(re.compile(r"^[1-9]"))
    modal.get_by_role("button", name="Confirmar y activar").click()
    expect(page.get_by_role("dialog", name="Aplicar política")).to_have_count(0)
    print("PASS asignación a nodos existentes con vista previa y cancelación")
    for ip in ("172.31.10.110", "172.31.10.113"):
        page.locator("tr", has_text=ip).locator(".node-pick").check()
    apply.click()
    modal.locator('[name="policy_id"]').select_option(label=policy)
    until = time.monotonic() + 120
    while True:
        with page.expect_response(lambda r: "/policies/preview?" in r.url) as response:
            modal.get_by_role("button", name="Revisar aplicación").click()
        assert response.value.ok
        preview = response.value.text()
        if (
            re.search(r"[1-9]\d* con primera muestra registrada", preview)
            and "<strong>0</strong>" in preview
        ):
            break
        assert time.monotonic() < until, preview
        page.wait_for_timeout(2000)
    page.screenshot(path="/shots/politica-muestras.png", full_page=True)
    modal.get_by_role("button", name="Cancelar").click()
    print("PASS primera muestra registrada y reintento sin nuevas activaciones")

    page.get_by_text("Inventario", exact=True).click()
    page.locator("nav.nav").get_by_role("link", name="Agregar nodo", exact=True).click()
    page.locator('[name="mgmt_ip"]').fill("172.31.10.118")
    page.locator('[name="policy_id"]').select_option(label=policy)
    page.get_by_role("button", name="Editar política seleccionada").click()
    dialog = page.get_by_role("dialog")
    dialog.locator('[name="description"]').fill("Revisión desde el borrador")
    dialog.locator('[name="poll_window"]').fill("1,2,3,4,5 00:00-23:59 UTC")
    dialog.get_by_role("button", name="Revisar cambios").click()
    expect(dialog.get_by_role("heading", name="Vista previa de cambios")).to_be_visible()
    expect(dialog.get_by_role("heading", name=re.compile("Nodos vinculados"))).to_contain_text(
        "(2)"
    )
    page.screenshot(path="/shots/politica-edicion.png", full_page=True)
    dialog.get_by_role("button", name="Guardar política reutilizable").click()
    expect(dialog).to_have_count(0)
    expect(page.locator('[name="mgmt_ip"]')).to_have_value("172.31.10.118")
    expect(page.locator('[name="policy_id"] option:checked')).to_have_text(policy)
    print("PASS edición en dos pasos y conservación del borrador")

    page.goto(manual_url)
    page.get_by_role("link", name="Editar horarios e intervalos").click()
    expect(window.locator('input[name="value"]')).to_have_value("siempre")
    expect(window.get_by_role("button", name="Volver a heredar")).to_be_visible()
    print("PASS la edición conserva la excepción semanal del nodo")
