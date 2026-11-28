"""The order of a guide's checks: the whole list always, a model's order only when it is complete,
respects what the guide says goes first and is supported. Pure; the guide is the SYNTHETIC one."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ztnms.modules.ai import diagnosis, priority

GUIDE = Path(__file__).resolve().parents[2] / "lab" / "diag" / "sintetico-guia-mac-flapping.txt"
FACTS = ["Trap recibido: sztMacFlapping en SINTETICO-SW-1 (sztVlanId=300)."]


def _items(*texts: str) -> list[priority.Item]:
    return [priority.Item(f"C{n}", t, 1) for n, t in enumerate(texts, 1)]


def _reply(order: list[str], motive: str = "", support: str = "") -> str:
    return json.dumps({"orden": order, "motivo": motive, "apoyo": support})


FREE = _items(
    "Revise la tabla de direcciones, porque indica los puertos.",
    "Compruebe spanning tree de la VLAN, porque un cambio de topología explica el movimiento.",
    "Verifique el tráfico de broadcast.",
)
RANKED = _items(
    "Revise la tabla de direcciones, porque indica los puertos.",
    "Compruebe primero spanning tree, porque un cambio de topología corta el servicio.",
    "Si el aviso informa MAC flapping recurrente, verifique primero el tráfico de broadcast.",
)
RECURRENT = ["Alerta «MAC flapping recurrente» en SINTETICO-SW-1."]


def test_a_priority_the_guide_gives_moves_the_step() -> None:
    found = priority.decide(
        RANKED,
        _reply(["C2", "C1", "C3"], "La guía lo pone primero.", "Compruebe primero spanning tree"),
        FACTS,
    )
    assert found.ids == ("C2", "C1", "C3")
    assert not found.problem
    assert found.support_from == "guía"


def test_a_conditional_priority_needs_the_evidence_that_meets_it() -> None:
    reply = _reply(["C3", "C1", "C2"], "Se cumple.", "MAC flapping recurrente")
    assert priority.decide(RANKED, reply, RECURRENT).support_from == "evidencia"
    assert priority.decide(RANKED, reply, ["Alerta de potencia óptica."]).ids[0] == "C1"
    quoted_guide = _reply(["C3", "C1", "C2"], "x", "verifique primero el tráfico de broadcast")
    assert priority.decide(RANKED, quoted_guide, RECURRENT).ids[0] == "C1"


@pytest.mark.parametrize(
    "support",
    [
        "un cambio de topología explica el movimiento",  # why to do it, not why first
        "sztMacFlapping en SINTETICO-SW-1",
        "",
        "una frase que no está en la guía ni en los datos",
    ],
)
def test_a_reason_to_do_a_step_is_not_a_reason_to_do_it_first(support: str) -> None:
    found = priority.decide(FREE, _reply(["C2", "C1", "C3"], "Es urgente.", support), FACTS)
    assert found.ids == ("C1", "C2", "C3")
    assert "motivo para priorizarlo" in found.problem
    assert not found.note


def test_the_priority_of_another_step_does_not_move_this_one() -> None:
    found = priority.decide(
        RANKED, _reply(["C3", "C1", "C2"], "x", "Compruebe primero spanning tree"), RECURRENT
    )
    assert found.ids == ("C1", "C2", "C3")


def test_the_guide_order_needs_no_support_and_shows_no_invented_reason() -> None:
    found = priority.decide(FREE, _reply(["C1", "C2", "C3"], "Porque sí."), FACTS)
    assert (found.ids, found.problem, found.note) == (("C1", "C2", "C3"), "", "")


@pytest.mark.parametrize(
    ("order", "said"),
    [
        (["C2", "C1"], "omitió C3"),
        (["C2", "C1", "C1", "C3"], "repitió C1"),
        (["C2", "C1", "C3", "C9"], "inventó C9"),
        (["C2", "C2", "C9"], "omitió C1, C3; repitió C2; inventó C9"),
        ([], "omitió C1, C2, C3"),
    ],
)
def test_an_order_that_is_not_each_check_once_keeps_the_guide(order: list[str], said: str) -> None:
    found = priority.decide(FREE, _reply(order, "x", "un cambio de topología explica"), FACTS)
    assert found.ids == ("C1", "C2", "C3")
    assert said in found.problem
    assert not found.note


@pytest.mark.parametrize("reply", ["limpie todo", "[]", '{"orden": "C1"}', '{"otro": 1}'])
def test_a_reply_without_the_format_keeps_the_guide(reply: str) -> None:
    found = priority.decide(FREE, reply, FACTS)
    assert found.ids == ("C1", "C2", "C3")
    assert "formato" in found.problem


@pytest.mark.parametrize(
    "first",
    [
        "Primero revise la lectura.",
        "Antes de continuar, confirme que el problema sigue.",
        "Confirme la alarma antes de intervenir.",
    ],
)
def test_a_step_the_guide_puts_first_stays_first(first: str) -> None:
    items = _items(first, "Revise el puerto remoto, porque puede ser la causa.")
    found = priority.decide(
        items, _reply(["C2", "C1"], "El remoto.", "porque puede ser la causa"), FACTS
    )
    assert found.ids == ("C1", "C2")
    assert "exige primero" in found.problem


def test_a_step_that_builds_on_an_earlier_one_does_not_jump_it() -> None:
    items = _items(
        "Revise entre qué puertos se mueve la dirección.",
        "Identifique qué hay conectado en esos puertos, porque puede mover una MAC.",
        "Revise el paso 2 con el proveedor.",
    )
    assert ("C1", "C2") in priority.prerequisites(items)
    assert ("C2", "C3") in priority.prerequisites(items)
    found = priority.decide(
        items, _reply(["C2", "C1", "C3"], "x", "porque puede mover una MAC"), FACTS
    )
    assert found.ids == ("C1", "C2", "C3")


def test_prerequisites_stay_within_their_guide() -> None:
    items = [
        priority.Item("C1", "Primero revise la lectura.", 1),
        priority.Item("C2", "Revise el puerto remoto.", 2),
    ]
    assert priority.prerequisites(items) == []


def test_the_synthetic_guide_gives_four_checks_and_its_prerequisites() -> None:
    steps = diagnosis.steps(
        GUIDE.read_text(encoding="utf-8"), "", diagnosis.TOPICS["macflap"].pattern
    )
    assert len(steps) == 4
    assert "spanning tree" in steps[1].text
    assert "broadcast" in steps[3].text
    items = _items(*[s.text for s in steps])
    # step 3 speaks of «esos puertos»: the ones the earlier steps look at
    assert priority.prerequisites(items) == [("C1", "C3"), ("C2", "C3")]


def test_the_reason_is_the_guide_own_words() -> None:
    action, reason = priority.split_reason(
        "Revise la tabla de direcciones, porque indica los puertos."
    )
    assert action == "Revise la tabla de direcciones."
    assert reason == "porque indica los puertos."
    assert priority.split_reason("Verifique el broadcast.") == ("Verifique el broadcast.", "")


def test_steps_that_open_with_a_condition_are_not_lost() -> None:
    page = (
        "MAC flapping\n\n1. Antes de intervenir, confirme que continúa.\n2. Luego revise el log.\n"
    )
    found = diagnosis.steps(page, "", diagnosis.TOPICS["macflap"].pattern)
    assert [s.text.split(",")[0] for s in found] == [
        "Antes de intervenir",
        "Luego revise el log.",
    ]


@pytest.mark.parametrize(
    "question", ["¿y las demás?", "y los demás", "¿qué más reviso?", "muéstrame las otras"]
)
def test_asking_for_the_rest(question: str) -> None:
    assert diagnosis.asks_rest(question)


@pytest.mark.parametrize(
    "question", ["¿y las demás alarmas?", "¿qué pasa en los otros equipos?", "¿qué pasó?"]
)
def test_asking_about_other_things_is_not_the_rest(question: str) -> None:
    assert not diagnosis.asks_rest(question)
