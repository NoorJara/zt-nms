import pytest

from ztnms.core.inventory import (
    AuthProtocol,
    InventoryError,
    PrivProtocol,
    SecurityLevel,
    SnmpVersion,
    normalize_ip,
    profile_from_fields,
)


def test_v2c_profile_and_repr_hides_secrets() -> None:
    p = profile_from_fields(name="red v2c", version=SnmpVersion.V2C, community="s3cr3t-comm")
    assert p.community == "s3cr3t-comm"
    assert "s3cr3t-comm" not in repr(p)


def test_v3_authpriv_profile_and_repr_hides_keys() -> None:
    p = profile_from_fields(
        name="v3",
        version=SnmpVersion.V3,
        username="ops",
        security_level=SecurityLevel.AUTH_PRIV,
        auth_protocol=AuthProtocol.SHA512,
        auth_key="auth-key-123",
        priv_protocol=PrivProtocol.AES256,
        priv_key="priv-key-456",
    )
    text = repr(p)
    assert "auth-key-123" not in text
    assert "priv-key-456" not in text
    assert p.community is None


def test_v3_lower_levels_drop_unused_fields() -> None:
    p = profile_from_fields(
        name="v3",
        version=SnmpVersion.V3,
        username="ops",
        security_level=SecurityLevel.AUTH_NO_PRIV,
        auth_protocol=AuthProtocol.SHA,
        auth_key="auth-key-123",
        priv_protocol=PrivProtocol.AES128,
        priv_key="ignored-key",
    )
    assert p.priv_protocol is None
    assert p.priv_key is None


@pytest.mark.parametrize(
    ("kwargs", "msg"),
    [
        ({"version": SnmpVersion.V2C, "community": ""}, "comunidad"),
        ({"version": SnmpVersion.V2C, "community": "con espacio"}, "comunidad"),
        ({"version": SnmpVersion.V3, "username": ""}, "usuario"),
        ({"version": SnmpVersion.V3, "username": "u"}, "nivel"),
        (
            {
                "version": SnmpVersion.V3,
                "username": "u",
                "security_level": SecurityLevel.AUTH_NO_PRIV,
                "auth_protocol": AuthProtocol.SHA,
                "auth_key": "short",
            },
            "al menos 8",
        ),
        (
            {
                "version": SnmpVersion.V3,
                "username": "u",
                "security_level": SecurityLevel.AUTH_PRIV,
                "auth_protocol": AuthProtocol.SHA,
                "auth_key": "long-enough",
                "priv_key": "long-enough",
            },
            "privacidad",
        ),
        (
            {
                "version": SnmpVersion.V3,
                "username": "u",
                "security_level": SecurityLevel.NO_AUTH_NO_PRIV,
                "context_name": "x" * 33,
            },
            "contexto",
        ),
    ],
)
def test_validation(kwargs: dict[str, object], msg: str) -> None:
    with pytest.raises(InventoryError, match=msg):
        profile_from_fields(name="p", **kwargs)  # type: ignore[arg-type]


def test_protocol_lists_match_the_scope() -> None:
    """ADR-019: SHA/SHA-2 only (no MD5), AES only (no DES), both AES-192/256 variants."""
    assert {a.value for a in AuthProtocol} == {"SHA", "SHA-224", "SHA-256", "SHA-384", "SHA-512"}
    assert {p.value for p in PrivProtocol} == {
        "AES-128",
        "AES-192",
        "AES-256",
        "AES-192-C",
        "AES-256-C",
    }


def test_normalize_ip() -> None:
    assert normalize_ip(" 10.0.0.1 ") == "10.0.0.1"
    assert normalize_ip("2001:DB8::1") == "2001:db8::1"
    with pytest.raises(InventoryError):
        normalize_ip("10.0.0.300")
