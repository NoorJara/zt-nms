"use strict";

document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-new-credential]");
    if (!button || button.disabled) return;
    const picker = button.closest("[data-credential-picker]").querySelector("select");
    const kind = picker.dataset.credentialKind;
    const dialog = document.createElement("dialog");
    dialog.setAttribute("aria-label", kind === "snmp" ? "Nueva credencial SNMP" : "Nueva credencial SSH/Telnet");
    dialog.className = "card";
    const content = document.createElement("div");
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = "Cargando formulario…";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "Cancelar";
    cancel.addEventListener("click", () => dialog.close());
    dialog.append(status, content, cancel);
    dialog.addEventListener("close", () => {
        dialog.remove();
        button.focus();
    });
    document.body.append(dialog);
    dialog.showModal();

    try {
        const response = await fetch(button.dataset.newCredential);
        if (!response.ok || response.redirected) throw new Error();
        content.innerHTML = await response.text();
        const form = content.querySelector("form");
        if (!form) throw new Error();
        status.textContent = "";
        form.elements.namedItem("name").focus();
        form.addEventListener("submit", async (submitEvent) => {
            submitEvent.preventDefault();
            const submit = form.querySelector('button[type="submit"]');
            submit.disabled = true;
            cancel.disabled = true;
            status.textContent = "Guardando…";
            try {
                const result = await fetch(form.action, { method: "POST", body: new FormData(form) });
                const saved = await result.json();
                if (!result.ok) {
                    status.textContent = saved.error || "No se pudo guardar la credencial.";
                    return;
                }
                for (const select of document.querySelectorAll(`select[data-credential-kind="${kind}"]`)) {
                    select.add(new Option(saved.label, saved.id));
                }
                picker.value = saved.id;
                picker.dispatchEvent(new Event("change", { bubbles: true }));
                dialog.close();
            } catch {
                status.textContent = "No se pudo guardar la credencial.";
            } finally {
                submit.disabled = false;
                cancel.disabled = false;
            }
        });
        dialog.addEventListener("cancel", (cancelEvent) => {
            if (cancel.disabled) cancelEvent.preventDefault();
        });
    } catch {
        status.textContent = "No se pudo cargar el formulario.";
    }
});
