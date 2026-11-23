"""SNMP client helpers that need no network."""

import pytest
from pysnmp.hlapi.v3arch.asyncio import CommunityData, UsmUserData
from pysnmp.proto import errind, rfc1902, rfc1905

from ztnms.core.inventory import (
    AuthProtocol,
    PrivProtocol,
    SecurityLevel,
    SnmpVersion,
    profile_from_fields,
)
from ztnms.modules.snmp import client as c


def test_every_protocol_is_mapped() -> None:
    assert set(c.AUTH_PROTOCOLS) == set(AuthProtocol)
    assert set(c.PRIV_PROTOCOLS) == set(PrivProtocol)
    # The two AES-256 variants are different pysnmp protocols.
    assert c.PRIV_PROTOCOLS[PrivProtocol.AES256] != c.PRIV_PROTOCOLS[PrivProtocol.AES256C]


def test_auth_data_v2c_and_v3() -> None:
    v2 = c.auth_data(profile_from_fields(name="a", version=SnmpVersion.V2C, community="comm-x"))
    assert isinstance(v2, CommunityData)
    v3 = c.auth_data(
        profile_from_fields(
            name="b",
            version=SnmpVersion.V3,
            username="ops",
            security_level=SecurityLevel.AUTH_PRIV,
            auth_protocol=AuthProtocol.SHA384,
            auth_key="auth-key-1",
            priv_protocol=PrivProtocol.AES192C,
            priv_key="priv-key-1",
        )
    )
    assert isinstance(v3, UsmUserData)
    assert v3.authentication_protocol == c.AUTH_PROTOCOLS[AuthProtocol.SHA384]
    assert v3.privacy_protocol == c.PRIV_PROTOCOLS[PrivProtocol.AES192C]


@pytest.mark.parametrize(
    ("indication", "kind"),
    [
        (errind.requestTimedOut, c.ErrorKind.TIMEOUT),
        (errind.unknownUserName, c.ErrorKind.UNKNOWN_USER),
        (errind.wrongDigest, c.ErrorKind.AUTH_FAILURE),
        (errind.decryptionError, c.ErrorKind.DECRYPTION),
        (errind.unsupportedSecurityLevel, c.ErrorKind.SECURITY_LEVEL),
        (errind.notInTimeWindow, c.ErrorKind.TIME_WINDOW),
        (errind.ErrorIndication("something else"), c.ErrorKind.OTHER),
    ],
)
def test_error_classification(indication: object, kind: c.ErrorKind) -> None:
    assert c.classify(indication) is kind
    assert c.SnmpError(kind).message  # every kind has an operator-facing message


def test_value_conversion() -> None:
    assert c.to_python(rfc1902.OctetString(b"VRP (R) software")) == "VRP (R) software"
    assert c.to_python(rfc1902.OctetString(b"\x00\x1e\xcd")) == "00:1e:cd"
    assert c.to_python(rfc1902.ObjectIdentifier("1.3.6.1.4.1.2011")) == "1.3.6.1.4.1.2011"
    assert c.to_python(rfc1902.IpAddress("10.1.2.3")) == "10.1.2.3"
    assert c.to_python(rfc1902.Counter64(2**40)) == 2**40
    assert c.to_python(rfc1905.NoSuchObject()) is None


def test_client_repr_has_no_secrets() -> None:
    profile = profile_from_fields(name="p", version=SnmpVersion.V2C, community="very-secret")
    client = c.SnmpClient("192.0.2.1", profile)
    try:
        assert "very-secret" not in repr(client)
    finally:
        client.close()


async def test_fresh_client_after_credential_change_uses_a_separate_engine() -> None:
    first = profile_from_fields(name="p", version=SnmpVersion.V2C, community="old-fixture")
    replacement = profile_from_fields(name="p", version=SnmpVersion.V2C, community="new-fixture")
    async with c.SnmpClient("192.0.2.10", first) as old:
        pass
    async with c.SnmpClient("192.0.2.10", replacement) as new:
        assert new._engine is not old._engine
        assert new.profile is replacement
        assert new._auth is not old._auth


@pytest.mark.parametrize("indication", [None, errind.requestTimedOut])
async def test_numeric_v2c_uses_wire_bindings_without_mib_resolution(
    monkeypatch: pytest.MonkeyPatch, indication: object
) -> None:
    oid = "1.3.6.1.2.1.1.3.0"
    profile = profile_from_fields(name="test", version=SnmpVersion.V2C, community="fixture")

    async def no_mib_lookup(*_args, **_kwargs):
        pytest.fail("the numeric GET must avoid the symbolic binding resolver")

    async def target(_client):
        return object()

    class Generator:
        def send_varbinds(self, engine, address, _engine_id, _name, bindings, callback, context):
            assert address == "test-address"
            assert [(str(name), value) for name, value in bindings] == [(oid, rfc1905.unSpecified)]
            callback(
                engine,
                1,
                indication,
                0,
                0,
                [(rfc1902.ObjectName(oid), rfc1902.TimeTicks(42))],
                context,
            )

    monkeypatch.setattr(c.SnmpClient, "_target", target)
    monkeypatch.setattr(c, "get_cmd", no_mib_lookup)
    monkeypatch.setattr(c, "GetCommandGenerator", Generator)
    monkeypatch.setattr(c._GET_CONFIG, "configure", lambda *_args: ("test-address", "params"))
    async with c.SnmpClient("127.0.0.1", profile) as client:
        if indication is None:
            assert await client.get([oid]) == {oid: 42}
            assert client.reusable
        else:
            with pytest.raises(c.SnmpError) as caught:
                await client.get([oid])
            assert caught.value.kind == c.ErrorKind.TIMEOUT
            assert not client.reusable


@pytest.mark.parametrize(
    ("version", "oid"),
    [
        (SnmpVersion.V2C, "sysUpTime.0"),
        (SnmpVersion.V3, "1.3.6.1.2.1.1.3.0"),
    ],
)
async def test_symbolic_and_v3_requests_keep_existing_get_path(
    monkeypatch: pytest.MonkeyPatch, version: SnmpVersion, oid: str
) -> None:
    profile = profile_from_fields(
        name="test",
        version=version,
        community="fixture",
        username="fixture",
        security_level=SecurityLevel.NO_AUTH_NO_PRIV,
    )
    replies = []

    async def target(_client):
        return object()

    async def get_cmd(*_args, **kwargs):
        replies.append(kwargs["lookupMib"])
        return None, 0, 0, ()

    monkeypatch.setattr(c.SnmpClient, "_target", target)
    monkeypatch.setattr(c, "get_cmd", get_cmd)
    async with c.SnmpClient("127.0.0.1", profile) as client:
        assert await client.get([oid]) == {}
    assert replies == [False]
