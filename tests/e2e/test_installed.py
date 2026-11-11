"""Checks run against an installed bundle (clean install and upgrade)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from pathlib import Path

import httpx

CSRF_RE = re.compile(r'name="(?:csrf_token|login_csrf)" value="([^"]+)"')
TEMP_RE = re.compile(r'<code class="secret">([^<]+)</code>')
DOC = b"%PDF-1.4\n% zt-nms e2e\n" + secrets.token_bytes(4096)


def _csrf(html: str) -> str:
    m = CSRF_RE.search(html)
    assert m, "CSRF token not found"
    return m.group(1)


def client(base_url: str) -> httpx.Client:
    return httpx.Client(base_url=base_url, follow_redirects=False, timeout=20)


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
        admin.post("/inventory/sites", data={"csrf_token": csrf, "name": site}).status_code == 303
    )
    site_id = re.search(rf"site=(\d+)\">{re.escape(site)}<", admin.get("/inventory/sites").text)
    assert site_id

    test = admin.post("/m/snmp/test", data={"csrf_token": csrf, "mgmt_ip": TEST_NET_IP, **V3})
    assert "No se pudo consultar" in test.text  # no agent there: timeout, never a crash

    r = admin.post(
        "/m/discovery/nodes/new",
        data={
            "csrf_token": csrf,
            "mgmt_ip": TEST_NET_IP,
            "site_id": site_id.group(1),
            "role": "PE",
        },
    )
    assert r.status_code == 303, r.text
    node = admin.get(r.headers["location"]).text
    assert "status-unreachable" in node
    assert "perfil por defecto" in node


def _state_file() -> Path:
    return Path(os.environ["ZTNMS_E2E_STATE"]) / "state.json"


# --- clean installation -----------------------------------------------------------------------


def test_fresh_install(base_url: str) -> None:
    ready = httpx.get(f"{base_url}/health/ready", timeout=10).json()
    assert ready["status"] == "ok"
    assert ready["checks"] == {"database": "ok", "migrations": "ok"}

    admin, _, csrf = login_and_set_password(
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

    check_inventory(admin, _csrf(admin.get("/").text))


# --- upgrade ----------------------------------------------------------------------------------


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
    state = {
        "admin": [os.environ["ZTNMS_E2E_ADMIN"], admin_pw],
        "users": {role: [users[role][0], passwords[role]] for role in users},
        "doc_id": doc_id,
        "doc_sha256": hashlib.sha256(DOC).hexdigest(),
        "old_version": old_version,
    }
    _state_file().write_text(json.dumps(state))


def test_data_after_upgrade(base_url: str) -> None:
    state = json.loads(_state_file().read_text())
    ready = httpx.get(f"{base_url}/health/ready", timeout=10).json()
    assert ready["status"] == "ok"
    assert ready["version"] == os.environ["ZTNMS_E2E_NEW_VERSION"]

    for name, password in [state["admin"], *state["users"].values()]:
        c = client(base_url)
        r = login(c, name, password)
        assert r.status_code == 303, f"{name} cannot log in after upgrade"
        assert r.headers["location"] == "/"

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

    # New schema (0003 inventory) works on the upgraded database; new modules were enabled.
    check_inventory(admin, _csrf(admin.get("/").text))
