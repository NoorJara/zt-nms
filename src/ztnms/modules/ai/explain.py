"""«Cómo se obtuvo esta respuesta»: the network data, the cited passage, how far the guide applies
and which engine answered. Pure: it only words what the answer's own code recorded, so no reason is
given that the system does not know.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ztnms.modules.ai.model import Report

if TYPE_CHECKING:
    from ztnms.modules.ai.diagnosis import Guidance, Search

MAX_DATA = 3
MAX_OTHER = 5
# facts that are a reading of, or a message from, the network
NETWORK_SOURCES = ("monitored_item.last_text", "trap", "poll.ok", "poll.failed", "trap.last")
NOT_COMPARED = "No evaluada: esta vía no compara la guía con el equipo."


def _search_words(search: Search) -> str:
    return (
        "Búsqueda de texto con términos fijos del tipo de alarma (no con las palabras de la "
        f"pregunta): {search.query}. Coincidieron {search.matched} página(s)."
    )


def of_guidance(
    guidance: Guidance,
    facts: Sequence[dict[str, Any]],
    first: Sequence[dict[str, Any]],
    order_by: str,
    sent: dict[str, int] | None,
) -> dict[str, Any]:
    """For an alarm: ``facts`` are the saved facts of the answer and ``first`` the check shown
    first (empty when no guide applies)."""
    data = [f for f in facts if f.get("source") in NETWORK_SOURCES] or list(facts[:1])
    search = guidance.search
    selection: list[str] = []
    others: list[str] = []
    passage = None
    if search is not None:
        selection.append(_search_words(search))
    used = None
    if first:
        check = first[0]
        passage = {
            "text": check["text"],
            "cite": check["cite"],
            "href": check["href"],
            "applies": check["applies"] or "",
        }
    if search is not None and passage is not None:
        path = passage["href"].split("?")[0]
        used = next(
            (p for p in search.pages if path == f"/documents/{p.document}/pages/{p.page}"), None
        )
    if passage is not None and not passage["applies"]:
        passage["applies"] = used.applies if used else ""
    if used is not None and search is not None:
        ordered = sum(1 for p in search.pages if p.place)
        port = (
            f"si nombra el tipo de puerto «{search.port}» ({'sí' if used.port_named else 'no'}), "
            if search.port
            else ""
        )
        selection.append(
            f"Las páginas se ordenan por aplicabilidad al equipo, {port}y por la puntuación de "
            f"texto de PostgreSQL ({used.rank:.2f}). Esta quedó en el lugar {used.place} de "
            f"{ordered}."
        )
        selection.append(
            "El pasaje es una frase literal: empieza con un verbo de comprobación y ella, su "
            "sección o el título de la página nombran el tema."
        )
    if passage is not None and order_by:
        selection.append(order_by)
    if search is not None:
        others = [
            f"«{p.title}», página {p.page}: {p.outcome}." for p in search.pages if p is not used
        ][:MAX_OTHER]
    return {
        "data": [
            {"text": f["text"], "at": f.get("at"), "href": f["href"], "link": f["link"]}
            for f in data[-MAX_DATA:]
        ],
        "data_total": len(data),
        "passage": passage,
        "passage_note": "" if passage else guidance.docs_note,
        "selection": selection,
        "others": others,
        "sent": sent,
    }


def of_report(report: Report, *, searched: bool) -> dict[str, Any]:
    """For the other answers: what their evidence says, with no ranking to explain."""
    data = [e for e in report.evidence if e.tool != "docs" and not e.suspicious]
    docs = [e for e in report.evidence if e.tool == "docs" and not e.suspicious]
    passage = None
    selection: list[str] = []
    note = "Esta pregunta se respondió sin consultar las guías."
    if searched:
        selection.append(
            "Búsqueda de texto con las palabras de la pregunta, sin filtrar por equipo."
        )
        note = "Ninguna página coincidió con las palabras de la pregunta."
    if docs:
        note = ""
        passage = {
            "text": docs[0].text,
            "cite": docs[0].source,
            "href": docs[0].href,
            "applies": NOT_COMPARED,
        }
    return {
        "data": [
            {"text": e.text, "at": e.at.isoformat() if e.at else None, "href": e.href,
             "link": "Abrir"}
            for e in data[:MAX_DATA]
        ],
        "data_total": len(data),
        "passage": passage,
        "passage_note": note,
        "selection": selection,
        "others": [],
        "sent": None,
    }  # fmt: skip


def with_engine(how: dict[str, Any], report: Report, backend: str | None) -> dict[str, Any]:
    """Who answered and, for a model, exactly what it was given."""
    sent = how.get("sent")
    if not report.provider.startswith("llm:"):
        name = "Reglas del servidor, sin modelo"
        role = next((m for m in report.missing if m.startswith("El modelo no intervino")), "")
    else:
        model = report.provider.removeprefix("llm:")
        name = f"Modelo {backend} · {model}" if backend else f"Modelo {model}"
        if sent is None:
            role = (
                "El modelo eligió qué herramientas de lectura consultar: "
                f"{', '.join(report.tools) or 'ninguna'}."
            )
        elif "evidence" in sent:
            role = (
                f"Recibió {sent['evidence']} datos guardados, {sent['steps']} comprobación(es) "
                f"{'y la pregunta ' if sent['question'] else ''}y redactó las frases que se "
                "muestran. No recibió el título de la guía ni su aplicabilidad."
            )
        else:
            role = (
                f"Solo propone el orden: recibió {sent['facts']} datos guardados y "
                f"{sent['steps']} comprobación(es). No recibió la pregunta, el título de la guía "
                "ni su aplicabilidad. El texto de los pasos no lo escribe."
            )
    return {**{k: v for k, v in how.items() if k != "sent"}, "engine": {"name": name, "role": role}}


__all__ = ["of_guidance", "of_report", "with_engine"]
