"""What a question about alarms asks for, and how a follow-up changes only what it names."""

from __future__ import annotations

import pytest

from ztnms.core.alert_query import TrapType, catalogue, family_named
from ztnms.modules.ai.intent import Previous, interpret

SITES = [(1, "TXL01 (lab)", "TXL01"), (2, "TXL02 (lab)", "TXL02"), (3, "TXL03 (lab)", "TXL03")]
RULES = [
    TrapType(7, "Movimiento recurrente", "MAC flapping", True),
    TrapType(9, "Puerta del gabinete abierta", "", True),
]
FAMILIES = catalogue(RULES)


def ask(question: str, previous: Previous | None = None):  # type: ignore[no-untyped-def]
    return interpret(question, families=FAMILIES, sites=SITES, previous=previous)


def carry(intent) -> Previous:  # type: ignore[no-untyped-def]
    return Previous(
        family=intent.family, text=intent.text, severity=intent.severity, view=intent.view,
        hours=intent.hours, site_id=intent.site_id, node_id=intent.node_id, traps=intent.traps,
    )  # fmt: skip


def test_the_reported_conversation_keeps_and_changes_the_filter() -> None:
    first = ask("¿Qué fallas hay ahora?")
    assert (first.alarms, first.family, first.view, first.site_id) == (True, None, "abiertas", None)
    second = ask("¿Hay fallas LLDP?", carry(first))
    assert (second.family, second.view, second.followup) == ("lldp", "abiertas", False)
    third = ask("¿Pero son solo LLDP?", carry(second))
    assert (third.alarms, third.followup, third.family) == (True, True, "lldp")


def test_a_follow_up_changes_only_what_it_names() -> None:
    bgp = ask("alarmas BGP en las últimas 24 horas")
    assert (bgp.family, bgp.view, bgp.hours) == ("bgp", "ventana", 24)
    there = ask("¿Y en TXL03?", carry(bgp))
    assert (there.family, there.view, there.hours, there.site_id) == ("bgp", "ventana", 24, 3)
    other = ask("¿Y las de interfaz?", carry(there))
    assert (other.family, other.site_id, other.hours) == ("if", 3, 24)
    everything = ask("¿Y todos los tipos en toda la red?", carry(other))
    assert (everything.family, everything.site_id, everything.whole_network) == (None, None, True)


def test_a_new_question_starts_clean_and_other_talk_is_not_about_alarms() -> None:
    before = carry(ask("alarmas críticas BGP en TXL02"))
    fresh = ask("¿Qué fallas hay ahora?", before)
    assert (fresh.family, fresh.severity, fresh.site_id) == (None, None, None)
    assert not ask("¿Cómo está este equipo?", before).alarms
    assert not ask("¿Qué vecinos LLDP tiene PE-RAN-LAB1?").alarms


@pytest.mark.parametrize(
    ("question", "view", "hours"),
    [
        ("¿Qué fallas hay ahora?", "abiertas", None),
        ("fallas abiertas", "abiertas", None),
        ("fallas de las últimas 24 horas", "ventana", 24),
        ("fallas en la última hora", "ventana", 1),
        ("alarmas de los últimos 3 días", "ventana", 72),
        ("fallas de hoy", "ventana", 24),
        ("¿Qué fallas se resolvieron?", "resueltas", None),
        ("alertas recientes", "recientes", None),
    ],
)
def test_windows(question: str, view: str, hours: int | None) -> None:
    intent = ask(question)
    assert (intent.view, intent.hours) == (view, hours)


def test_types_come_from_the_catalogue_including_the_operators_rules() -> None:
    assert ask("¿Hay alarmas de MAC flapping ahora?").family == "macflap"
    assert next(f for f in FAMILIES if f.key == "macflap").rules == (7,)
    own = ask("fallas de puerta del gabinete abierta")
    assert own.family == "tr:puerta del gabinete abierta"
    assert family_named("sesiones LDP caídas", FAMILIES).key == "ldp"  # type: ignore[union-attr]
    unknown = ask("¿Hay alarmas de DHCP?")
    assert (unknown.family, unknown.text) == (None, "DHCP")  # searched as text, and said so
    assert ask("¿Llegaron traps de MAC flapping en la última hora?").traps
