"""The assistant's backend chosen from the web: permissions, encrypted key, audit, selection and
the fallback to rules when the configured backend fails."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text

from tests.integration.webtools import (
    PASSWORD,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    run,
)
from ztnms.core import secrets_check
from ztnms.core.config import AIBackend, Settings
from ztnms.core.crypto import SecretBox, generate_key
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AiBackendConfig, AuditLog
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import backend_config, inference

KEY = "sk-ant-integration-0123456789"
MODS = ["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"]
_ = PASSWORD


@pytest.fixture
def keyed(settings: Settings) -> Settings:
    return settings.model_copy(update={"secret_key": SecretStr(generate_key())})


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Any:
    cleanup(settings)
    yield
    cleanup(settings)


async def _db(settings: Settings, fn: Any) -> Any:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await fn(db)
    finally:
        await engine.dispose()


def _form(client: Any, **fields: str) -> Any:
    page = client.get("/m/ai/settings")
    assert page.status_code == 200
    return client.post("/m/ai/settings", data={"csrf_token": csrf_from(page.text), **fields})


def test_only_an_admin_reaches_the_settings(keyed: Settings) -> None:
    with client_for(keyed, load_modules(MODS)) as client:
        login(client, make_user(keyed, UserRole.OPERATOR))
        assert client.get("/m/ai/settings").status_code == 403
        assert client.get("/m/ai/assistant").status_code == 200
        assert "ai-settings-link" not in client.get("/m/ai/assistant").text
    with client_for(keyed, load_modules(MODS)) as client:
        login(client, make_user(keyed, UserRole.ADMIN))
        assert "ai-settings-link" in client.get("/m/ai/assistant").text


def test_key_is_encrypted_audited_without_secret_and_never_shown(keyed: Settings) -> None:
    with client_for(keyed, load_modules(MODS)) as client:
        admin = make_user(keyed, UserRole.ADMIN)
        login(client, admin)
        fields = {"backend": "anthropic", "base_url": "", "model": "claude-test", "api_key": KEY}
        refused = _form(client, **fields)  # no explicit consent
        assert refused.status_code == 422
        assert "Confirme" in refused.text
        assert KEY not in refused.text
        saved = _form(client, **fields, ack_external="on")
        assert saved.status_code == 303
        page = client.get("/m/ai/settings?saved=1")
        assert KEY not in page.text
        assert "(sin cambios)" in page.text
        assert "ai-test" in page.text

    async def inspect(db: Any) -> tuple[bytes, list[str]]:
        row = await db.get(AiBackendConfig, 1)
        audit = (
            await db.execute(select(AuditLog).where(AuditLog.action == "ai.backend.update"))
        ).scalars()
        return row.secret_enc, [str(a.after) + str(a.before) for a in audit]

    secret_enc, audited = run(_db(keyed, inspect))
    assert KEY.encode() not in secret_enc
    assert SecretBox(keyed.secret_key).decrypt(secret_enc) == KEY
    assert audited
    assert all(KEY not in a for a in audited)
    assert any("has_secret" in a for a in audited)

    async def secrets(db: Any) -> secrets_check.SecretsReport:
        return await secrets_check.check(db, SecretBox(keyed.secret_key))

    rep = run(_db(keyed, secrets))
    assert rep.ok["ai"] == 1
    assert rep.failed["ai"] == 0
    wrong = run(_db(keyed, lambda db: secrets_check.check(db, SecretBox(generate_key()))))
    assert wrong.failed["ai"] == 1  # a restore with another key is detected


def test_switching_away_from_the_api_drops_the_stored_key(keyed: Settings) -> None:
    with client_for(keyed, load_modules(MODS)) as client:
        login(client, make_user(keyed, UserRole.ADMIN))
        fields = {"backend": "anthropic", "model": "m1", "api_key": KEY, "ack_external": "on"}
        assert _form(client, **fields).status_code == 303
        assert (
            _form(client, backend="ollama", base_url="http://gpu.lan:11434", model="m2").status_code
            == 303
        )
        # coming back to the API needs the key again
        again = _form(client, backend="anthropic", model="m1", ack_external="on")
        assert again.status_code == 422
        assert "credencial" in again.text

    row = run(_db(keyed, lambda db: db.get(AiBackendConfig, 1)))
    assert row.backend == "ollama"
    assert row.secret_enc is None


def test_selection_env_row_and_off(keyed: Settings) -> None:
    env = keyed.model_copy(
        update={
            "ai_enabled": True,
            "ai_backend": AIBackend.OLLAMA,
            "ai_ollama_url": "http://ollama.test:11434",
            "ai_model": "env-model",
        }
    )

    async def pick(db: Any) -> Any:
        return await backend_config.resolve(db, env)

    assert run(_db(env, pick)).model == "env-model"  # no row: the environment decides

    async def save(db: Any, data: backend_config.BackendInput) -> None:
        await backend_config.save(db, SecretBox(env.secret_key), data, "tester")
        await db.commit()

    api = backend_config.BackendInput("anthropic", "", "claude-test", KEY, True)
    run(_db(env, lambda db: save(db, api)))
    chosen = run(_db(env, pick))
    assert isinstance(chosen, inference.AnthropicBackend)  # the row replaces the environment
    assert chosen.model == "claude-test"
    off = backend_config.BackendInput("none", "", "", "", False)
    run(_db(env, lambda db: save(db, off)))
    assert run(_db(env, pick)) is None  # explicitly off, even with the environment's model set


def test_failing_backend_falls_back_to_rules_and_says_why(
    keyed: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def rejected(
        method: str, url: str, body: Any, timeout: float, headers: dict[str, str]
    ) -> tuple[int, Any]:
        calls.append(url)
        return 401, None

    monkeypatch.setattr(inference, "_external_http", rejected)
    with client_for(keyed, load_modules(MODS)) as client:
        csrf = login(client, make_user(keyed, UserRole.ADMIN))
        fields = {"backend": "anthropic", "model": "claude-test", "api_key": KEY}
        assert _form(client, **fields, ack_external="on").status_code == 303
        probe = client.post(
            "/m/ai/settings/test", data={"csrf_token": csrf_from(client.get("/m/ai/settings").text)}
        )
        assert "ai-test-result" in probe.text
        assert "no responde, rechaza la credencial" in probe.text
        assert KEY not in probe.text
        page = client.get("/m/ai/home/chat?vista=asistente")
        assert "claude-test" in page.text  # the selector offers the configured model
        reply = client.post(
            "/api/v1/ai/ask",
            json={"question": "estado general", "mode": "agent"},
            headers={"X-CSRF-Token": csrf},
        )
        assert reply.status_code == 200, reply.text
        data = reply.json()
        assert data["provider"] == "rules"  # the assistant keeps working
        assert any(
            "Se respondió con reglas sin modelo" in m and "credencial" in m for m in data["missing"]
        )
    assert any(u.endswith("/v1/messages") for u in calls)
    last = run(_db(keyed, lambda db: db.get(AiBackendConfig, 1)))
    assert last.last_test_ok is False
    assert not re.search(KEY, str(last.last_test_error))
    run(_db(keyed, lambda db: db.execute(text("SELECT 1"))))


def test_two_saves_at_once_never_mix_one_key_with_the_other_destination(keyed: Settings) -> None:
    box = SecretBox(keyed.secret_key)

    def form(url: str, key: str) -> backend_config.BackendInput:
        return backend_config.BackendInput("anthropic", url, "claude-test", key, True)

    async def scenario() -> tuple[str, str]:
        engine = create_engine(keyed, pool_size=2)
        factory = create_session_factory(engine)
        try:
            async with factory() as db:
                await backend_config.save(db, box, form("https://uno.example", KEY), "a")
                await db.commit()
            async with factory() as first, factory() as second:
                await backend_config.load(second)  # the second admin opened the old row
                await backend_config.save(first, box, form("https://dos.example", KEY + "2"), "a")
                late = asyncio.create_task(
                    backend_config.save(second, box, form("https://uno.example", KEY + "3"), "b")
                )
                await asyncio.sleep(0.3)
                assert not late.done()  # waits for the first one
                await first.commit()
                await late
                await second.commit()
            async with factory() as db:
                row = await backend_config.load(db)
                assert row is not None
                assert row.secret_enc is not None
                return row.base_url, box.decrypt(row.secret_enc)
        finally:
            await engine.dispose()

    assert run(scenario()) == ("https://uno.example", KEY + "3")
