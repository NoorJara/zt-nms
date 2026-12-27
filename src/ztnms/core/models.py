"""Core ORM models: users, sessions, documents, module state, operational settings.

ARCHITECTURE section 6.7. Module tables live in each module's own migrations branch.
"""

from __future__ import annotations

import unicodedata
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, REGCONFIG, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from ztnms.core.db import Base


class AppUser(Base):
    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))  # argon2id
    role: Mapped[str] = mapped_column(String(16))  # UserRole value
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    language: Mapped[str | None] = mapped_column(String(8))  # interface language; None = browser's
    full_name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254))


class UserSession(Base):
    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 hex of cookie token
    csrf_token: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))


class Document(Base):
    __tablename__ = "document"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    # Deferred: listing documents never loads their content.
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Applicability (ADR-020): which equipment and software the document is about.
    vendor: Mapped[str | None] = mapped_column(String(64))
    family: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    sw_version: Mapped[str | None] = mapped_column(String(64))
    doc_type: Mapped[str] = mapped_column(String(24), default="other", server_default="other")
    language: Mapped[str] = mapped_column(String(8), default="auto", server_default="auto")
    # Text extraction (worker): pending | processing | done | ocr | error | unsupported
    extract_status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending", index=True
    )
    extract_error: Mapped[str | None] = mapped_column(Text)
    pages: Mapped[int | None] = mapped_column(Integer)
    ocr_pages: Mapped[int | None] = mapped_column(Integer)
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentPage(Base):
    """Extracted text of one page (or section) of a document, for full-text search and citations."""

    __tablename__ = "document_page"
    __table_args__ = (
        UniqueConstraint("document_id", "page_no", name="uq_document_page_doc_page"),
        Index("ix_document_page_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id", ondelete="CASCADE"))
    page_no: Mapped[int] = mapped_column(Integer)
    label: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str | None] = mapped_column(String(500))  # section title (.chm topic path)
    text: Mapped[str] = mapped_column(Text)
    ocr: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # PostgreSQL regconfig of the document language (core.doc_index.ts_config_for).
    ts_config: Mapped[str] = mapped_column(
        REGCONFIG, default="ztnms_simple", server_default="ztnms_simple"
    )
    # Generated by PostgreSQL (migration 0007, GIN index); never written by the application.
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector(ts_config, translate(text, '<>', '\u2039\u203a'))", persisted=True),
        deferred=True,
    )


class ModuleState(Base):
    __tablename__ = "module_state"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[str] = mapped_column(String(32))
    enabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AppSetting(Base):
    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    description: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# --- inventory (M2) -------------------------------------------------------------------------------


