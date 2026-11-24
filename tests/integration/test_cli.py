"""ztnms CLI against the dev database."""

import io
import sys

import pytest

from tests.integration.webtools import PREFIX, cleanup
from ztnms.cli import main
from ztnms.core.config import Settings


def test_check_ready(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-ready"]) == 0
    assert "ready" in capsys.readouterr().out


def test_check_ready_tells_an_unknown_schema_revision_from_an_unreachable_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from alembic.script.revision import ResolutionError

    from ztnms.core import migrations

    async def unknown_revision(*_a: object, **_k: object) -> None:
        raise ResolutionError("Can't locate revision identified by '9999'", "9999")

    monkeypatch.setattr(migrations, "migration_status", unknown_revision)
    assert main(["check-ready"]) == 1
    err = capsys.readouterr().err
    assert "schema is newer than this image" in err
    assert "unreachable" not in err  # the database answered: it is not a connection problem


def test_check_ready_reports_an_unreachable_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ztnms.core import config

    monkeypatch.setenv("ZTNMS_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("ZTNMS_DB_PORT", "1")  # nothing listens here
    config.get_settings.cache_clear()
    try:
        assert main(["check-ready"]) == 1
        assert "database unreachable" in capsys.readouterr().err
    finally:
        config.get_settings.cache_clear()


def test_create_admin_with_stdin_password(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    name = f"{PREFIX}cliadmin"
    monkeypatch.setattr(sys, "stdin", io.StringIO("clave-por-stdin-123\n"))
    try:
        assert main(["create-admin", "--username", name, "--password-stdin"]) == 0
        out = capsys.readouterr().out
        assert name in out
        assert "clave-por-stdin-123" not in out  # a given password is never echoed
        # Second time fails cleanly (duplicate), --if-none is a no-op when admins exist.
        monkeypatch.setattr(sys, "stdin", io.StringIO("clave-por-stdin-123\n"))
        assert main(["create-admin", "--username", name, "--password-stdin"]) == 1
        assert main(["create-admin", "--username", f"{PREFIX}other", "--if-none"]) == 0
        assert "no se creó otro" in capsys.readouterr().out
    finally:
        cleanup(settings)


def test_unknown_module_is_a_clear_startup_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ztnms.core import config

    monkeypatch.setenv("ZTNMS_MODULES", "about,nope")
    config.get_settings.cache_clear()
    try:
        assert main(["check-ready"]) == 2
        assert "nope" in capsys.readouterr().err
    finally:
        config.get_settings.cache_clear()
