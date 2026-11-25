"""Can this service decrypt the secrets stored in the database with the key it was given?

Used after an update or a restore (``ztnms check-secrets``): Fernet authenticates every token, so a
successful decryption proves the key is the one that encrypted the data. Nothing secret is printed:
only counts and, for the credentials an operator asks about, ``ok`` / ``mismatch``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import AiBackendConfig, CliCredential, DataSource, SnmpCredential

_KINDS = ("snmp", "cli", "data_source", "ai")


@dataclass(slots=True)
class SecretsReport:
    ok: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_KINDS, 0))
    failed: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_KINDS, 0))
    expected: dict[str, str] = field(default_factory=dict)  # "snmp:NAME" -> ok | mismatch | missing

    @property
    def healthy(self) -> bool:
        return not any(self.failed.values()) and all(v == "ok" for v in self.expected.values())


def _try(box: SecretBox, token: bytes | None) -> str | None:
    if token is None:
        return None
    try:
        return box.decrypt(token)
    except CryptoError:
        return None


async def check(
    db: AsyncSession, box: SecretBox, expect: dict[str, str] | None = None
) -> SecretsReport:
    """Decrypt every stored secret. ``expect`` maps ``snmp:NAME`` (community) or ``cli:NAME``
    (password) to the value that credential must hold."""
    rep = SecretsReport()
    wanted = dict(expect or {})
    for row in (await db.execute(select(SnmpCredential))).scalars():
        plain = _try(box, row.secret_enc)
        rep.ok["snmp"] += plain is not None
        rep.failed["snmp"] += plain is None
        key = f"snmp:{row.name}"
        if key in wanted and plain is not None:
            got = json.loads(plain).get("community")
            rep.expected[key] = "ok" if got == wanted.pop(key) else "mismatch"
    for cli_row in (await db.execute(select(CliCredential))).scalars():
        plain = _try(box, cli_row.secret_enc)
        rep.ok["cli"] += plain is not None
        rep.failed["cli"] += plain is None
        key = f"cli:{cli_row.name}"
        if key in wanted and plain is not None:
            got = json.loads(plain).get("password")
            rep.expected[key] = "ok" if got == wanted.pop(key) else "mismatch"
    for src in (await db.execute(select(DataSource))).scalars():
        if src.secret_enc is None:
            continue
        plain = _try(box, src.secret_enc)
        rep.ok["data_source"] += plain is not None
        rep.failed["data_source"] += plain is None
    for ai_row in (await db.execute(select(AiBackendConfig))).scalars():
        if ai_row.secret_enc is None:
            continue
        plain = _try(box, ai_row.secret_enc)
        rep.ok["ai"] += plain is not None
        rep.failed["ai"] += plain is None
    for key in wanted:  # asked about, not found or not decryptable
        rep.expected[key] = "missing"
    return rep
