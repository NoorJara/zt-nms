"""Checks run against an installed bundle (clean install and upgrade)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

import httpx
import pypdfium2 as pdfium

from tests import docgen

CSRF_RE = re.compile(r'name="(?:csrf_token|login_csrf)" value="([^"]+)"')
TEMP_RE = re.compile(r'<code class="secret">([^<]+)</code>')
DOC_WORD = f"ZTUPGRADE{secrets.token_hex(3).upper()}"
DOC = docgen.text_pdf([f"Manual e2e. {DOC_WORD} appears on the first page of this manual."])
# The scanned document says fixed, ordinary words: a random tag can be one that OCR misreads
# (Tesseract 5 reads "ZTSCANWBKB" as "ZTSCANWBKEB"). It is searched as an exact phrase.
SCAN_PHRASE = "Revise la fibra del enlace antes de reemplazar el equipo"
SCAN_PAGES = ["Guia escaneada de prueba", SCAN_PHRASE]


def _csrf(html: str) -> str:
    m = CSRF_RE.search(html)
    assert m, "CSRF token not found"
    return m.group(1)


def client(base_url: str) -> httpx.Client:
    # the HTTPS-proxy test uses a self-signed certificate of its own
    verify = not os.environ.get("ZTNMS_E2E_SELF_SIGNED")
    return httpx.Client(base_url=base_url, follow_redirects=False, timeout=20, verify=verify)


def login(c: httpx.Client, user: str, password: str) -> httpx.Response:
    page = c.get("/login")
    return c.post(
        "/login",
        data={"username": user, "password": password, "login_csrf": _csrf(page.text), "next": "/"},
    )


def login_and_set_password(base_url: str, user: str, temp: str) -> tuple[httpx.Client, str, str]:
    """First login with a temporary password; returns (client, new_password, csrf)."""
    c = client(base_url)
    r = login(c, user, temp)
    assert r.status_code == 303, r.text
    assert r.headers["location"] == "/account/password"
    form = c.get("/account/password")
    new = f"e2e-{secrets.token_urlsafe(9)}"
    r = c.post(
        "/account/password",
        data={
            "csrf_token": _csrf(form.text),
            "current_password": temp,
            "new_password": new,
            "confirm_password": new,
        },
    )
    assert r.status_code == 303, r.text
    home = c.get("/")
    assert home.status_code == 200
    return c, new, _csrf(home.text)


def create_users(admin: httpx.Client, csrf: str) -> dict[str, tuple[str, str]]:
    users = {}
    for role in ("admin", "operator", "viewer"):
        name = f"e2e-{role}-{secrets.token_hex(2)}"
        r = admin.post("/admin/users", data={"csrf_token": csrf, "username": name, "role": role})
        assert r.status_code == 200, r.text
        temp = TEMP_RE.search(r.text)
        assert temp
        users[role] = (name, temp.group(1))
    return users


def upload_document(c: httpx.Client, csrf: str) -> int:
    r = c.post(
        "/documents",
        data={"csrf_token": csrf, "title": "manual e2e", "tags": "e2e"},
        files={"file": ("manual-e2e.pdf", DOC, "application/pdf")},
    )
    assert r.status_code == 200, r.text
    m = re.search(r"/documents/(\d+)/download", c.get("/documents").text)
    assert m
    return int(m.group(1))


def check_roles(base_url: str, users: dict[str, tuple[str, str]]) -> dict[str, str]:
    passwords = {}
    for role, (name, temp) in users.items():
        c, new, csrf = login_and_set_password(base_url, name, temp)
        passwords[role] = new
        home = c.get("/").text
        if role == "admin":
            assert "Usuarios" in home
            assert c.get("/admin/users").status_code == 200
        else:
            assert "Usuarios" not in home
            assert c.get("/admin/users").status_code == 403
        docs = c.get("/documents")
        assert docs.status_code == 200
        assert ("Subir documento" in docs.text) == (role != "viewer")
        if role == "viewer":
            r = c.post(
                "/documents",
                data={"csrf_token": csrf},
                files={"file": ("x.txt", b"hola", "text/plain")},
            )
            assert r.status_code == 403
    return passwords


# --- inventory (M2) ---------------------------------------------------------------------------

TEST_NET_IP = "192.0.2.10"  # RFC 5737 documentation address: never a real device
V3 = {
    "version": "v3",
    "username": "e2e-ops",
    "security_level": "authPriv",
    "auth_protocol": "SHA-256",
    "auth_key": "e2e-auth-key-1",
    "priv_protocol": "AES-128",
    "priv_key": "e2e-priv-key-1",
}


def check_inventory(admin: httpx.Client, csrf: str) -> None:
    """Credential profile (v3, default), site and node work; secrets are never shown."""
    ready = admin.get("/health/ready").json()
    assert {"snmp", "discovery"} <= set(ready["modules"]), ready
    profiles = admin.get("/api/v1/discovery/profiles").json()["profiles"]
    assert any(p["id"] == "huawei-vrp" for p in profiles)  # profiles shipped in the image

    name = f"e2e-v3-{secrets.token_hex(2)}"
    r = admin.post(
        "/inventory/credentials", data={"csrf_token": csrf, "name": name, "make_default": "1", **V3}
    )
    assert r.status_code == 303, r.text
    page = admin.get("/inventory/credentials").text
    assert name in page
    assert "e2e-auth-key-1" not in page
    assert "e2e-priv-key-1" not in page

    site = f"e2e-sitio-{secrets.token_hex(2)}"
    assert (
        admin.post(
            "/inventory/pops", data={"csrf_token": csrf, "name": site, "nemonico": "TE2E01"}
        ).status_code
        == 303
    )
    test = admin.post("/m/snmp/test", data={"csrf_token": csrf, "mgmt_ip": TEST_NET_IP, **V3})
    assert "No se pudo consultar" in test.text  # no agent there: timeout, never a crash

    r = admin.post(
        "/m/discovery/nodes/new",
        data={
            "csrf_token": csrf,
            "mgmt_ip": TEST_NET_IP,
            "pop": "TE2E01",  # the POP created above, by its mnemonic
            "role": "PE",
        },
    )
    assert r.status_code == 303, r.text
    # since M4 the identification runs in zt-worker (onboarding pipeline): wait for its result
    node = ""
    ficha = r.headers["location"].split("?")[0].removesuffix("/catalog")
    for _ in range(40):
        node = admin.get(ficha).text
        if "status-unreachable" in node:
            break
        time.sleep(3)
    assert "status-unreachable" in node
    assert "perfil por defecto" in node
    # the page the operator lands on says so too
    assert "no respondió" in admin.get(f"{ficha}/catalog").text


def _state_file() -> Path:
    return Path(os.environ["ZTNMS_E2E_STATE"]) / "state.json"


# --- clean installation -----------------------------------------------------------------------


def test_fresh_install(base_url: str) -> None:
    ready = httpx.get(f"{base_url}/health/ready", timeout=10).json()
    assert ready["status"] == "ok"
    assert ready["checks"] == {"database": "ok", "migrations": "ok"}

    admin, admin_new, csrf = login_and_set_password(
        base_url, os.environ["ZTNMS_E2E_ADMIN"], os.environ["ZTNMS_E2E_PASSWORD"]
    )
    users = create_users(admin, csrf)
    check_roles(base_url, users)

    op, _, op_csrf = login_and_set_password(
        base_url, *create_users(admin, _csrf(admin.get("/").text))["operator"]
    )
    doc_id = upload_document(op, op_csrf)
    dl = op.get(f"/documents/{doc_id}/download")
    assert hashlib.sha256(dl.content).digest() == hashlib.sha256(DOC).digest()

    about = admin.get("/api/v1/about/info").json()
    assert about["migrations"]["up_to_date"]
    assert about["version"] == ready["version"]

    modules = {m["name"] for m in about["modules"]}
    assert {"poller", "alerting"} <= modules  # M6/M7 are active in the default installation
    check_alerting(admin)
    check_assistant(
        base_url, admin, os.environ["ZTNMS_E2E_ADMIN"], admin_new, _csrf(admin.get("/").text)
    )
    check_inventory(admin, _csrf(admin.get("/").text))
    scan_id = check_documents(op, op_csrf)
    check_mibs(admin, _csrf(admin.get("/").text))
    backup = check_backups(admin, _csrf(admin.get("/").text))
    check_audit(admin)
    if os.environ.get("ZTNMS_E2E_STATE"):  # for test_restored_install
        state = {"admin_password": admin_new, "doc_id": doc_id, "backup": backup,
                 "scan_id": scan_id}  # fmt: skip
        _state_file().write_text(json.dumps(state))


def test_scanned_pdf_ocr(base_url: str) -> None:
    """Focused OCR check on an installed system (an existing admin); removes its document."""
    admin = client(base_url)
    r = login(admin, os.environ["ZTNMS_E2E_ADMIN"], os.environ["ZTNMS_E2E_PASSWORD"])
    assert r.status_code == 303, r.text
    assert r.headers["location"] != "/account/password"
    csrf = _csrf(admin.get("/").text)
    doc_id = check_scanned_pdf(admin, csrf)
    print(f"\nscanned PDF found by its phrase: document #{doc_id}, page 2")
    r = admin.post(f"/documents/{doc_id}/delete", data={"csrf_token": csrf})
    assert r.status_code == 303, r.text
    assert search_ids(admin, q=f'"{SCAN_PHRASE}"') == []


def check_alerting(admin: httpx.Client) -> None:
    """M7 on an installed system: the alerts pages and API answer, the rules are the shipped
    defaults, and the home panel shows the alert counters."""
    api = admin.get("/api/v1/alerting/alerts")
    assert api.status_code == 200
    assert set(api.json()["counts"]) == {"critical", "warning", "info", "acknowledged"}
    page = admin.get("/m/alerting/rules")
    assert page.status_code == 200
    assert "cpu.usage" in page.text  # alerts/default.yaml travelled in the image
    assert admin.get("/m/alerting/traps").status_code == 200
    check_trap_rules(admin)
    assert "Alertas activas" in admin.get("/ui/home/panels").text


def check_trap_rules(admin: httpx.Client) -> None:
    """ADR-084 on an installed system: the rules page reads the tables of migration 0038 and the
    alerts screen with filters answers."""
    rules = admin.get("/m/alerting/trap-rules")
    assert rules.status_code == 200, rules.text
    assert admin.get("/m/alerting/trap-rules/new").status_code == 200
    history = admin.get("/m/alerting/", params={"view": "history"})
    assert history.status_code == 200
    assert 'id="alerts-form"' in history.text


def check_assistant(
    base_url: str,
    admin: httpx.Client,
    user: str,
    password: str,
    csrf: str,
    landing: str = "/",
) -> None:
    """M15 in a clean install (``ai`` is in the factory modules): the assistant answers with rules
    (there is no model server in the product), the briefing and the engine settings page exist, and
    signing in opens the network state, which carries the question to the AI and the summary."""
    page = admin.get("/m/ai/assistant")
    assert page.status_code == 200
    assert "Asistente operacional" in page.text
    detail = admin.get("/m/ai/assistant/detalle")
    assert (
        "no configurado" in detail.text
    )  # the model option is offered but off: no backend installed
    ask = admin.post(
        "/api/v1/ai/ask", json={"question": "estado general"}, headers={"X-CSRF-Token": csrf}
    )
    assert ask.status_code == 200, ask.text
    assert ask.json()["provider"] == "rules"
    briefing = admin.get("/api/v1/ai/briefing")
    assert briefing.status_code == 200
    assert all(c["kind"] != "confirmed" for c in briefing.json()["claims"])
    settings = admin.get("/m/ai/settings")
    assert settings.status_code == 200
    assert "Motor del asistente" in settings.text
    tools = admin.post(
        "/api/v1/ai/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"X-CSRF-Token": csrf},
    )
    names = {t["name"] for t in tools.json()["result"]["tools"]}
    assert {"node_status", "sql_query", "docs_search", "event_search", "mib_lookup"} <= names
    fresh = client(base_url)
    landed = login(fresh, user, password)
    assert landed.headers["location"] == landing
    assert "home-chat" in fresh.get("/").text
    assert "chat-form" in fresh.get("/m/ai/home/chat").text
    assert 'id="home-head"' in fresh.get("/").text


# --- M3: documents, MIBs, backups, audit ----------------------------------------------------


def wait_for(fn, what: str, timeout: float = 240):  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(3)
    raise AssertionError(f"timeout waiting for {what}")


def search(c: httpx.Client, **params: str) -> list[tuple[str, int]]:
    page = c.get("/documents/search", params=params)
    assert page.status_code == 200, page.text
    return [
        (t, int(n))
        for t, n in re.findall(
            r'<a href="/documents/\d+/pages/\d+\?q=[^"]*">([^<]+?) —\s*(?:pág\.|sección) (\d+)',
            page.text,
        )
    ]


def search_ids(c: httpx.Client, **params: str) -> list[tuple[int, int]]:
    """(document id, page) of every hit."""
    page = c.get("/documents/search", params=params)
    assert page.status_code == 200, page.text
    return [
        (int(doc), int(n))
        for doc, n in re.findall(r'<a href="/documents/(\d+)/pages/(\d+)\?q=', page.text)
    ]


def assert_no_text_layer(data: bytes, pages: int) -> None:
    pdf = pdfium.PdfDocument(data)
    try:
        texts = [pdf[i].get_textpage().get_text_bounded().strip() for i in range(len(pdf))]
    finally:
        pdf.close()
    assert texts == [""] * pages, texts


def check_scanned_pdf(c: httpx.Client, csrf: str) -> int:
    """A PDF made only of images is found by its words, so they were read by OCR in the server.

    Nothing may match the phrase before the upload, and afterwards only the new document does.
    Returns its id."""
    query = f'"{SCAN_PHRASE}"'
    unique = secrets.token_hex(4)
    # a trailing comment: same pages, a different file (identical files are rejected)
    data = docgen.scanned_pdf(SCAN_PAGES) + f"% e2e {unique}\n".encode()
    assert_no_text_layer(data, len(SCAN_PAGES))
    assert search_ids(c, q=query) == [], "an earlier document already matches the phrase"
    title = f"e2e-scan-{unique}"
    r = c.post("/documents", data={"csrf_token": csrf, "title": title, "vendor": "Huawei",
                                   "sw_version": "V800R021C10", "doc_type": "alarms"},
               files={"file": ("scan.pdf", data, "application/pdf")})  # fmt: skip
    assert r.status_code == 200, r.text
    ids = re.findall(rf'<a href="/documents/(\d+)">{title}</a>', c.get("/documents").text)
    assert len(ids) == 1, ids
    doc_id = int(ids[0])
    assert c.get(f"/documents/{doc_id}/download").content == data
    wait_for(lambda: extracted(c, title), f"text extraction of {title}")
    assert search_ids(c, q=query) == [(doc_id, 2)]
    assert search_ids(c, q=query, vendor="Huawei", doc_type="alarms") == [(doc_id, 2)]
    return doc_id


def extracted(c: httpx.Client, title: str) -> bool:
    page = c.get("/documents").text
    row = re.search(rf">{re.escape(title)}</a>.*?</tr>", page, re.S)
    return bool(row) and "extrayendo" not in row.group(0)  # type: ignore[union-attr]


def check_documents(c: httpx.Client, csrf: str) -> int:
    """PDF with text, scanned PDF (OCR, no internet), .docx and HTML: right document and page.
    Returns the id of the scanned one."""
    tag = "".join(secrets.choice("BCDFGHJKLMNPRSTVWXZ") for _ in range(4))
    docs = {
        f"e2e-pdf-{tag}": ("guia.pdf", docgen.text_pdf(["Intro page of the guide.",
                           f"ZTPDF{tag} LDP configuration on the interface."]),
                           {"vendor": "Huawei", "sw_version": "V800R022C00",
                            "doc_type": "configuration"}),
        f"e2e-docx-{tag}": ("guia.docx", docgen.docx(["Overview", f"ZTDOCX{tag} LDP sessions"]),
                            {"vendor": "Cisco", "doc_type": "configuration"}),
        f"e2e-html-{tag}": ("ayuda.html", docgen.html("Ayuda", [f"ZTHTML{tag} configuración"]),
                            {"vendor": "Huawei", "doc_type": "runbook"}),
    }  # fmt: skip
    for title, (name, data, meta) in docs.items():
        r = c.post("/documents", data={"csrf_token": csrf, "title": title, **meta},
                   files={"file": (name, data, "application/octet-stream")})  # fmt: skip
        assert r.status_code == 200, r.text
    for title in docs:
        wait_for(lambda t=title: extracted(c, t), f"text extraction of {title}")
    assert search(c, q=f"ZTPDF{tag}") == [(f"e2e-pdf-{tag}", 2)]
    assert search(c, q=f"ZTDOCX{tag}") == [(f"e2e-docx-{tag}", 2)]
    assert search(c, q=f"ZTHTML{tag} configuracion") == [(f"e2e-html-{tag}", 1)]
    assert search(c, q=f"ZTPDF{tag}", sw_version="V800R021") == []
    return check_scanned_pdf(c, csrf)  # OCR inside the server


ACME = b"""ZT-E2E-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY, OBJECT-TYPE, enterprises, Integer32 FROM SNMPv2-SMI;
ztE2e MODULE-IDENTITY LAST-UPDATED "202611110000Z" ORGANIZATION "zt" CONTACT-INFO "-"
    DESCRIPTION "e2e" ::= { enterprises 99998 }