class SnmpCredential(Base):
    """Reusable SNMP credential profile (v2c community or v3 USM user). Secrets are encrypted."""

    __tablename__ = "snmp_credential"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    version: Mapped[str] = mapped_column(String(8))  # v2c | v3
    username: Mapped[str | None] = mapped_column(String(32))
    security_level: Mapped[str | None] = mapped_column(String(16))
    auth_protocol: Mapped[str | None] = mapped_column(String(16))
    priv_protocol: Mapped[str | None] = mapped_column(String(16))
    context_name: Mapped[str | None] = mapped_column(String(32))
    # Fernet(JSON {"community"} | {"auth_key", "priv_key"}); never logged, never shown.
    secret_enc: Mapped[bytes] = mapped_column(LargeBinary)
    use_for_traps: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CliCredential(Base):
    """Reusable CLI (SSH/Telnet) credential: user + password (+ enable). Secrets are encrypted."""

    __tablename__ = "cli_credential"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    username: Mapped[str] = mapped_column(String(64))
    # Fernet(JSON {"password", "enable"}); never logged, never shown.
    secret_enc: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConsoleServer(Base):
    """A console (terminal) server of the SAFE network: one TCP port per serial line (ADR-094).

    ``method`` is how zt-nms reaches a line: ``ssh`` (the server authenticates with ``credential``,
    its host key is verified per node and line) or ``telnet`` (a raw reverse-Telnet line)."""

    __tablename__ = "console_server"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    host: Mapped[str] = mapped_column(String(255))
    method: Mapped[str] = mapped_column(String(8))  # ssh | telnet
    credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("cli_credential.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NodeDiagnosis(Base):
    """One diagnosis of a node (ADR-095): what was tried, by which route, and what it showed.

    ``alert_id`` ties an automatic diagnosis to its alarm EPISODE: a resolved alarm that opens again
    is a new alert row, hence a new diagnosis; re-evaluations of the same alert never add a second
    one (unique index). ``origin`` is ``alarm`` (the worker, web closed), ``chat`` or ``api``."""

    __tablename__ = "node_diagnosis"
    __table_args__ = (
        Index(
            "uq_node_diagnosis_alert",
            "alert_id",
            unique=True,
            postgresql_where=text("alert_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"), index=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alert.id", ondelete="CASCADE"))
    origin: Mapped[str] = mapped_column(String(8))  # alarm | chat | api
    goal: Mapped[str] = mapped_column(String(16), default="full", server_default="full")
    trigger: Mapped[str | None] = mapped_column(String(8))  # snmp | icmp: what opened the alarm
    trigger_detail: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(8), index=True)  # pending|running|done|failed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    checks: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    reached_by: Mapped[str | None] = mapped_column(String(16))  # snmp | ssh | telnet | safe
    node_state: Mapped[str | None] = mapped_column(String(16))  # operational | unknown
    conclusion: Mapped[str | None] = mapped_column(Text)


class CliCredentialLink(Base):
    """Ordered use of named CLI credential sets by a node, a site or the default (ADR-034).

    The engine tries a scope's credentials in ``position`` order and moves to the next only when
    authentication fails. ``scope_id`` is 0 for the default.
    """

    __tablename__ = "cli_credential_link"
    __table_args__ = (
        UniqueConstraint("scope", "scope_id", "credential_id", name="uq_cli_credential_link"),
        Index("ix_cli_credential_link_scope", "scope", "scope_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(8))  # node | site | default
    scope_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    credential_id: Mapped[int] = mapped_column(ForeignKey("cli_credential.id", ondelete="RESTRICT"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class BatchCustomItem(Base):
    """An item defined on the import preview for the nodes of a batch (applied when each node's
    discovery ends, to the nodes whose catalog lacks ``gap_category``)."""

    __tablename__ = "batch_custom_item"
    __table_args__ = (UniqueConstraint("batch", "name", name="uq_batch_custom_item_batch_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(80))
    oid: Mapped[str] = mapped_column(String(255))
    value_type: Mapped[str] = mapped_column(String(16))
    unit: Mapped[str | None] = mapped_column(String(16))
    interval_s: Mapped[int] = mapped_column(Integer, default=300, server_default="300")
    gap_category: Mapped[str | None] = mapped_column(String(16))
    verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    verified_value: Mapped[str | None] = mapped_column(String(120))
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NodeType(Base):
    """Editable list of node types (``node.tipo`` references ``code``)."""

    __tablename__ = "node_type"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    label: Mapped[str] = mapped_column(String(80))
    sort: Mapped[int] = mapped_column(Integer, default=100, server_default="100")


class PopType(Base):
    """Editable list of POP types (``site.tipo`` references ``code``)."""

    __tablename__ = "pop_type"

    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    label: Mapped[str] = mapped_column(String(80))
    sort: Mapped[int] = mapped_column(Integer, default=100, server_default="100")


class NemonicoRule(Base):
    """How to extract a POP mnemonic from a hostname for devices of a vendor/role (ADR-037/040).

    Editable data: the engine (``core/nemonico_rules.py``) is generic. ``strategy``:
    ``last_segment`` (N-th hostname segment from the end), ``regex`` (group ``pop``) or
    ``column_only`` (the hostname does not carry the POP: it must come from a file column).
    """

    __tablename__ = "nemonico_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    name: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    match_vendor: Mapped[str | None] = mapped_column(String(64))
    match_role: Mapped[str | None] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(16))
    separator: Mapped[str] = mapped_column(String(4), default="-", server_default="-")
    segment_from_end: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    pattern: Mapped[str | None] = mapped_column(String(200))
    validate_pattern: Mapped[str] = mapped_column(
        String(200), default="^[A-Z]{1,6}[0-9]{1,5}$", server_default="^[A-Z]{1,6}[0-9]{1,5}$"
    )
    notes: Mapped[str | None] = mapped_column(String(300))


class Site(Base):
    """A site. In the UI and the API it is called POP (ADR-037); the table keeps its name."""

    __tablename__ = "site"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    # POP (ADR-037): a site is a physical point of presence identified by a unique mnemonic
    nemonico: Mapped[str | None] = mapped_column(String(20), unique=True)
    tipo: Mapped[str | None] = mapped_column(
        ForeignKey("pop_type.code", onupdate="CASCADE", ondelete="RESTRICT")
    )
    region: Mapped[str | None] = mapped_column(String(120))
    direccion: Mapped[str | None] = mapped_column(String(300))
    comuna: Mapped[str | None] = mapped_column(String(100))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    snmp_credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("snmp_credential.id", ondelete="RESTRICT")
    )
    cli_method: Mapped[str | None] = mapped_column(String(8))
    cli_port: Mapped[int | None] = mapped_column(Integer)
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConsoleLine(Base):
    """A serial line in use, or not yet known to be free (ADR-099). One row per (server, port)."""

    __tablename__ = "console_line"

    line_key: Mapped[str] = mapped_column(String(300), primary_key=True)
    token: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(12))  # active | unconfirmed
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Node(Base):
    __tablename__ = "node"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    origin: Mapped[str] = mapped_column(
        String(16), default="discovered", server_default="discovered"
    )
    verification: Mapped[str] = mapped_column(
        String(16), default="confirmed", server_default="confirmed"
    )
    site_id: Mapped[int] = mapped_column(ForeignKey("site.id", ondelete="RESTRICT"), index=True)
    mgmt_ip: Mapped[str] = mapped_column(INET, unique=True)
    sys_name: Mapped[str | None] = mapped_column(String(255))
    # The name the operator gave the node (add-node form); the UI prefers it to ``sys_name``.
    display_name: Mapped[str | None] = mapped_column(Text)
    sys_object_id: Mapped[str | None] = mapped_column(String(255))
    vendor: Mapped[str | None] = mapped_column(String(64))
    family: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    os: Mapped[str | None] = mapped_column(String(64))
    os_version: Mapped[str | None] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16))
    profile_id: Mapped[str | None] = mapped_column(String(64))
    snmp_credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("snmp_credential.id", ondelete="RESTRICT"), index=True
    )
    # Tried when the primary credential does not answer (the one that answers becomes primary).
    snmp_credential_alt_id: Mapped[int | None] = mapped_column(
        ForeignKey("snmp_credential.id", ondelete="SET NULL")
    )
    safe_ip: Mapped[str | None] = mapped_column(INET, index=True)  # informational (admin network)
    tipo: Mapped[str | None] = mapped_column(
        ForeignKey("node_type.code", onupdate="CASCADE", ondelete="RESTRICT")
    )  # ATN | ACSR | R6K | PE | OTRO: informs and filters, no template
    cli_method: Mapped[str | None] = mapped_column(String(8))
    cli_port: Mapped[int | None] = mapped_column(Integer)
    # SAFE console (ADR-094): the console server this node's serial line hangs from and the TCP
    # port of that line. Both or none.
    console_server_id: Mapped[int | None] = mapped_column(
        ForeignKey("console_server.id", ondelete="RESTRICT"), index=True
    )
    console_port: Mapped[int | None] = mapped_column(Integer)
    # The ONLY credential that may be sent down that line (ADR-098); never the management chain.
    console_credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("cli_credential.id", ondelete="SET NULL")
    )
    # The exact name the prompt must show when it is not the discovered sysName (ADR-099, admin).
    console_expected_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="new", server_default="new")
    # Reachability (ADR-033 D1): up | down | warning | unmonitored. Written by the status check.
    mon_status: Mapped[str] = mapped_column(
        String(16), default="unmonitored", server_default="unmonitored", index=True
    )
    mon_status_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mon_last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mon_uptime_ticks: Mapped[int | None] = mapped_column(BigInteger)
    mon_fail_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    mon_detail: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_discovery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Operator's vendor/model hint (ADR-025): checked against the fingerprint.
    hint_vendor: Mapped[str | None] = mapped_column(String(64))
    hint_model: Mapped[str | None] = mapped_column(String(128))
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    @property
    def is_internal(self) -> bool:
        """The internal node ``zt-nms-self`` (the system's own metrics), not a network node."""
        return self.origin == "internal"

    @property
    def shown_name(self) -> str | None:
        """The operator's name, else the sysName unless it is a placeholder (``<private>``)."""
        from ztnms.core.names import clean_name

        return (
            clean_name(self.display_name)
            or clean_name((self.attrs or {}).get("given_name"))  # an older import kept it here
            or clean_name(self.sys_name)
        )

    @property
    def discovered_name(self) -> str | None:
        """The device's own sysName when it is a real name (not a placeholder)."""
        from ztnms.core.names import clean_name

        return clean_name(self.sys_name)

    @property
    def console_reference(self) -> tuple[str | None, str, bool]:
        """What this node's console line is expected to be (ADR-102): ``(name, where it comes
        from, can a prompt show it)``. The exact name an administrator set, else the node's name
        in the inventory, else the discovered sysName."""
        from ztnms.core.names import clean_name

        for name, source in (
            ((self.console_expected_name or "").strip(), "nombre exacto configurado en Avanzado"),
            (
                clean_name(self.display_name) or clean_name((self.attrs or {}).get("given_name")),
                "nombre del nodo en inventario",
            ),
            (self.discovered_name, "sysName descubierto"),
        ):
            if name:
                usable = len(name) >= 3 and not any(
                    c.isspace() or c in "<>#" or unicodedata.category(c)[0] == "C" for c in name
                )
                return name, source, usable
        return None, "", False

    @property
    def console_warning(self) -> str:
        """What the operator has to know about this name when the node has a console line."""
        if self.console_server_id is None:
            return ""
        if self.console_expected_name:
            if self.console_reference[2]:
                return ""
            return (
                "El nombre exacto configurado no puede ser el de un prompt (espacios, caracteres "
                "invisibles, <, >, # o menos de 3): la línea queda pendiente. Corríjalo en "
                "Avanzado."
            )
        name, source, usable = self.console_reference
        if name is None:
            return (
                "No hay identidad de referencia para la consola SAFE: la línea queda pendiente "
                "de verificación y no se abre."
            )
        if not usable:
            return (
                f"El nombre «{name}» ({source}) no puede usarse para verificar el prompt "
                "(espacios, <, >, #, caracteres invisibles o menos de 3): la línea queda "
                "pendiente. Cambie el nombre o configure el nombre exacto en Avanzado."
            )
        from ztnms.core.names import clean_name

        if not clean_name(self.display_name) and clean_name((self.attrs or {}).get("given_name")):
            return (
                f"La consola esperará «{name}», un nombre heredado de una importación anterior, "
                "no el sysName descubierto."
            )
        return ""

    @property
    def name_pending(self) -> bool:
        """No valid name yet (neither the operator's nor a discovered sysName): the screens show
        the IP and say «nombre pendiente»."""
        return self.shown_name is None

    @property
    def label(self) -> str:
        """What the UI calls this node: the operator's name, else sysName, else the IP."""
        return self.shown_name or str(self.mgmt_ip)


