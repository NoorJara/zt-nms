"""'Test credentials': HTMX fragment (/m/snmp/test) and JSON API (/api/v1/snmp/test)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ztnms.core import auth
from ztnms.core import inventory as inv
from ztnms.modules.snmp.service import check_profile, resolve_for_test, secret_box
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Tester = Annotated[auth.SessionInfo, Depends(require_permission("snmp.test"))]


def _opt_int(value: str | int | None) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _adhoc(form: dict[str, Any]) -> dict[str, object] | None:
    """Ad-hoc profile fields from a form/JSON, or None when the caller did not send a version."""
    version = form.get("version")
    if not version:
        return None
    if version == "v2c" and not form.get("community"):
        return (
            None  # a form that carries only the version (no secret) means "use the chosen profile"
        )

    def enum(cls: Any, key: str) -> Any:
        raw = form.get(key)
        return cls(raw) if raw else None

    return {
        "name": str(form.get("name") or "prueba"),
        "version": inv.SnmpVersion(version),
        "community": form.get("community") or None,
        "username": form.get("username") or None,
        "security_level": enum(inv.SecurityLevel, "security_level"),
        "auth_protocol": enum(inv.AuthProtocol, "auth_protocol"),
        "auth_key": form.get("auth_key") or None,
        "priv_protocol": enum(inv.PrivProtocol, "priv_protocol"),
        "priv_key": form.get("priv_key") or None,
        "context_name": str(form.get("context_name") or ""),
    }


async def _run(request: Request, db: DB, data: dict[str, Any]) -> dict[str, object]:
    ip = inv.normalize_ip(str(data.get("ip") or data.get("mgmt_ip") or ""))
    box = secret_box(get_state(request).settings.secret_key)
    profile, source = await resolve_for_test(
        db,
        box,
        credential_id=_opt_int(data.get("credential_id") or data.get("snmp_credential_id")),
        site_id=_opt_int(data.get("site_id")),
        adhoc=_adhoc(data),
    )
    result = await check_profile(ip, profile, source=source)
    out = result.as_dict()
    # A test sends SNMP to a device on behalf of a user: it is audited like a write action.
    await audit_action(
        request,
        db,
        "snmp.test",
        object_type="ip",
        object_id=ip,
        summary=f"Prueba SNMP a {ip} ({source}): {out.get('kind')}",
        after={"ok": out.get("ok"), "kind": out.get("kind"), "source": source},
    )
    await db.commit()
    return out


pages = APIRouter()


@pages.post("/test", dependencies=[CSRF])
async def test_fragment(request: Request, db: DB, info: Tester) -> Response:
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        result: dict[str, object] = await _run(request, db, form)
    except (inv.InventoryError, ValueError) as exc:
        result = {"ok": False, "kind": "invalid", "message": str(exc)}
    return render(request, "snmp/test_result.html", info, result=result)


class CredentialCheckRequest(BaseModel):
    ip: str
    credential_id: int | None = None
    site_id: int | None = None
    version: inv.SnmpVersion | None = None
    community: str | None = Field(default=None, repr=False)
    username: str | None = None
    security_level: inv.SecurityLevel | None = None
    auth_protocol: inv.AuthProtocol | None = None
    auth_key: str | None = Field(default=None, repr=False)
    priv_protocol: inv.PrivProtocol | None = None
    priv_key: str | None = Field(default=None, repr=False)
    context_name: str = ""


api = APIRouter()


@api.post("/test")
async def test_api(
    request: Request, db: DB, info: Tester, body: CredentialCheckRequest
) -> dict[str, object]:
    data = body.model_dump()
    for key in ("version", "security_level", "auth_protocol", "priv_protocol"):
        if data[key] is not None:
            data[key] = data[key].value
    try:
        return await _run(request, db, data)
    except inv.InventoryError as exc:
        return {"ok": False, "kind": "invalid", "message": str(exc)}
