"""Symmetric encryption of secrets at rest (SNMP credentials) with Fernet.

The key comes only from ``ZTNMS_SECRET_KEY``; it is never stored in the database or logged.
"""

from __future__ import annotations

import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr


class CryptoError(Exception):
    """Missing/invalid key, or a ciphertext that cannot be decrypted with the current key."""


def generate_key() -> str:
    """Return a new random Fernet key (urlsafe base64, 44 chars)."""
    return Fernet.generate_key().decode("ascii")


class SecretBox:
    """Encrypts/decrypts small secrets. Ciphertexts are ``bytes`` (stored as ``bytea``)."""

    def __init__(self, key: SecretStr | str) -> None:
        raw = key.get_secret_value() if isinstance(key, SecretStr) else key
        if not raw:
            raise CryptoError("ZTNMS_SECRET_KEY is not set")
        try:
            self._fernet = Fernet(raw.encode("ascii"))
            self._mac_key = hashlib.sha256(b"zt-nms-tag\0" + raw.encode("ascii")).digest()
        except (ValueError, UnicodeEncodeError):
            # Do not chain the original exception: its message could echo key material.
            raise CryptoError("ZTNMS_SECRET_KEY is not a valid Fernet key") from None

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, token: bytes) -> str:
        try:
            return self._fernet.decrypt(token).decode("utf-8")
        except InvalidToken:
            raise CryptoError("cannot decrypt secret: wrong key or corrupted data") from None

    def tag(self, *parts: str) -> str:
        """A keyed tag over the parts: only who holds the key can produce one."""
        data = b"\0".join(x.encode("utf-8") for x in parts)
        return hmac.new(self._mac_key, data, hashlib.sha256).hexdigest()

    def __repr__(self) -> str:
        return "SecretBox(<key hidden>)"