class Policy(Base):
    """How and when to collect, inherited global -> site -> role -> node (ARCHITECTURE 4.8).

    ``settings`` is validated by ``core.policy.PolicySettings``: never lists of OIDs or metrics.
    """

    __tablename__ = "policy"
    __table_args__ = (
        Index("uq_policy_global", "scope", unique=True, postgresql_where="scope = 'global'"),
        Index("uq_policy_site", "site_id", unique=True),
        Index("uq_policy_role", "role", unique=True),
        Index("uq_policy_node", "node_id", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(8))  # global | site | role | node
    site_id: Mapped[int | None] = mapped_column(ForeignKey("site.id", ondelete="CASCADE"))
    role: Mapped[str | None] = mapped_column(String(16))
    node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class NodeCandidate(Base):
    """A node proposed by some source (bulk add now; range scan, LLDP, connectors later)."""

    __tablename__ = "node_candidate"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch: Mapped[str] = mapped_column(String(36), index=True)
    source: Mapped[str] = mapped_column(String(16))  # manual | bulk | scan | lldp | connector
    line_no: Mapped[int | None] = mapped_column(Integer)
    mgmt_ip: Mapped[str | None] = mapped_column(INET)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(
        String(16), index=True
    )  # pending|rejected|added|invalid|duplicate
    problem: Mapped[str | None] = mapped_column(Text)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="SET NULL"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportUpload(Base):
    """Cells of an uploaded workbook while the operator maps its columns (the file itself is never
    stored). Deleted when the preview is built; stale ones are purged on the next upload."""

    __tablename__ = "import_upload"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sheet: Mapped[str] = mapped_column(String(120))
    columns: Mapped[list[str]] = mapped_column(JSONB)
    rows: Mapped[list[list[str]]] = mapped_column(JSONB)
    row_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SystemStat(Base):
    """A JSON snapshot a process writes about itself (e.g. the trap receiver's counters)."""

    __tablename__ = "system_stat"
    __table_args__ = (Index("ix_system_stat_source_at", "source", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class TopologyLink(Base):
    """A link inferred from an interface description (ADR-041); derived data, confidence < 1.

    ``kind``: ``descriptor`` (any port) or ``transport`` (the port has radio readings, M11)."""

    __tablename__ = "topology_link"
    __table_args__ = (
        UniqueConstraint("node_id", "local_if", "remote_site_id", "kind", name="uq_topology_link"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"), index=True)
    local_if: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="descriptor", server_default="descriptor")
    remote_site_id: Mapped[int] = mapped_column(
        ForeignKey("site.id", ondelete="CASCADE"), index=True
    )
    remote_node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="SET NULL"))
    source_field: Mapped[str] = mapped_column(String(8))
    evidence: Mapped[str] = mapped_column(String(255))
    matched: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ImportJob(Base):
    """A confirmed mapped import running in the background (progress for the web page)."""

    __tablename__ = "import_job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(
        String(12), default="queued", server_default="queued", index=True
    )
    phase: Mapped[str] = mapped_column(String(12), default="create", server_default="create")
    discover: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    done: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    nodes_created: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    to_discover: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    discover_cursor: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    discovered: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    message: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NodeStage(Base):
    """State of one onboarding pipeline stage for one node (ARCHITECTURE 4.9). It is also the queue:
    the worker claims ``pending`` rows with ``FOR UPDATE SKIP LOCKED``."""

    __tablename__ = "node_stage"

    node_id: Mapped[int] = mapped_column(
        ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
    )
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    # pending | running | ok | failed | skipped | blocked
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reason: Mapped[str | None] = mapped_column(Text)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class NodeComponent(Base):
    """Something a node really has (interface, optic, CPU, sensor, peer, PW...). A component that
    disappears is closed (``valid_to``), never deleted: history for re-discovery and the AI."""

    __tablename__ = "node_component"
    __table_args__ = (
        Index(
            "uq_node_component_current",
            "node_id",
            "kind",
            "key",
            unique=True,
            postgresql_where="valid_to IS NULL",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    key: Mapped[str] = mapped_column(String(255))  # stable identity (ifName, entity name, peer...)
    snmp_index: Mapped[str | None] = mapped_column(String(128))  # current table index
    name: Mapped[str | None] = mapped_column(String(255))
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CatalogItem(Base):
    """One thing that can be monitored on THIS node, as discovered (ARCHITECTURE 4.4)."""

    __tablename__ = "catalog_item"
    __table_args__ = (
        UniqueConstraint(
            "node_id", "metric_key", "instance", name="uq_catalog_item_node_id_metric_key_instance"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[int | None] = mapped_column(
        ForeignKey("node_component.id", ondelete="SET NULL")
    )
    category: Mapped[str] = mapped_column(String(16))  # base|interfaces|optics|protocols|mpls|lldp
    metric_key: Mapped[str] = mapped_column(String(64))
    instance: Mapped[str] = mapped_column(String(255), default="", server_default="")
    oid: Mapped[str] = mapped_column(String(255))
    value_type: Mapped[str] = mapped_column(String(16))  # gauge | counter32 | counter64 | enum
    unit: Mapped[str | None] = mapped_column(String(16))
    # discovery: found by the discovery; custom: an OID the operator defined
    origin: Mapped[str] = mapped_column(String(10), default="discovery", server_default="discovery")
    recommended: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    suggested_interval_s: Mapped[int] = mapped_column(Integer)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class MonitoredItem(Base):
    """A catalog item chosen for monitoring (polled from M8)."""

    __tablename__ = "monitored_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    catalog_item_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_item.id", ondelete="CASCADE"), unique=True
    )
    interval_s: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    origin: Mapped[str] = mapped_column(String(8))  # auto | manual
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    thresholds_override: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Last reading, written by the poller (M6) so pages need not query the hypertable.
    last_value: Mapped[float | None] = mapped_column(Float)
    last_text: Mapped[str | None] = mapped_column(String(64))  # state name for enums
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(200))
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    poll_slot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MonitoringPolicy(Base):
    """A saved selection of WHAT to activate (M10): rules over catalog categories, never lists of
    OIDs or metrics (ADR-024). Distinct from ``Policy`` (HOW and WHEN to collect)."""

    __tablename__ = "monitoring_policy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    collection: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, server_default="{}")
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MonitoringPolicyRule(Base):
    __tablename__ = "monitoring_policy_rule"
    __table_args__ = (UniqueConstraint("policy_id", "category", name="uq_mp_rule_policy_category"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("monitoring_policy.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(16))
    match: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    interval_s: Mapped[int | None] = mapped_column(Integer)


class MonitoringPolicyBinding(Base):
    """Where a policy applies by itself: vendor | pop | role | node."""

    __tablename__ = "monitoring_policy_binding"
    __table_args__ = (
        UniqueConstraint("policy_id", "scope_type", "scope_value", name="uq_mp_binding_scope"),
        Index("ix_mp_binding_scope", "scope_type", "scope_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("monitoring_policy.id", ondelete="CASCADE"))
    scope_type: Mapped[str] = mapped_column(String(8))
    scope_value: Mapped[str] = mapped_column(String(64))
    # who decided this policy applies here (ADR-107); NULL: saved before it was recorded
    authorized_by: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_mp_binding_authorized_by")
    )
    authorized_name: Mapped[str | None] = mapped_column(String(64))
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    """Append-only record of who did what (ADR-023). A trigger rejects UPDATE/DELETE/TRUNCATE except
    the retention purge (``core.audit.purge``). ``before``/``after`` never hold secrets."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    user_id: Mapped[int | None] = mapped_column(Integer)  # no FK: entries outlive users
    username: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(INET)
    action: Mapped[str] = mapped_column(String(64), index=True)
    object_type: Mapped[str | None] = mapped_column(String(32))
    object_id: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class BackupRun(Base):
    """One database backup made by the ``zt-backup`` service (ADR-027 D2).

    The web only inserts ``requested`` rows ("respaldar ahora"); ``zt-backup`` (pg_dump in the
    database image) runs them and the daily schedule, and prunes old files (status ``pruned``).
    """

    __tablename__ = "backup_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # scheduled | manual
    status: Mapped[str] = mapped_column(String(16), index=True)  # requested|running|ok|error|pruned
    scheduled_for: Mapped[date | None] = mapped_column(Date, unique=True)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    filename: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(Text)


# --- M5: LLDP neighbourhoods (by CLI only, ADR-033) and operational events -----------------------


class LldpNeighbor(Base):
    """One LLDP neighbour seen by the CLI of ``node_id`` on ``local_if``. Never deleted: a neighbour
    that stops appearing becomes ``stale`` (history for validators and the map)."""

    __tablename__ = "lldp_neighbor"
    __table_args__ = (
        UniqueConstraint(
            "node_id", "local_if", "remote_chassis_id", "remote_port_id", name="uq_lldp_neighbor"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"), index=True)
    local_if: Mapped[str] = mapped_column(String(128))
    remote_chassis_id: Mapped[str] = mapped_column(String(128))  # normalized MAC when it is one
    remote_port_id: Mapped[str] = mapped_column(String(255))
    remote_port_desc: Mapped[str | None] = mapped_column(String(255))
    remote_if: Mapped[str] = mapped_column(String(255))  # best interface name of the far end
    remote_sys_name: Mapped[str | None] = mapped_column(String(255))
    remote_mgmt_ip: Mapped[str | None] = mapped_column(INET)
    remote_node_id: Mapped[int | None] = mapped_column(
        ForeignKey("node.id", ondelete="SET NULL"), index=True
    )
    state: Mapped[str] = mapped_column(String(8), default="active", server_default="active")
    misses: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class Event(Base):
    """Operational event shown on the home panel (node added, discovery, status change...)."""

    __tablename__ = "event"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    kind: Mapped[str] = mapped_column(String(32), index=True)
    severity: Mapped[str] = mapped_column(String(8), default="info", server_default="info")
    node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class NodeCliReach(Base):
    """What the last real attempt to open a node's CLI found (ADR-110), with what it was obtained
    with (``stamp``): it stops counting when any of that changes. Its own table, so that writing a
    node's ``attrs`` can never erase it."""

    __tablename__ = "node_cli_reach"

    node_id: Mapped[int] = mapped_column(
        ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[str] = mapped_column(String(12))  # ok | auth | unreachable | hostkey
    stamp: Mapped[dict[str, Any]] = mapped_column(JSONB)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # when the attempt started


class CliSendGate(Base):
    """Always empty: a table lock on it orders password sends against configuration changes."""

    __tablename__ = "cli_send_gate"

    id: Mapped[int] = mapped_column(primary_key=True)


class NodeCliConsent(Base):
    """An admin's authorization to send a node's password over a route that cannot verify who gets
    it (ADR-111): Telnet, or a SAFE serial line. ``binding`` is what was authorized; database
    triggers clear it and bump ``rev`` when anything it covers changes."""

    __tablename__ = "node_cli_consent"

    node_id: Mapped[int] = mapped_column(
        ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)  # telnet | safe
    rev: Mapped[int] = mapped_column(Integer, default=0)  # only grows: see migration 0048
    binding: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    username: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SshHostKey(Base):
    """A SSH host key of a node's CLI (audit #1, ADR-050): ``trusted`` = verified by a trustworthy
    route (never by the connection itself), ``pending`` = observed and not verified, ``revoked`` =
    replaced by an approved key. The fingerprint is the SHA256 one (``SHA256:...``)."""

    __tablename__ = "ssh_host_key"
    __table_args__ = (
        UniqueConstraint("node_id", "scope", "port", "fingerprint", name="uq_ssh_host_key"),
        CheckConstraint("scope IN ('mgmt', 'console')", name="ck_ssh_host_key_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"), index=True)
    # mgmt = the device's own SSH; console = the console server seen on the node's SAFE line
    scope: Mapped[str] = mapped_column(String(8), default="mgmt", server_default="mgmt")
    port: Mapped[int] = mapped_column(Integer, default=22, server_default="22")
    key_type: Mapped[str] = mapped_column(String(40), default="", server_default="")
    fingerprint: Mapped[str] = mapped_column(String(80))
    public_key: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(10), index=True)  # trusted | pending | revoked
    source: Mapped[str] = mapped_column(String(16))  # observed | approved | import | lab
    note: Mapped[str | None] = mapped_column(String(200))
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PollerCycle(Base):
    """One scheduling cycle of a poller shard: the poller's own health (ADR-023, M6)."""

    __tablename__ = "poller_cycle"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    shard: Mapped[str] = mapped_column(String(16))
    nodes: Mapped[int] = mapped_column(Integer)
    items: Mapped[int] = mapped_column(Integer)
    samples: Mapped[int] = mapped_column(Integer)
    errors: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    lag_s: Mapped[float] = mapped_column(Float)


# --- M7: alert rules, alerts and labels (the append-only ``alert_event`` hypertable is raw SQL) --


class AlertRule(Base):
    """An operator-defined rule or override. Built-in defaults and vendor rules are YAML files."""

    __tablename__ = "alert_rule"
    __table_args__ = (
        Index("ix_alert_rule_metric", "metric_key", "scope_kind", "scope_id"),
        Index(
            "uq_alert_rule_batch_slot",
            "scope_value",
            "metric_key",
            "severity",
            "op",
            unique=True,
            postgresql_where=text("scope_kind = 'lote'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    metric_key: Mapped[str] = mapped_column(String(64))
    scope_kind: Mapped[str] = mapped_column(String(8), default="global", server_default="global")
    scope_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    scope_value: Mapped[str | None] = mapped_column(String(64))  # the batch code of scope «lote»
    op: Mapped[str] = mapped_column(String(12))  # gt | lt | not_healthy
    trigger: Mapped[float | None] = mapped_column(Float)
    recover: Mapped[float | None] = mapped_column(Float)
    for_s: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    severity: Mapped[str] = mapped_column(String(8))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # a batch threshold set on the import preview: ignored until the import is confirmed (audit #8)
    draft: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Alert(Base):
    """Current state of one alert: active -> acknowledged -> resolved. Everything that happened to
    it is in ``alert_event`` (append-only)."""

    __tablename__ = "alert"
    __table_args__ = (
        Index(
            "uq_alert_open_dedup",
            "dedup_key",
            unique=True,
            postgresql_where="state <> 'resolved'",
        ),
        Index("ix_alert_state", "state", "severity"),
        Index(  # M17 loop correlation (migration 0035)
            "ix_alert_loop_scope",
            text("(detail->>'loop_scope')"),
            text("last_seen_at DESC"),
            text("id DESC"),
            postgresql_where=text("rule_key = 'l2-correlation-v1'"),
        ),
        Index(
            "ix_alert_loop_due",
            "last_seen_at",
            postgresql_where=text("rule_key = 'l2-correlation-v1' AND state <> 'resolved'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(160))
    source: Mapped[str] = mapped_column(String(8))  # rule | trap
    rule_key: Mapped[str | None] = mapped_column(String(120))
    node_id: Mapped[int | None] = mapped_column(
        ForeignKey("node.id", ondelete="SET NULL"), index=True
    )
    item_id: Mapped[int | None] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(14), default="active", server_default="active")
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    value: Mapped[float | None] = mapped_column(Float)
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acked_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    root_cause: Mapped[str | None] = mapped_column(String(300))


class AlertLabel(Base):
    """Ack / root cause / note / false positive on an alert, with author and time."""

    __tablename__ = "alert_label"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alert.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(500), default="", server_default="")
    author: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DataSource(Base):
    """An external, read-only data source (M12, ADR-045). Configured from the web; the type says
    what it is (today only ``neo4j``). The secret is Fernet-encrypted and never shown or logged."""

    __tablename__ = "data_source"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(80), unique=True)
    uri: Mapped[str] = mapped_column(String(300))
    username: Mapped[str | None] = mapped_column(String(80))
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Names of labels, relationships and properties of the external graph (see datasources.schema).
    schema_map: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    cache_ttl_s: Mapped[int] = mapped_column(Integer, default=300, server_default="300")
    sync_interval_s: Mapped[int] = mapped_column(Integer, default=21600, server_default="21600")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Goes up with every change of address, user or password: an answer is accepted only if it
    # was asked under the generation the row still has (A -> B -> A does not bring it back).
    generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # never | ok | unreachable (the last test or sync)
    last_status: Mapped[str] = mapped_column(String(16), default="never", server_default="never")
    last_error: Mapped[str | None] = mapped_column(String(300))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AiBackendConfig(Base):
    """The assistant's model backend chosen from the web (M15, ADR-081 addendum): one row, ``id=1``.
    When the row exists it replaces the ``ZTNMS_AI_*`` variables; the API key is Fernet-encrypted
    and never shown, logged or audited."""

    __tablename__ = "ai_backend_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    backend: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    base_url: Mapped[str] = mapped_column(String(300), default="", server_default="")
    model: Mapped[str] = mapped_column(String(100), default="", server_default="")
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Explicit acknowledgement that evidence leaves the installation (external API only).
    external_ack_by: Mapped[str | None] = mapped_column(String(64))
    external_ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_error: Mapped[str | None] = mapped_column(String(300))


class LegacyImport(Base):
    """One import from another monitoring system (M14): the hosts and items it monitored, saved so
    the equivalent monitoring can be activated and audited. ``state``: saved | applied."""

    __tablename__ = "legacy_import"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(16))  # zabbix | prtg
    origin: Mapped[str] = mapped_column(
        String(8), default="file", server_default="file"
    )  # file | api
    site_id: Mapped[int | None] = mapped_column(ForeignKey("site.id", ondelete="SET NULL"))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    state: Mapped[str] = mapped_column(String(12), default="saved", server_default="saved")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_by: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class LegacyHost(Base):
    __tablename__ = "legacy_host"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    import_id: Mapped[int] = mapped_column(
        ForeignKey("legacy_import.id", ondelete="CASCADE"), index=True
    )
    reference: Mapped[str] = mapped_column(String(160))
    name: Mapped[str] = mapped_column(String(160))
    ip: Mapped[str | None] = mapped_column(String(45))
    status: Mapped[str] = mapped_column(String(12))  # ready | duplicate | conflict | rejected
    reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="SET NULL"))


class LegacyItem(Base):
    """An item or sensor of the source and its equivalence in zt-nms. ``state``: pending | matched |
    activated | already | no_node | no_match | ambiguous | unsupported."""

    __tablename__ = "legacy_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    host_id: Mapped[int] = mapped_column(
        ForeignKey("legacy_host.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(40), default="", server_default="")
    oid: Mapped[str | None] = mapped_column(String(256))
    interval_s: Mapped[int | None] = mapped_column(Integer)
    thresholds: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    unsupported_thresholds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    state: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")
    detail: Mapped[str] = mapped_column(String(300), default="", server_default="")
    catalog_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog_item.id", ondelete="SET NULL")
    )


class DataSourceCache(Base):
    """Answers of an external source, kept in PostgreSQL: a TTL cache of live queries and, when the
    worker wrote it, a periodic snapshot. A stale entry is still served (with its age) when the
    source does not answer."""

    __tablename__ = "data_source_cache"

    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_source.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    payload: Mapped[Any] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    origin: Mapped[str] = mapped_column(String(8), default="live", server_default="live")


class OidProbe(Base):
    """One run of «probar un OID en los seleccionados» from «Ver brechas» (ADR-065): what the
    operator proposed, the progress, and — once confirmed — the selection that was activated."""

    __tablename__ = "oid_probe"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch: Mapped[str | None] = mapped_column(String(36), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(80))
    oid: Mapped[str] = mapped_column(String(200))
    name_oid: Mapped[str | None] = mapped_column(
        String(200)
    )  # optional column that names instances
    value_type: Mapped[str] = mapped_column(String(8))
    unit: Mapped[str | None] = mapped_column(String(16))
    interval_s: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(12), default="queued", server_default="queued", index=True
    )  # queued | running | done | failed
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    done: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    message: Mapped[str | None] = mapped_column(String(300))
    selection: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    applied: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OidProbeResult(Base):
    """What one node answered to a probe: a status, the value(s) read and, for a table column, the
    instances found (index, OID, value and, when asked, a name)."""

    __tablename__ = "oid_probe_result"

    probe_id: Mapped[int] = mapped_column(
        ForeignKey("oid_probe.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[int] = mapped_column(
        ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
    )
    # pending | valid | absent | timeout | auth | no_credential | error
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending", index=True
    )
    message: Mapped[str | None] = mapped_column(String(400))
    is_table: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    instances: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    detected_type: Mapped[str | None] = mapped_column(String(24))
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TrapRule(Base):
    """Which received traps raise an alarm, and when (the operator's rule). ``definition`` holds
    the scope, conditions, grouping, threshold and recovery (``alerting.trap_rules.Definition``)."""

    __tablename__ = "trap_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    family: Mapped[str] = mapped_column(String(60), default="", server_default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    severity: Mapped[str] = mapped_column(String(8))
    trap_oid: Mapped[str] = mapped_column(String(255))
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_by: Mapped[str | None] = mapped_column(String(64))


class TrapRuleHit(Base):
    """One reception a rule considered. Unique per record of the event log: reprocessing it never
    counts twice."""

    __tablename__ = "trap_rule_hit"
    __table_args__ = (
        UniqueConstraint("rule_id", "event_id", name="uq_trap_rule_hit_event"),
        Index("ix_trap_rule_hit_group", "rule_id", "group_key", "event_time"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("trap_rule.id", ondelete="CASCADE"))
    event_id: Mapped[int] = mapped_column(BigInteger)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    node_id: Mapped[int | None] = mapped_column(Integer)
    group_key: Mapped[str] = mapped_column(String(200), default="", server_default="")
    kind: Mapped[str] = mapped_column(String(10))
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alert.id", ondelete="SET NULL"))
