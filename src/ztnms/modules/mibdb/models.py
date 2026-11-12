"""Tables of the ``mibdb`` module (its own Alembic branch). ARCHITECTURE section 6.2."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ztnms.core.db import Base


class MibModule(Base):
    """A compiled MIB module. ``origin``: builtin (shipped IETF set) or imported (installation)."""

    __tablename__ = "mib_module"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    origin: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))  # compiled | partial
    missing: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    last_updated: Mapped[str | None] = mapped_column(String(32))
    organization: Mapped[str | None] = mapped_column(Text)
    objects: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    compiled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MibObject(Base):
    """Every named node of a module: objects, identities, groups and textual conventions (TCs have
    no OID). Resolution uses the longest OID prefix (ARCHITECTURE section 6.2)."""

    __tablename__ = "mib_object"
    __table_args__ = (UniqueConstraint("module_id", "name", name="uq_mib_object_module_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    module_id: Mapped[int] = mapped_column(ForeignKey("mib_module.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(128))
    oid: Mapped[str | None] = mapped_column(String(255), index=True)
    kind: Mapped[str] = mapped_column(
        String(24)
    )  # objecttype, objectidentity, textualconvention...
    nodetype: Mapped[str | None] = mapped_column(String(16))  # scalar | table | row | column
    syntax_type: Mapped[str | None] = mapped_column(String(128))
    syntax_module: Mapped[str | None] = mapped_column(String(128))
    base_type: Mapped[str | None] = mapped_column(String(32))
    access: Mapped[str | None] = mapped_column(String(32))
    units: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str | None] = mapped_column(String(16))
    display_hint: Mapped[str | None] = mapped_column(String(64))
    enum_values: Mapped[dict[str, int] | None] = mapped_column(JSONB(none_as_null=True))
    index_cols: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    augments: Mapped[str | None] = mapped_column(String(260))
    description: Mapped[str | None] = mapped_column(Text)


class MibNotification(Base):
    __tablename__ = "mib_notification"
    __table_args__ = (
        UniqueConstraint("module_id", "name", name="uq_mib_notification_module_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    module_id: Mapped[int] = mapped_column(ForeignKey("mib_module.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(128))
    oid: Mapped[str] = mapped_column(String(255), index=True)
    objects: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    description: Mapped[str | None] = mapped_column(Text)


class MibSource(Base):
    """Imported MIB text (per installation, never shipped), with its last compilation result."""

    __tablename__ = "mib_source"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    module_name: Mapped[str] = mapped_column(String(128), unique=True)
    filename: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text, deferred=True)
    import_id: Mapped[int | None] = mapped_column(
        ForeignKey("mib_import.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(16))  # pending|compiled|partial|failed|missing
    error: Mapped[str | None] = mapped_column(Text)
    missing: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MibImport(Base):
    """One import request (files, ZIP or server folder), compiled in background by the worker."""

    __tablename__ = "mib_import"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # files | zip | folder
    label: Mapped[str] = mapped_column(String(512))  # file name(s) or folder
    payload: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))  # pending | running | done | error
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    error: Mapped[str | None] = mapped_column(Text)
