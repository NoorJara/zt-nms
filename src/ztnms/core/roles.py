"""User roles and their ordering (ARCHITECTURE section 9)."""

from __future__ import annotations

from enum import StrEnum

from ztnms.i18n import translate_text


class UserRole(StrEnum):
    VIEWER = "viewer"  # "lectura": read-only
    OPERATOR = "operator"  # "operador": nodes, catalog, acknowledges, documents
    ADMIN = "admin"  # users, configuration, modules

    @property
    def rank(self) -> int:
        return _RANK[self]

    def at_least(self, other: UserRole) -> bool:
        """True if this role has the privileges of ``other`` (admin > operator > viewer)."""
        return self.rank >= other.rank

    @property
    def label(self) -> str:
        """Spanish label for the UI."""
        return translate_text(_LABEL[self])


_RANK = {UserRole.VIEWER: 0, UserRole.OPERATOR: 1, UserRole.ADMIN: 2}
_LABEL = {UserRole.VIEWER: "lectura", UserRole.OPERATOR: "operador", UserRole.ADMIN: "admin"}


def _catalog_only() -> None:  # never called: lets the extractor harvest the role labels
    translate_text("lectura")
    translate_text("operador")
    translate_text("admin")