ztE2eTemp OBJECT-TYPE SYNTAX Integer32 UNITS "C" MAX-ACCESS read-only STATUS current
    DESCRIPTION "temperature" ::= { ztE2e 1 }
END
"""


def check_mibs(admin: httpx.Client, csrf: str) -> None:
    """Shipped IETF set resolves; a vendor MIB uploaded in the web is compiled by the worker."""
    r = admin.get("/api/v1/mibdb/resolve", params={"oid": "1.3.6.1.2.1.2.2.1.8.3"})
    assert r.json()["label"] == "IF-MIB::ifOperStatus.3", r.text
    r = admin.post("/m/mibdb/imports/upload", data={"csrf_token": csrf},
                   files={"files": ("zt-e2e.mib", ACME, "text/plain")})  # fmt: skip
    assert r.status_code == 303, r.text
    imp = r.headers["location"].rsplit("/", 1)[1]
    done = wait_for(
        lambda: (j := admin.get(f"/api/v1/mibdb/imports/{imp}").json())["status"] == "done" and j,
        "MIB import",
    )
    assert done["summary"]["compiled"] == 1
    temp = wait_for(
        lambda: admin.get("/api/v1/mibdb/resolve", params={"oid": "1.3.6.1.4.1.99998.1.0"}).json(),
        "resolver reload",
    )
    assert temp["label"] in ("ZT-E2E-MIB::ztE2eTemp.0", "SNMPv2-SMI::enterprises.99998.1.0")
    wait_for(
        lambda: (
            admin.get("/api/v1/mibdb/resolve", params={"oid": "1.3.6.1.4.1.99998.1.0"}).json()[
                "label"
            ]
            == "ZT-E2E-MIB::ztE2eTemp.0"
        ),
        "resolver cache refresh",
        timeout=30,
    )


def check_backups(admin: httpx.Client, csrf: str) -> str:
    """The scheduled backup (time moved to 00:00 by the test script) and a manual one succeed."""
    page = wait_for(
        lambda: (t := admin.get("/admin/backups").text).count("correcto") >= 1 and t,
        "scheduled backup",
    )
    assert "programado" in page
    r = admin.post("/admin/backups/run", data={"csrf_token": csrf})
    assert r.status_code == 303, r.text
    page = wait_for(
        lambda: (t := admin.get("/admin/backups").text).count(">correcto<") >= 2 and t,
        "manual backup",
    )
    files = re.findall(r"zt-backup-\d{8}-\d{6}-\d+-(?:manual|scheduled)\.dump", page)
    assert files
    return files[0]


def check_audit(admin: httpx.Client) -> None:
    page = admin.get("/admin/audit").text
    for action in ("auth.login", "document.upload", "mib.import", "backup.request",
                   "credential.create", "user.create"):  # fmt: skip
        assert action in page, f"{action} not in the audit log"
    for method in ("PUT", "PATCH", "DELETE"):
        assert admin.request(method, "/admin/audit").status_code in (404, 405)


# --- restore in a clean environment -------------------------------------------------------


def test_restored_install(base_url: str) -> None:
    """After wiping the server and restoring the backup: same users, documents, search, audit."""
    state = json.loads(_state_file().read_text())
    admin = client(base_url)
    r = login(admin, os.environ["ZTNMS_E2E_ADMIN"], state["admin_password"])
    assert r.status_code == 303, "the admin of the backup cannot log in after the restore"
    dl = admin.get(f"/documents/{state['doc_id']}/download")
    assert dl.status_code == 200
    # OCR text came back with the database
    assert search_ids(admin, q=f'"{SCAN_PHRASE}"') == [(state["scan_id"], 2)]
    assert state["backup"] in admin.get("/admin/backups").text
    assert "document.upload" in admin.get("/admin/audit").text
    creds = admin.get("/inventory/credentials").text
    assert "e2e-v3-" in creds  # encrypted credentials readable: same ZTNMS_SECRET_KEY


# --- upgrade ----------------------------------------------------------------------------------


def seed_stored_secrets(admin: httpx.Client, csrf: str) -> dict[str, str]:
    """An SNMP v2c credential and a CLI credential saved on the OLD version (encrypted with its
    key). Returns what ``ztnms check-secrets --expect-*`` must find after the update."""
    tag = secrets.token_hex(3)
    snmp = {"name": f"e2e-keep-snmp-{tag}", "community": f"comm-{secrets.token_hex(4)}"}
    r = admin.post(
        "/inventory/credentials",
        data={"csrf_token": csrf, "name": snmp["name"], "version": "v2c",
              "community": snmp["community"]},
    )  # fmt: skip
    assert r.status_code == 303, r.text
    cli = {"name": f"e2e-keep-cli-{tag}", "password": f"pw-{secrets.token_hex(4)}"}
    r = admin.post(
        "/m/cli/credentials",
        data={"csrf_token": csrf, "name": cli["name"], "username": "e2e-cli-user",
              "password": cli["password"], "enable": ""},
    )  # fmt: skip
    assert r.status_code == 303, r.text
    assert snmp["name"] in admin.get("/inventory/credentials").text
    assert cli["name"] in admin.get("/m/cli/credentials").text
    return {
        "snmp_name": snmp["name"], "snmp_community": snmp["community"],
        "cli_name": cli["name"], "cli_password": cli["password"],
    }  # fmt: skip


def test_seed_before_upgrade(base_url: str) -> None:
    admin, admin_pw, csrf = login_and_set_password(
        base_url, os.environ["ZTNMS_E2E_ADMIN"], os.environ["ZTNMS_E2E_PASSWORD"]
    )
    users = create_users(admin, csrf)
    passwords = check_roles(base_url, users)
    op = client(base_url)
    assert login(op, users["operator"][0], passwords["operator"]).status_code == 303
    doc_id = upload_document(op, _csrf(op.get("/").text))
    old_version = admin.get("/api/v1/about/info").json()["version"]  # records it in the history
    secrets_seed = seed_stored_secrets(admin, csrf)
    state = {
        "stored_secrets": secrets_seed,
        "admin": [os.environ["ZTNMS_E2E_ADMIN"], admin_pw],
        "users": {role: [users[role][0], passwords[role]] for role in users},
        "doc_id": doc_id,
        "doc_sha256": hashlib.sha256(DOC).hexdigest(),
        "doc_word": DOC_WORD,
        "old_version": old_version,
    }
    _state_file().write_text(json.dumps(state))


def test_data_after_upgrade(base_url: str) -> None:
    state = json.loads(_state_file().read_text())
    ready = httpx.get(f"{base_url}/health/ready", timeout=10).json()
    assert ready["status"] == "ok"
    assert ready["version"] == os.environ["ZTNMS_E2E_NEW_VERSION"]

    # the effective setting, read inside zt-api before and after the update (test_upgrade.sh
    # requires both to be equal): the installer keeps what the .env of the old version said
    briefing = {"True": True, "False": False}[os.environ["ZTNMS_E2E_BRIEFING_ON_LOGIN"]]
    landing = "/m/ai/briefing?login=1" if briefing and "ai" in ready["modules"] else "/"

    for name, password in [state["admin"], *state["users"].values()]:
        c = client(base_url)
        r = login(c, name, password)
        assert r.status_code == 303, f"{name} cannot log in after upgrade"
        assert r.headers["location"] == landing, name

    admin = client(base_url)
    login(admin, *state["admin"])
    dl = admin.get(f"/documents/{state['doc_id']}/download")
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == state["doc_sha256"]

    about = admin.get("/api/v1/about/info").json()
    versions = [h["version"] for h in about["history"]]
    assert os.environ["ZTNMS_E2E_OLD_VERSION"] in versions
    assert os.environ["ZTNMS_E2E_NEW_VERSION"] in versions
    assert about["migrations"]["up_to_date"]

    if "alerting" in ready["modules"]:
        check_trap_rules(admin)
        assert 'id="home-head"' in admin.get("/").text

    # New schema (0003 inventory) works on the upgraded database; new modules were enabled.
    check_inventory(admin, _csrf(admin.get("/").text))
    if "ai" in ready["modules"]:  # the installer moved the factory default list to the new one
        check_assistant(
            base_url, admin, *state["admin"], _csrf(admin.get("/").text), landing=landing
        )

    # M3 on upgraded data: the document uploaded before the update is extracted and searchable,
    # the shipped MIBs are loaded and the audit log records the new actions.
    wait_for(lambda: extracted(admin, "manual e2e"), "extraction of the pre-update document")
    assert search(admin, q=state["doc_word"]) == [("manual e2e", 1)]
    r = admin.get("/api/v1/mibdb/resolve", params={"name": "IF-MIB::ifDescr.1"})
    assert r.json()["oid"] == "1.3.6.1.2.1.2.2.1.2.1", r.text
    assert "auth.login" in admin.get("/admin/audit").text
    # the credentials saved before the update are still listed (they are decrypted, not shown)
    keep = state["stored_secrets"]
    assert keep["snmp_name"] in admin.get("/inventory/credentials").text
    assert keep["cli_name"] in admin.get("/m/cli/credentials").text


# --- install behind an HTTPS proxy (install.sh --https-proxy) ----------------------------------


def test_https_proxy_install(base_url: str) -> None:
    """Reached through the proxy (https): the login works and the session cookie is Secure and
    HttpOnly. The web port itself (plain http) is NOT reachable from outside the server."""
    assert base_url.startswith("https://")
    direct = os.environ["ZTNMS_E2E_DIRECT_URL"]
    try:
        httpx.get(f"{direct}/health/ready", timeout=5)
    except httpx.TransportError:
        pass  # refused / unreachable: the web only listens on the server's loopback
    else:
        raise AssertionError(f"{direct} answered: the web is exposed without the proxy")

    c = client(base_url)
    page = c.get("/login")
    assert page.status_code == 200
    r = c.post(
        "/login",
        data={
            "username": os.environ["ZTNMS_E2E_ADMIN"],
            "password": os.environ["ZTNMS_E2E_PASSWORD"],
            "login_csrf": _csrf(page.text),
            "next": "/",
        },
    )
    assert r.status_code == 303, r.text
    cookies = " ".join(r.headers.get_list("set-cookie"))
    assert "ztnms_session=" in cookies
    assert "Secure" in cookies
    assert "HttpOnly" in cookies
    assert c.get(r.headers["location"]).status_code == 200  # the cookie came back over HTTPS


# --- install bound to one address (install.sh --web-bind) --------------------------------------


def test_web_bind_install(base_url: str) -> None:
    """Reached on the management address over plain http: the login works (no proxy was asked for)
    and the session cookie is HttpOnly but not Secure."""
    assert base_url.startswith("http://")
    c = client(base_url)
    page = c.get("/login")
    assert page.status_code == 200
    r = c.post(
        "/login",
        data={
            "username": os.environ["ZTNMS_E2E_ADMIN"],
            "password": os.environ["ZTNMS_E2E_PASSWORD"],
            "login_csrf": _csrf(page.text),
            "next": "/",
        },
    )
    assert r.status_code == 303, r.text
    cookies = " ".join(r.headers.get_list("set-cookie"))
    assert "ztnms_session=" in cookies
    assert "HttpOnly" in cookies
    assert "Secure" not in cookies
    assert c.get(r.headers["location"]).status_code == 200
