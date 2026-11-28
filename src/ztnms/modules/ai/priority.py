"""In which order to do the checks a guide asks for. Pure: no database, no model, no network.

The list is the server's and never shrinks: a model may only propose an order of ALL of it, and the
proposal is kept only if it has every identifier exactly once and respects what the guide says goes
first. Changing the guide's order also takes a reason to PRIORITISE, not just a reason to do a step:
the guide must give the new first step priority, quoted by the model, and when it does so under a
condition («si…»), a saved fact quoted by the model must speak of it. Anything else keeps the order
of the guide.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from ztnms.core import alert_query

MIN_SUPPORT = 15  # characters: a quoted word or two supports nothing

# wording a step may start with before its verb («Antes de intervenir, confirme…», «Luego revise…»)
LEAD = re.compile(
    r"^(?:(?:antes de|despues de|luego de|una vez|before|after)\b[^,.]{0,80},\s*|"
    r"(?:primero|en primer lugar|como primer paso|luego|despues|a continuacion|finalmente|"
    r"first|then)\b[,:]?\s+)"
)
# the step must be done before the ones that follow it
_GATE = re.compile(
    r"^(?:primero|en primer lugar|como primer paso|first)\b"
    r"|\bantes de (?:nada|cualquier|continuar|seguir|empezar|intervenir|proceder|cambiar|tocar|"
    r"reiniciar|los siguientes|las siguientes)\b"
    r"|\bbefore (?:anything|continuing|proceeding|changing|any)\b"
    r"|\b(?:prerrequisito|requisito previo|paso previo)\b"
)
# the step builds on the ones before it
_FOLLOWS = re.compile(
    r"^(?:despues|luego|una vez|a continuacion|finalmente|then|after)\b"
    r"|\b(?:esos|esas|ese|esa|dichos|dichas|dicho|dicha|aquellos|aquellas|those|these)\b"
    r"|\b(?:paso|resultado) anterior\b|\blo anterior\b|\bprevious (?:step|result)\b"
)
# the guide says a step goes ahead of others, maybe only under a condition
_PRIORITY = re.compile(
    r"\b(?:primero|en primer lugar|como primer paso|prioridad|prioritari[oa](?:mente)?|"
    r"antes que (?:nada|los demas|las demas|el resto)|first)\b"
)
_CONDITION = re.compile(r"\b(?:si|cuando|en caso de(?: que)?|if|when)\b([^,.;]{5,120})")
_NAMED = re.compile(r"\b(?:paso|step)s? (\d{1,2})\b")
_BECAUSE = re.compile(
    r"[,;]?\s+(?=(?:porque|ya que|dado que|puesto que|because)\b)|[,;]\s+(?=para\b)", re.I
)


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    text: str
    document: int  # prerequisites hold within one guide


def split_reason(text: str) -> tuple[str, str]:
    """(action, the reason the guide gives for it): both literal; "" when it gives none."""
    parts = _BECAUSE.split(text, maxsplit=1)
    if len(parts) < 2 or len(parts[0]) < MIN_SUPPORT:
        return text, ""
    return parts[0].rstrip(" ,;") + ".", parts[1].strip()


def prerequisites(items: Sequence[Item]) -> list[tuple[str, str]]:
    """(before, after) pairs the wording of each guide imposes; ``items`` in guide order."""
    found: set[tuple[str, str]] = set()
    guides: dict[int, list[Item]] = {}
    for item in items:
        guides.setdefault(item.document, []).append(item)
    for steps in guides.values():
        for i, step in enumerate(steps):
            said = alert_query.plain(step.text)
            if _GATE.search(said):
                found |= {(step.id, later.id) for later in steps[i + 1 :]}
            if _FOLLOWS.search(said):
                found |= {(earlier.id, step.id) for earlier in steps[:i]}
            for number in _NAMED.findall(said):
                n = int(number) - 1
                if 0 <= n < len(steps) and n != i:
                    found.add((steps[n].id, step.id))
    return sorted(found)


def _squash(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", alert_query.plain(text)))


@dataclass(frozen=True, slots=True)
class Order:
    ids: tuple[str, ...]  # always every item exactly once
    problem: str = ""  # why the proposal was not used ("" when it was)
    note: str = ""  # the model's brief reason, only with a verified support
    support: str = ""
    support_from: str = ""  # «guía» or «evidencia»


def _words(text: str) -> set[str]:
    return {w for w in _squash(text).split() if len(w) >= 5}


def justification(step: str, quote: str, facts: Sequence[str]) -> str:
    """What backs putting ``step`` first: «guía», «evidencia» or "" (nothing does)."""
    said, plain = _squash(quote), alert_query.plain(step)
    if len(said) < MIN_SUPPORT or not _PRIORITY.search(plain):
        return ""
    condition = _CONDITION.search(plain)
    if condition is None:
        quoted = said in _squash(step) and _PRIORITY.search(alert_query.plain(quote))
        return "guía" if quoted else ""
    in_facts = any(said in _squash(f) for f in facts)
    return "evidencia" if in_facts and len(_words(condition.group(1)) & _words(quote)) >= 2 else ""


def decide(items: Sequence[Item], reply: str, facts: Sequence[str]) -> Order:
    """The order to show, from a model's reply ``{"orden": [...], "motivo": "", "apoyo": ""}``."""
    documentary = tuple(i.id for i in items)

    def keep(why: str) -> Order:
        return Order(documentary, why)

    try:
        data = json.loads(reply)
        proposed = data["orden"]
        if not isinstance(proposed, list):
            raise TypeError
        ids = [str(x) for x in proposed]
        note = str(data.get("motivo") or "").strip()
        support = str(data.get("apoyo") or "").strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return keep("el modelo no devolvió el formato pedido")
    unknown = list(dict.fromkeys(x for x in ids if x not in documentary))
    repeated = list(dict.fromkeys(x for x in ids if ids.count(x) > 1))
    missing = [x for x in documentary if x not in ids]
    wrong = [
        f"{word} {', '.join(found)[:60]}"
        for word, found in (("omitió", missing), ("repitió", repeated), ("inventó", unknown))
        if found
    ]
    if wrong:
        return keep("el modelo " + "; ".join(wrong))
    place = {x: n for n, x in enumerate(ids)}
    broken = [(a, b) for a, b in prerequisites(items) if place[a] > place[b]]
    if broken:
        before, after = broken[0]
        return keep(f"el modelo ponía {after} antes de {before}, que la guía exige primero")
    first = next(i for i in items if i.id == ids[0]) if ids else None
    origin = justification(first.text, support, facts) if first is not None else ""
    if tuple(ids) != documentary and not (origin and note):
        return keep(
            "el modelo proponía otro, pero ni la guía ni la evidencia dan un motivo para "
            "priorizarlo"
        )
    if not origin:
        return Order(tuple(ids))
    return Order(tuple(ids), "", note, support if note else "", origin if note else "")
