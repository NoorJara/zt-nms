import pytest
from pydantic import ValidationError

from ztnms.core.config import AIBackend, Environment, Role, Settings, Shard, parse_shard


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for key in list(os.environ):
        if key.startswith("ZTNMS_"):
            monkeypatch.delenv(key)


def test_defaults() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.role is Role.API
    assert s.env is Environment.DEV
    assert s.web_port == 8480
    assert s.trap_port == 1162
    assert s.ai_enabled is False
    assert s.ai_backend is AIBackend.NONE
    assert s.shard == Shard(0, 1)


def test_reads_ztnms_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZTNMS_ROLE", "poller")
    monkeypatch.setenv("ZTNMS_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("ZTNMS_DB_PORT", "5433")
    monkeypatch.setenv("ZTNMS_POLLER_SHARD", "2/4")
    monkeypatch.setenv("ZTNMS_AI_ENABLED", "true")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.role is Role.POLLER
    assert s.db_port == 5433
    assert s.shard.index == 2
    assert s.shard.total == 4
    assert s.ai_enabled is True


def test_database_url_hides_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZTNMS_DB_PASSWORD", "s3cr3t")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    url = s.database_url
    assert url.drivername == "postgresql+asyncpg"
    assert url.password == "s3cr3t"
    assert "s3cr3t" not in str(url)
    assert "s3cr3t" not in repr(s)


@pytest.mark.parametrize("bad", ["", "1", "a/b", "1/1", "-1/2", "0/0"])
def test_parse_shard_rejects(bad: str) -> None:
    with pytest.raises(ValueError, match="shard"):
        parse_shard(bad)


def test_invalid_values_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZTNMS_ROLE", "nope")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_log_level_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZTNMS_LOG_LEVEL", "debug")
    assert Settings(_env_file=None).log_level == "DEBUG"  # type: ignore[call-arg]


def test_env_example_is_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every variable in .env.example must be a known setting and parse correctly."""
    from pathlib import Path

    example = Path(__file__).parents[2] / ".env.example"
    s = Settings(_env_file=example)  # type: ignore[call-arg]
    from ztnms.modules.mibdb.imports import MibdbSettings

    known = {f"ZTNMS_{name.upper()}" for name in Settings.model_fields}
    known |= {f"ZTNMS_MIBDB_{name.upper()}" for name in MibdbSettings.model_fields}
    declared = {
        line.split("=", 1)[0].strip()
        for line in example.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    # Consumed only by docker compose: published ports (DB, trap receiver), the /import folder,
    # the memory ceilings and the log rotation.
    assert declared - known == {
        "ZTNMS_API_MEM",
        "ZTNMS_WORKER_MEM",
        "ZTNMS_POLLER_MEM",
        "ZTNMS_TRAPD_MEM",
        "ZTNMS_LOG_MAX_SIZE",
        "ZTNMS_LOG_MAX_FILES",
        "ZTNMS_DB_HOST_PORT",
        "ZTNMS_MIBS_IMPORT_DIR",
        "ZTNMS_TRAP_HOST_PORT",
    }
    assert s.env is Environment.DEV
