"""SNMP module against the lab: client, error kinds, bounded walks, 'test credentials' API/page."""

import io
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.webtools import cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.inventory import (
    AuthProtocol,
    PrivProtocol,
    SecurityLevel,
    SnmpVersion,
    profile_from_fields,
)
from ztnms.core.logging import configure_logging
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.snmp.client import ErrorKind, SnmpClient, SnmpError
from ztnms.modules.snmp.service import check_profile

V3 = "172.31.10.21"
NO_AGENT = "172.31.10.99"  # lab network, nothing listens there


def v3(
    user: str,
    auth: AuthProtocol | None,
    akey: str | None,
    priv: PrivProtocol | None,
    pkey: str | None,
    **kw: str,
):  # type: ignore[no-untyped-def]
    level = (
        SecurityLevel.AUTH_PRIV
        if priv
        else SecurityLevel.AUTH_NO_PRIV
        if auth
        else SecurityLevel.NO_AUTH_NO_PRIV
    )
    return profile_from_fields(
        name=user,
        version=SnmpVersion.V3,
        username=user,
        security_level=level,
        auth_protocol=auth,
        auth_key=akey,
        priv_protocol=priv,
        priv_key=pkey,
        **kw,
    )


SHA512_AES256 = v3(
    "ztv3-sha512-aes256",
    AuthProtocol.SHA512,
    "zt-lab-auth-512",
    PrivProtocol.AES256,
    "zt-lab-priv-256",
)


async def test_v2c_get_and_walk_budget() -> None:
    profile = profile_from_fields(name="hw", version=SnmpVersion.V2C, community="zt-huawei-s5720")
    async with SnmpClient("172.31.10.19", profile) as client:
        values = await client.get(["1.3.6.1.2.1.1.2.0", "1.3.6.1.2.1.1.99.0"])
        assert values["1.3.6.1.2.1.1.2.0"] == "1.3.6.1.4.1.2011.2.23.291"
        assert values["1.3.6.1.2.1.1.99.0"] is None  # noSuchObject -> None
        full = await client.walk("1.3.6.1.2.1.2.2.1.2", max_pdus=100)
        assert full.complete
        assert len(full.rows) > 10
        assert all(oid.startswith("1.3.6.1.2.1.2.2.1.2.") for oid, _ in full.rows)
        capped = await client.walk("1.3.6.1.2.1.2.2.1.2", max_pdus=1, max_repetitions=5)
        assert not capped.complete
        assert capped.pdus == 1
        assert len(capped.rows) <= 5


@pytest.mark.parametrize(
    "profile",
    [
        v3("ztv3-noauth", None, None, None, None),
        v3("ztv3-sha", AuthProtocol.SHA, "zt-lab-auth-sha1", None, None),
        v3(
            "ztv3-sha256-aes128",
            AuthProtocol.SHA256,
            "zt-lab-auth-256",
            PrivProtocol.AES128,
            "zt-lab-priv-128",
        ),
        v3(
            "ztv3-sha384-aes192",
            AuthProtocol.SHA384,
            "zt-lab-auth-384",
            PrivProtocol.AES192,
            "zt-lab-priv-192",
        ),
        SHA512_AES256,
        v3(
            "ztv3-sha-aes256",
            AuthProtocol.SHA,
            "zt-lab-auth-sha256b",
            PrivProtocol.AES256,
            "zt-lab-priv-sha256b",
        ),
    ],
    ids=lambda p: p.name,
)
async def test_v3_profiles(profile) -> None:  # type: ignore[no-untyped-def]
    result = await check_profile(V3, profile, source="adhoc")
    assert result.ok, result
    assert result.sys_object_id == "1.3.6.1.4.1.8886.23.191"


async def test_reeder_variants_with_context() -> None:
    p256 = v3(
        "ztv3-sha-aes256c",
        AuthProtocol.SHA,
        "zt-lab-auth-r256",
        PrivProtocol.AES256C,
        "zt-lab-priv-r256",
        context_name="zt-generic",
    )
    p192 = v3(
        "ztv3-sha-aes192c",
        AuthProtocol.SHA,
        "zt-lab-auth-r192",
        PrivProtocol.AES192C,
        "zt-lab-priv-r192",
        context_name="zt-ericsson-tn",
    )
    assert (await check_profile("172.31.10.13", p256, source="adhoc")).ok
    assert (await check_profile("172.31.10.16", p192, source="adhoc")).ok


