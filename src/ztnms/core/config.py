"""Application settings, loaded only from ``ZTNMS_*`` environment variables (or a ``.env`` file)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Role(StrEnum):
    API = "api"
    POLLER = "poller"
    TRAPD = "trapd"
    WORKER = "worker"
    MIGRATE = "migrate"


class Environment(StrEnum):
    DEV = "dev"
    PROD = "prod"


class AIBackend(StrEnum):
    NONE = "none"
    OLLAMA = "ollama"
    API = "api"


Port = Annotated[int, Field(ge=1, le=65535)]


@dataclass(frozen=True, slots=True)
class Shard:
    """Poller shard ``index`` of ``total``, parsed from ``"index/total"``."""

    index: int
    total: int


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ZTNMS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    role: Role = Role.API
    env: Environment = Environment.DEV
    log_level: str = "INFO"

    db_host: str = "localhost"
    db_port: Port = 5432
    db_name: str = "ztnms"
    db_user: str = "ztnms"
    db_password: SecretStr = SecretStr("")

    secret_key: SecretStr = SecretStr("")

    # role without superuser that ``ztnms migrate`` creates for the services (both or neither)
    db_app_user: str = ""
    db_app_password: SecretStr = SecretStr("")

    web_port: Port = 8480

    poller_max_inflight: int = Field(default=500, ge=1)
    poller_spread_starts: bool = True
    # Idle SNMP clients kept per shard. Unset = automatic: the shard's destinations plus a margin
    # (never below 128). A cache smaller than the destinations is evicted in a cycle and every read
    # rebuilds its engine (measured: 3.7x the CPU at 1000 nodes). 0 turns the cache off.
    poller_snmp_cache_size: int | None = Field(default=None, ge=0, le=4096)
    poller_snmp_cache_idle_s: int = Field(default=180, ge=1)
    poller_per_node: int = Field(default=1, ge=1)
    poller_cli_sessions: int = Field(default=5, ge=1)  # simultaneous CLI reads of items (C2)
    # a CLI job waits at most this long for a CLI slot, then it is recorded as an error of its own
    poller_cli_wait_s: float = Field(default=60.0, gt=0)
    poller_timeout_s: float = Field(default=3.0, gt=0)
    poller_retries: int = Field(default=1, ge=0)
    # backoff of targets with no SNMP answer (ADR-080): silent reads before it starts (>= 2) and
    # the longest gap in cycles (1 = off)
    poller_backoff_after: int = Field(default=3, ge=2, le=100)
    poller_backoff_max_cycles: int = Field(default=8, ge=1, le=64)
    poller_shard: str = "0/1"
    # poller shards the deployment runs (0 = learn it from the cycles); lets the health view
    # expect a shard that has never reported
    poller_shards_total: int = Field(default=0, ge=0, le=64)

    trap_port: Port = 1162
    trap_bind: str = "0.0.0.0"  # noqa: S104 - the receiver must listen on the management network
    trap_dedup_s: int = Field(
        default=30, ge=0, le=3600
    )  # identical traps inside this window count up
    trap_rejected_per_source_min: int = Field(default=20, ge=1)  # events kept per untrusted source
    trap_rejected_global_min: int = Field(default=200, ge=1)  # ... and in total, per minute
    trap_queue_max: int = Field(default=50000, ge=100)  # datagrams waiting to be processed
    trap_ingress_per_source_min: int = Field(default=2400, ge=1, le=12000)
    trap_ingress_global_min: int = Field(default=12000, ge=1, le=60000)
    loop_trap_profiles: dict[str, dict[str, str]] = Field(default_factory=dict)

    # Discovery budget CEILINGS (ADR-031 D4): policies can only lower them.
    discovery_max_pdus: int = Field(default=2000, ge=10)
    discovery_max_seconds: int = Field(default=120, ge=5)
    discovery_max_parallel: int = Field(default=20, ge=1)
    discovery_max_repetitions: int = Field(default=25, ge=1, le=100)

    # CLI (SSH/Telnet, read-only) limits (ARCHITECTURE 5.1, ADR-033).
    cli_connect_timeout_s: float = Field(default=10.0, gt=0)
    cli_command_timeout_s: float = Field(default=30.0, gt=0)
    cli_max_sessions: int = Field(default=8, ge=1)
    cli_per_node: int = Field(default=1, ge=1)
    status_check_s: int = Field(default=300, ge=30)
    # POP map tiles (images, loaded by the browser). Empty = no base map: only the points are drawn.
    map_tile_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    rediscovery_interval_s: int = Field(default=86400, ge=0)  # 0 = only on demand (M10)
    event_retention_days: int = Field(default=90, ge=1)
    alert_retention_days: int = Field(default=365, ge=7)
    # Optional ntfy notification (M7): off unless BOTH url and topic are set. Counts only.
    ntfy_url: str = ""
    ntfy_topic: str = ""
    ntfy_token: SecretStr = SecretStr("")
    ntfy_min_interval_s: int = Field(default=300, ge=30)
    # Excel import (M8): limits of an uploaded workbook and how many onboardings run at once.
    import_max_mb: int = Field(default=20, ge=1, le=200)
    import_max_rows: int = Field(default=50_000, ge=100, le=500_000)
    import_discovery_concurrency: int = Field(default=5, ge=1, le=100)
    # Links inferred from interface descriptions (ADR-041): which text to read and how often.
    descriptor_pattern: str = r"(?<![A-Za-z0-9])([A-Za-z]{1,6}[0-9]{1,5})(?![A-Za-z0-9])"
    descriptor_fields: str = "alias,descr"
    descriptor_every_s: int = Field(default=3600, ge=60)
    # Topology link colours: Rx below the warning level = degraded (orange); below the dead level
    # there is no light and the link counts as broken (red), like an operStatus down.
    topology_rx_warn_dbm: float = Field(default=-25.0, le=0)
    topology_rx_dead_dbm: float = Field(default=-35.0, le=0)

    # Comma-separated active modules (ARCHITECTURE section 3.1).
    modules: str = (
        "about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,"
        "validators,poller,alerting,ai"
    )

    web_bind: str = "0.0.0.0"  # noqa: S104 - the web UI is meant to be reachable on the LAN
    web_https: bool = False  # mark the session cookie Secure (behind an HTTPS reverse proxy)
    session_idle_min: int = Field(default=480, ge=5)
    docs_max_mb: int = Field(default=200, ge=1, le=1024)
    audit_retention_days: int = Field(default=365, ge=30)

    # zt-backup service (shown by the web; the service reads the same variables).
    backup_time: str = Field(default="02:30", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    backup_keep: int = Field(default=7, ge=1, le=999)
    backup_dir: str = "./backups"
    tz: str = "UTC"

    retention_raw_days: int = Field(default=30, ge=1)
    retention_1h_days: int = Field(default=365, ge=1)

    ai_enabled: bool = False
    ai_backend: AIBackend = AIBackend.NONE
    ai_ollama_url: str = ""
    ai_embed_model: str = ""
    # the assistant's agent (ADR-081): chat model and the time one model turn may take
    ai_model: str = Field(default="", max_length=100, pattern=r"^[A-Za-z0-9._:/-]*$")
    ai_timeout_s: float = Field(default=180.0, ge=1, le=900)
    # Land on the proactive briefing after signing in (only with the ``ai`` module loaded). Off by
    # default: sign-in opens the network state, which includes the same summary.
    ai_briefing_on_login: bool = False
    # CPU threads for the model server; 0 = let the server choose (it may pick every vCPU)
    ai_num_thread: int = Field(default=0, ge=0, le=256)

    @field_validator("log_level")
    @classmethod
    def _check_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid log level: {value!r}")
        return level

    @field_validator("descriptor_pattern")
    @classmethod
    def _check_descriptor_pattern(cls, value: str) -> str:
        import re

        if not value or len(value) > 300:
            raise ValueError("ZTNMS_DESCRIPTOR_PATTERN must be 1..300 characters")
        if re.search(r"\([^)]*[+*][^)]*\)\s*[+*{]", value):  # nested quantifiers: catastrophic
            raise ValueError("ZTNMS_DESCRIPTOR_PATTERN has nested quantifiers (unsafe)")
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"ZTNMS_DESCRIPTOR_PATTERN is not a valid regex: {exc}") from None
        return value

    @field_validator("descriptor_fields")
    @classmethod
    def _check_descriptor_fields(cls, value: str) -> str:
        fields = [f.strip() for f in value.split(",") if f.strip()]
        if not fields or any(f not in {"alias", "descr"} for f in fields):
            raise ValueError("ZTNMS_DESCRIPTOR_FIELDS: use alias, descr or both (comma separated)")
        return ",".join(fields)

    @field_validator("poller_shard")
    @classmethod
    def _check_shard(cls, value: str) -> str:
        parse_shard(value)
        return value

    @property
    def shard(self) -> Shard:
        return parse_shard(self.poller_shard)

    @property
    def module_names(self) -> tuple[str, ...]:
        from ztnms.core.modules import parse_module_list

        return parse_module_list(self.modules)

    @property
    def database_url(self) -> URL:
        """SQLAlchemy async URL (asyncpg). Rendering it hides the password by default."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


def parse_shard(value: str) -> Shard:
    """Parse ``"index/total"`` (e.g. ``"0/1"``) into a :class:`Shard`."""
    try:
        index_s, total_s = value.split("/")
        index, total = int(index_s), int(total_s)
    except ValueError as exc:
        raise ValueError(f"shard must look like 'index/total', got {value!r}") from exc
    if total < 1 or not 0 <= index < total:
        raise ValueError(f"shard index must be in [0, total), got {value!r}")
    return Shard(index, total)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings (cached). Tests build :class:`Settings` directly instead."""
    return Settings()
