"use strict";

document.addEventListener("click", async (event) => {
    const close = event.target.closest("[data-close-policy-apply]");
    if (close) {
        close.closest(".modal-backdrop").remove();
        return;
    }
    const button = event.target.closest("[data-new-credential], [data-edit-policy]");
    if (!button || button.disabled) return;
    const picker = button.closest("[data-credential-picker]").querySelector("select");
    const kind = picker.dataset.credentialKind;
    const editing = button.hasAttribute("data-edit-policy");
    if (editing && !/^\d+$/.test(picker.value)) {
        picker.focus();
        return;
    }
    const url = editing ? `/policies/${picker.value}/edit?picker=1` : button.dataset.newCredential;
    const dialog = document.createElement("dialog");
    dialog.setAttribute("aria-label", kind === "policy" ? ztT("Nueva política") : (kind === "snmp" ? "Nueva credencial SNMP" : "Nueva credencial SSH/Telnet"));
    dialog.className = "card";
    const content = document.createElement("div");
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = "Cargando formulario…";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = ztT("Cancelar");
    cancel.addEventListener("click", () => dialog.close());
    dialog.append(status, content, cancel);
    dialog.addEventListener("close", () => {
        dialog.remove();
        button.focus();
    });
    document.body.append(dialog);
    dialog.showModal();

    try {
        const response = await fetch(url);
        if (!response.ok || response.redirected) throw new Error();
        content.innerHTML = await response.text();
        const form = content.querySelector("form");
        if (!form) throw new Error();
        status.textContent = "";
        form.elements.namedItem("name").focus();
        content.addEventListener("submit", async (submitEvent) => {
            const form = submitEvent.target;
            submitEvent.preventDefault();
            const submit = form.querySelector('button[type="submit"]');
            const data = new FormData(form, submitEvent.submitter);
            submit.disabled = true;
            cancel.disabled = true;
            status.textContent = "Guardando…";
            try {
                const result = await fetch(form.action, { method: "POST", body: data });
                if (kind === "policy" && result.ok && result.headers.get("content-type")?.includes("text/html")) {
                    content.innerHTML = await result.text();
                    status.textContent = "";
                    content.querySelector('button[type="submit"]')?.focus();
                    return;
                }
                const saved = await result.json();
                if (!result.ok) {
                    status.textContent = saved.error || ztT("No se pudo guardar la credencial.");
                    return;
                }
                for (const select of document.querySelectorAll(`select[data-credential-kind="${kind}"]`)) {
                    const existing = Array.from(select.options).find((option) => option.value === String(saved.id));
                    if (existing) existing.textContent = saved.label;
                    else select.add(new Option(saved.label, saved.id));
                }
                picker.value = saved.id;
                picker.dispatchEvent(new Event("change", { bubbles: true }));
                dialog.close();
            } catch {
                status.textContent = ztT("No se pudo guardar la credencial.");
            } finally {
                submit.disabled = false;
                cancel.disabled = false;
            }
        });
        dialog.addEventListener("cancel", (cancelEvent) => {
            if (cancel.disabled) cancelEvent.preventDefault();
        });
    } catch {
        status.textContent = ztT("No se pudo cargar el formulario.");
    }
});
