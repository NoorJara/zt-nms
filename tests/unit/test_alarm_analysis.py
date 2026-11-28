"""What a model's sentence about an alarm must have behind it to be shown (SYNTHETIC evidence)."""

from __future__ import annotations

import json

import pytest

from ztnms.modules.ai import analysis
from ztnms.modules.ai.model import OBSERVED, Evidence


def _e(n: int, text: str, source: str) -> Evidence:
    return Evidence(f"E{n}", "alerts", OBSERVED, text, source)


EVIDENCE = [
    _e(1, "Alerta #1, severidad crítica, desde el 2026-11-27 00:51 UTC: pendiente.", "alert"),
    _e(2, "Último intento sin respuesta válida: 2026-11-28 06:39:15 UTC · SNMP.", "poll.failed"),
    _e(3, "No consta ninguna lectura exitosa registrada de este nodo.", "poll.none"),
    _e(4, "Última actualización de la alarma: 2026-11-28 06:40:00 UTC.", "alert.update"),
    _e(5, "Trap 2026-11-27 23:35:04 UTC de 00:11:22:33:44:cc, sztPortNumber=7.", "trap"),
    _e(6, "Sin respuesta: el equipo no contestó (IP, puerto, ACL, comunidad).", "poll.failed"),
]


def _why(text: str, *ids: str, shows: bool = True) -> str | None:
    support = [e for e in EVIDENCE if e.id in ids]
    return analysis.refusal(text, support, shows=shows)


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("El último intento sin respuesta válida fue el 2026-11-28 a las 06:39 UTC.", ["E2"]),
        ("No consta ninguna lectura exitosa del nodo.", ["E3"]),
        ("Se recibió un trap a las 23:35:04 UTC.", ["E5"]),
        ("El intento sin respuesta fue el 28 de noviembre de 2026 a las 06:39:15.", ["E2"]),
        ("La alarma se actualizó a las 06:40:00 UTC; no es una consulta al equipo.", ["E4"]),
    ],
)
def test_sentences_the_cited_evidence_allows(text: str, ids: list[str]) -> None:
    assert _why(text, *ids) is None


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("El equipo está apagado.", ["E2"]),
        ("El equipo está caído desde las 00:51 UTC.", ["E1"]),
        ("El nodo respondió a las 06:39:15 UTC.", ["E2"]),
        ("La última lectura del equipo fue a las 06:40:00 UTC.", ["E4"]),
        ("Se intentó contactar con el equipo desde las 00:51 UTC.", ["E1"]),
        ("El fallo se debe a la ACL.", ["E6"]),
        ("No contestó porque la comunidad es incorrecta.", ["E6"]),
        ("Probablemente hay un problema de red.", ["E2"]),
        ("El intento sin respuesta fue el 29 de noviembre de 2026.", ["E2"]),
        ("Envió 11 traps.", ["E5"]),  # «11» is only inside the address
        ("El intento fue a las 06:39:59 UTC.", ["E2"]),
        ("La MAC está en el puerto 7.", ["E5"]),
        ("Ahora hay fallas.", ["E2"]),
        ("Revise el cableado del equipo.", ["E2"]),
    ],
)
def test_sentences_that_are_not_shown(text: str, ids: list[str]) -> None:
    assert _why(text, *ids) is not None, text


def test_the_unknown_part_cannot_state_facts_or_invent_a_port() -> None:
    assert _why("No se sabe por qué no contesta.", "E2", shows=False) is None
    assert _why("El equipo contestó bien.", "E2", shows=False) is not None
    assert _why("No se sabe qué hay en el puerto 7.", "E5", shows=False) is not None


def test_only_cited_sentences_survive_and_the_rest_is_counted() -> None:
    good = "No consta ninguna lectura exitosa del nodo."
    reply = json.dumps(
        {
            "muestra": [
                {"texto": good, "evidencia": ["E3"]},
                {"texto": good, "evidencia": ["E3"]},
                {"texto": "El equipo está apagado.", "evidencia": ["E2"]},
                {"texto": "Sin cita alguna en esta frase.", "evidencia": []},
            ],
            "incierto": [{"texto": "No se sabe la causa.", "evidencia": ["E99"]}],
        }
    )
    written = analysis.read(reply, EVIDENCE)
    assert [s["text"] for s in written.shown] == [good]
    assert written.unsure == []
    assert len(written.dropped) == 3
    assert analysis.read("no es json", EVIDENCE).dropped
    assert analysis.read("[1]", EVIDENCE).dropped


def test_citations_are_limited_to_what_was_offered() -> None:
    shape = analysis.schema(["E1", "E2"], [])
    item = shape["properties"]["muestra"]["items"]["properties"]["evidencia"]
    assert item["items"]["enum"] == ["E1", "E2"]
    assert item["minItems"] == 1
