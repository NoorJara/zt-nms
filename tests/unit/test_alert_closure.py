"""What each stored closing reason is allowed to claim (ADR-091)."""

import pytest

from ztnms.core import alert_closure as closure


@pytest.mark.parametrize(
    ("reason", "by", "label"),
    [
        (closure.RECOVERED, "auto", "Recuperación confirmada"),
        (closure.LINK_UP, "auto", "Recuperación notificada"),
        (closure.TRAP_RECOVERY, "auto", "Recuperación notificada"),
        ("llegó el trap linkUp", "auto", "Recuperación notificada"),
        ("trap explícito", "auto", "Recuperación notificada"),
        (closure.ITEM_DISABLED, "auto", "Cierre por configuración"),
        (closure.CONFIG + "se desactivó la regla «x»", "auto", "Cierre por configuración"),
        ("el ítem ya no se monitorea", "auto", "Cierre por configuración"),
        ("resuelta a mano", "luis", "Cierre manual"),
        (closure.RECOVERED, "luis", "Cierre manual"),
        # nothing proves a recovery: older records, silence, no reason at all
        ("volvió a su rango normal", "auto", "Cierre automático"),
        ("una lectura SNMP posterior muestra la interfaz arriba", "auto", "Cierre automático"),
        ("silencio observado", "auto", "Cierre automático"),
        (closure.NO_CRITERION, "auto", "Cierre automático"),
        (None, "auto", "Cierre automático"),
    ],
)
def test_only_a_reading_is_a_confirmed_recovery(reason: str | None, by: str, label: str) -> None:
    assert closure.label(reason, by) == label