@pytest.mark.parametrize(
    ("host", "profile", "kind"),
    [
        (
            NO_AGENT,
            profile_from_fields(name="x", version=SnmpVersion.V2C, community="any"),
            ErrorKind.TIMEOUT,
        ),
        (V3, v3("nobody-here", None, None, None, None), ErrorKind.UNKNOWN_USER),
        (
            V3,
            v3(
                "ztv3-sha512-aes256",
                AuthProtocol.SHA512,
                "wrong-key-123",
                PrivProtocol.AES256,
                "zt-lab-priv-256",
            ),
            ErrorKind.AUTH_FAILURE,
        ),
        (
            V3,
            v3(
                "ztv3-sha512-aes256",
                AuthProtocol.SHA512,
                "zt-lab-auth-512",
                PrivProtocol.AES256,
                "wrong-priv-1",
            ),
            ErrorKind.DECRYPTION,
        ),
        (
            V3,
            v3("ztv3-noauth", AuthProtocol.SHA, "whatever-123", None, None),
            ErrorKind.SECURITY_LEVEL,
        ),
        (
            V3,
            v3(
                "ztv3-sha-aes256",
                AuthProtocol.SHA,
                "zt-lab-auth-sha256b",
                PrivProtocol.AES256C,
                "zt-lab-priv-sha256b",
            ),
            ErrorKind.DECRYPTION,
        ),
    ],
    ids=[
        "timeout",
        "unknown_user",
        "wrong_auth_key",
        "wrong_priv_key",
        "level_not_supported",
        "wrong_aes_variant",
    ],
)
async def test_error_kinds(host, profile, kind) -> None:  # type: ignore[no-untyped-def]
    result = await check_profile(host, profile, source="adhoc", wait_s=1.0, attempts=0)
    assert not result.ok
    assert result.kind == kind.value, result
    assert result.message


async def test_client_raises_classified_errors() -> None:
    profile = v3("nobody-here", None, None, None, None)
    async with SnmpClient(V3, profile, timeout=1, retries=0) as client:
        with pytest.raises(SnmpError) as info:
            await client.get(["1.3.6.1.2.1.1.2.0"])
    assert info.value.kind is ErrorKind.UNKNOWN_USER


# --- web: page fragment and API ---------------------------------------------------------------


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    with client_for(settings, load_modules(["snmp"])) as c:
        yield c
    cleanup(settings)


def test_api_test_credentials(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.OPERATOR))
    r = web.post(
        "/api/v1/snmp/test",
        json={
            "ip": V3,
            "version": "v3",
            "username": "ztv3-sha512-aes256",
            "security_level": "authPriv",
            "auth_protocol": "SHA-512",
            "auth_key": "zt-lab-auth-512",
            "priv_protocol": "AES-256",
            "priv_key": "zt-lab-priv-256",
        },
    )
    body = r.json()
    assert body["ok"] is True
    assert body["sys_object_id"] == "1.3.6.1.4.1.8886.23.191"
    assert "zt-lab-auth-512" not in r.text
    bad = web.post(
        "/api/v1/snmp/test", json={"ip": "no-es-ip", "version": "v2c", "community": "x"}
    ).json()
    assert bad["ok"] is False
    assert bad["kind"] == "invalid"


def test_page_fragment_and_permissions(web: TestClient, settings: Settings) -> None:
    viewer_token = login(web, make_user(settings, UserRole.VIEWER))
    r = web.post(
        "/m/snmp/test",
        data={"csrf_token": viewer_token, "ip": V3, "version": "v2c", "community": "x"},
    )
    assert r.status_code == 403
    web.cookies.clear()
    token = login(web, make_user(settings, UserRole.OPERATOR))
    r = web.post(
        "/m/snmp/test",
        data={
            "csrf_token": token,
            "ip": "172.31.10.11",
            "version": "v2c",
            "community": "zt-huawei-ne8000",
        },
    )
    assert r.status_code == 200
    assert "Credenciales OK" in r.text
    assert "zt-huawei-ne8000" not in r.text  # the community is never echoed back
    r = web.post("/m/snmp/test", data={"ip": V3, "version": "v2c", "community": "x"})
    assert r.status_code == 403  # CSRF required


def test_secrets_never_reach_the_logs(web: TestClient, settings: Settings) -> None:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    logging.getLogger().setLevel(logging.DEBUG)
    login(web, make_user(settings, UserRole.OPERATOR))
    for priv_key in ("zt-lab-priv-256", "bad-priv-key-77"):
        web.post(
            "/api/v1/snmp/test",
            json={
                "ip": V3,
                "version": "v3",
                "username": "ztv3-sha512-aes256",
                "security_level": "authPriv",
                "auth_protocol": "SHA-512",
                "auth_key": "zt-lab-auth-512",
                "priv_protocol": "AES-256",
                "priv_key": priv_key,
            },
        )
    logs = buf.getvalue()
    assert "snmp_test_ok" in logs
    assert "snmp_test_failed" in logs
    for secret in ("zt-lab-auth-512", "zt-lab-priv-256", "bad-priv-key-77"):
        assert secret not in logs
