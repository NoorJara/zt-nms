# ruff: noqa: E501
"""``ztnms check-secrets`` (core/secrets_check): stored SNMP / CLI secrets decrypt with the right key,
fail (counted, never printed) with another, and a credential asked about reports ok / mismatch /
missing. Synthetic credentials named zt-sc-*."""

import json
from collections.abc import Iterator

import pytest
from sqlalchemy import delete

from tests.integration.webtools import run
from ztnms.core import secrets_check
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox, generate_key
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, SnmpCredential


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name.like("zt-sc-%")))
            await db.execute(delete(CliCredential).where(CliCredential.name.like("zt-sc-%")))
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def clean(settings: Settings) -> Iterator[None]:
    run(_wipe(settings))
    yield
    run(_wipe(settings))


async def _scenario(settings: Settings) -> dict[str, object]:
    key = generate_key()
    box = SecretBox(key)
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            db.add(SnmpCredential(name="zt-sc-snmp", version="v2c",
                                  secret_enc=box.encrypt(json.dumps({"community": "c-1"}))))  # fmt: skip
            db.add(CliCredential(name="zt-sc-cli", username="u",
                                 secret_enc=box.encrypt(json.dumps({"password": "p-1", "enable": ""}))))  # fmt: skip
            await db.commit()
            good = await secrets_check.check(
                db, box, {"snmp:zt-sc-snmp": "c-1", "cli:zt-sc-cli": "p-1"}
            )
            bad_values = await secrets_check.check(
                db,
                box,
                {"snmp:zt-sc-snmp": "other", "cli:zt-sc-cli": "p-1", "snmp:zt-sc-none": "x"},
            )
            other_key = await secrets_check.check(db, SecretBox(generate_key()))
    finally:
        await engine.dispose()
    return {"good": good, "bad_values": bad_values, "other_key": other_key}


def test_check_secrets_tells_the_right_key_from_a_wrong_one(settings: Settings) -> None:
    out = run(_scenario(settings))
    good = out["good"]
    assert isinstance(good, secrets_check.SecretsReport)
    assert good.ok["snmp"] >= 1
    assert good.ok["cli"] >= 1
    assert good.expected == {"snmp:zt-sc-snmp": "ok", "cli:zt-sc-cli": "ok"}
    bad = out["bad_values"]
    assert isinstance(bad, secrets_check.SecretsReport)
    assert bad.expected == {
        "snmp:zt-sc-snmp": "mismatch",
        "cli:zt-sc-cli": "ok",
        "snmp:zt-sc-none": "missing",
    }
    assert not bad.healthy
    wrong = out["other_key"]
    assert isinstance(wrong, secrets_check.SecretsReport)
    assert wrong.failed["snmp"] >= 1  # counted, never printed
    assert wrong.failed["cli"] >= 1
    assert not wrong.healthy
