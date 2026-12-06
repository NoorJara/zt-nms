"""Who decides what a node monitors, and where each selected item stands.

A node added with «descubrir y elegir después» carries ``attrs.monitor_choice = "manual"``: no
automatic path (recommended items, inherited policies) turns anything on, neither after the first
discovery nor after later ones. ``"named"`` is the same, except that the policies chosen on purpose
for that node or its import batch do apply (never the ones of its site, role or vendor). Nodes
without the mark keep their previous behaviour. A rule the
operator saves or applies on purpose still works. Activation time of an item is
``monitored_item.created_at`` (reset when a stopped item is turned on again).
"""

from __future__ import annotations

from typing import Any

from ztnms.core.models import MonitoredItem

KEY = "monitor_choice"
MANUAL = "manual"
NAMED = "named"  # only the policies chosen for this node or its batch, nothing inherited

UNSELECTED = "unselected"
WAITING = "waiting"
MEASURING = "measuring"
ERROR = "error"
STATE_LABELS = {
    UNSELECTED: "sin seleccionar",
    WAITING: "esperando primera muestra",
    MEASURING: "midiendo",
    ERROR: "error de lectura",
}


def is_manual(attrs: dict[str, Any] | None) -> bool:
    return (attrs or {}).get(KEY) == MANUAL


def is_named(attrs: dict[str, Any] | None) -> bool:
    return (attrs or {}).get(KEY) == NAMED


def item_state(mon: MonitoredItem | None) -> str:
    if mon is None or not mon.enabled:
        return UNSELECTED
    since = mon.created_at
    if mon.last_error and (since is None or (mon.last_polled_at and mon.last_polled_at > since)):
        return ERROR
    valid = mon.last_value is not None or mon.last_text is not None
    if valid and mon.last_at is not None and (since is None or mon.last_at > since):
        return MEASURING
    return WAITING


def activation_origin(mon: MonitoredItem) -> str:
    """How a selected item came to be monitored, only as far as the record says."""
    if mon.origin == "auto":
        return "automática (recomendados del perfil)"
    if mon.origin == "manual":
        return "elegida por un operador" if mon.created_by else "manual, sin autor registrado"
    if mon.origin == "policy":
        return "por una política de monitoreo"
    return f"origen no registrado ({mon.origin})" if mon.origin else "origen no registrado"
