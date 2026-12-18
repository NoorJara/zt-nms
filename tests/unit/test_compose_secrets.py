"""Secrets per service (ADR-059): each service of the product stack receives only the secrets its
function needs. ``.env`` is still the one file an operator edits; what a service does not need is
delivered empty by its ``environment`` (which wins over ``env_file``)."""

from pathlib import Path

import yaml
from pydantic import SecretStr

from ztnms.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))

# the secrets each ``ZTNMS_*`` application service needs (the table in the compose file)
NEEDS = {
    "zt-api": {"ZTNMS_DB_PASSWORD", "ZTNMS_SECRET_KEY"},
    "zt-worker": {"ZTNMS_DB_PASSWORD", "ZTNMS_SECRET_KEY", "ZTNMS_NTFY_TOKEN"},
    "zt-poller": {"ZTNMS_DB_PASSWORD", "ZTNMS_SECRET_KEY"},
    "zt-trapd": {"ZTNMS_DB_PASSWORD", "ZTNMS_SECRET_KEY"},
    "zt-migrate": {"ZTNMS_DB_PASSWORD", "ZTNMS_DB_APP_PASSWORD"},
}


def _secret_fields() -> set[str]:
    return {
        f"ZTNMS_{name.upper()}"
        for name, field in Settings.model_fields.items()
        if field.annotation is SecretStr
    }


def test_every_secret_of_the_settings_is_in_the_table() -> None:
    """A new secret setting forces a decision: who receives it."""
    union = set().union(*NEEDS.values())
    assert _secret_fields() == union


def test_each_service_is_delivered_empty_what_it_does_not_need() -> None:
    secrets = _secret_fields()
    for service, needs in NEEDS.items():
        env = COMPOSE["services"][service]["environment"]
        blanked = {k for k in secrets if k in env and env[k] == ""}
        assert blanked == secrets - needs, service
        for k in needs:
            assert env.get(k, None) != "", f"{service} must receive {k}"  # kept from .env


def test_the_services_connect_without_the_owner_and_migrate_as_the_owner() -> None:
    for service in set(NEEDS) - {"zt-migrate"}:
        env = COMPOSE["services"][service]["environment"]
        assert env["ZTNMS_DB_USER"].startswith("${ZTNMS_DB_APP_USER:-"), service
        assert env["ZTNMS_DB_PASSWORD"].startswith("${ZTNMS_DB_APP_PASSWORD:-"), service
    owner = COMPOSE["services"]["zt-migrate"]["environment"]
    assert owner["ZTNMS_DB_USER"] == "${ZTNMS_DB_USER}"
    assert owner["ZTNMS_DB_PASSWORD"] == "${ZTNMS_DB_PASSWORD}"


def test_the_app_services_still_read_the_env_file_and_the_backup_gets_only_the_database() -> None:
    for service in NEEDS:
        assert COMPOSE["services"][service]["env_file"] == ".env"
    backup = COMPOSE["services"]["zt-backup"]
    assert "env_file" not in backup  # explicit variables only
    assert set(backup["environment"]) >= {"ZTNMS_DB_PASSWORD"}
    assert not {k for k in backup["environment"] if "SECRET" in k or "NTFY" in k}
