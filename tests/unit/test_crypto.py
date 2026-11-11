import pytest
from pydantic import SecretStr

from ztnms.core.crypto import CryptoError, SecretBox, generate_key


def test_roundtrip() -> None:
    box = SecretBox(SecretStr(generate_key()))
    token = box.encrypt("community-ñ")
    assert isinstance(token, bytes)
    assert b"community" not in token
    assert box.decrypt(token) == "community-ñ"


def test_ciphertexts_are_randomized() -> None:
    box = SecretBox(generate_key())
    assert box.encrypt("x") != box.encrypt("x")


def test_wrong_key_fails_cleanly() -> None:
    token = SecretBox(generate_key()).encrypt("x")
    with pytest.raises(CryptoError, match="cannot decrypt"):
        SecretBox(generate_key()).decrypt(token)


@pytest.mark.parametrize("key", ["", "not-a-fernet-key"])
def test_invalid_key(key: str) -> None:
    with pytest.raises(CryptoError) as info:
        SecretBox(key)
    assert info.value.__cause__ is None
    if key:
        assert key not in str(info.value)


def test_repr_hides_key() -> None:
    key = generate_key()
    assert key not in repr(SecretBox(key))
