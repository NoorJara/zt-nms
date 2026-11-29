"""Why an alert was closed, as its history keeps it, and what that is allowed to claim (ADR-091).

Only «recuperación confirmada por sondeo» says that zt-nms read the recovery: a valid reading that
meets the criterion which held the alert open. A trap says what the device notified; a change of
configuration, a manual action or an older record say nothing about the device."""

from __future__ import annotations

from typing import Literal

Kind = Literal["confirmed", "notified", "config", "manual", "other"]

RECOVERED = "recuperación confirmada por sondeo"
LINK_UP = "el equipo notificó que el enlace volvió (trap linkUp)"
TRAP_RECOVERY = "el equipo notificó la recuperación (trap de recuperación)"
ITEM_DISABLED = "se desactivó el ítem"
ITEM_GONE = "el equipo dejó de exponer el ítem"
ITEM_REMOVED = "el ítem se quitó del monitoreo"
CONFIG = "cambio de configuración: "
NO_CRITERION = "no consta el criterio con el que seguía abierta"

# as written before ADR-091 (or by the loop correlation)
_NOTIFIED = frozenset(
    {LINK_UP, TRAP_RECOVERY, "llegó el trap linkUp", "llegó el trap de recuperación",
     "trap explícito"}
)  # fmt: skip
_ITEM = frozenset({ITEM_DISABLED, ITEM_GONE, ITEM_REMOVED, "el ítem ya no se monitorea"})

LABELS: dict[Kind, str] = {
    "confirmed": "Recuperación confirmada",
    "notified": "Recuperación notificada",
    "config": "Cierre por configuración",
    "manual": "Cierre manual",
    "other": "Cierre automático",
}


def kind(reason: str | None, by: str | None) -> Kind:
    if by and by != "auto":
        return "manual"
    said = reason or ""
    if said == RECOVERED:
        return "confirmed"
    if said in _NOTIFIED:
        return "notified"
    if said in _ITEM or said.startswith(CONFIG):
        return "config"
    return "other"


def label(reason: str | None, by: str | None) -> str:
    return LABELS[kind(reason, by)]
