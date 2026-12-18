"""Application-wide state shared by the web layer (stored on ``app.state.zt``)."""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core.config import Settings
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole
from ztnms.web.login_guard import LoginGuard

# Permissions defined by the core itself (modules add theirs through their manifest).
CORE_PERMISSIONS: dict[str, UserRole] = {
    "core.users.manage": UserRole.ADMIN,
    "core.documents.view": UserRole.VIEWER,
    "core.documents.upload": UserRole.OPERATOR,
    "core.documents.delete": UserRole.OPERATOR,
    "core.inventory.view": UserRole.VIEWER,
    "core.inventory.edit": UserRole.OPERATOR,
    "core.credentials.manage": UserRole.ADMIN,
    "core.policies.manage": UserRole.ADMIN,
    "core.catalog.manage": UserRole.OPERATOR,
    "core.monpolicy.manage": UserRole.OPERATOR,
    "core.audit.view": UserRole.ADMIN,
    "core.backups.manage": UserRole.ADMIN,
}


@dataclass
class WebState:
    settings: Settings
    modules: LoadedModules
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    templates: Jinja2Templates
    version: str
    permissions: dict[str, UserRole] = field(default_factory=dict)
    logins: LoginGuard = field(default_factory=LoginGuard)
