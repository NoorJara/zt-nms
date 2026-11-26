"""What a question asks about alarms: type, window, severity and place. Pure, no model.

The last filter travels with the next question, so a follow-up («¿Y en TXL03?», «¿Y las de BGP?»,
«¿Pero son solo LLDP?») changes only what it names. A new question about failures starts clean.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from ztnms.core.alert_query import Family, family_named, plain

_FAULT = re.compile(
    r"\b(fallas?|fallos?|alertas?|alarmas?|incidentes?|problemas?|averias?|caid[oa]s?)\b"
)
_TRAP = re.compile(r"\btraps?\b")
_RESOLVED = re.compile(r"\bres[ou]e?lv|\bresuelt|\bsolucion|\bcerrad|\bcerraron")
_RECENT = re.compile(r"\brecientes?\b")
_NOW = re.compile(r"\bahora\b|\bactual(es|mente)?\b|\babiert[oa]s?\b|\bpendientes?\b")
_SPAN = re.compile(r"\bultim[oa]s?\s+(\d{1,3})\s*(horas?|h\b|dias?)")
_LAST_ONE = re.compile(r"\bultim[ao]\s+(hora|dia|semana)\b")
_TODAY = re.compile(r"\bhoy\b")
_EVERY_TYPE = re.compile(
    r"\btodos los tipos\b|\bde todo tipo\b|\bsin filtro\b|\bcualquier tipo\b"
    r"|\btodas las (fallas|alertas|alarmas)\b"
)
_WHOLE = re.compile(r"\btoda la red\b|\btodos los sitios\b")
_FOLLOW = re.compile(r"^(y|pero|entonces|tambien|solo|ademas|ahora solo)\b|\bsolo\b|\by las de\b")
_CRITICAL = re.compile(r"\bcritic[oa]s?\b")
_WARNING = re.compile(r"\bavisos?\b|\bwarning\b|\badvertencias?\b")
# «fallas de DHCP»: an acronym nobody stored as a type is searched as text, and the answer says so
_ACRONYM = re.compile(
    r"(?:fallas?|alertas?|alarmas?|problemas?)\s+(?:de\s+|del\s+|tipo\s+)?([A-Z][A-Z0-9-]{2,})\b"
)
MAX_HOURS = 24 * 30


class Previous(BaseModel):
    """The filter of the last answer, sent back by the page. Only values, never free queries."""

    model_config = ConfigDict(extra="forbid")
    family: str | None = Field(default=None, max_length=140)
    text: str | None = Field(default=None, max_length=40)
    severity: str | None = Field(default=None, pattern="^(critical|warning|info)$")
    view: str = Field(default="abiertas", pattern="^(abiertas|recientes|resueltas|ventana)$")
    hours: int | None = Field(default=None, ge=1, le=MAX_HOURS)
    site_id: int | None = Field(default=None, ge=1, le=2147483647)
    node_id: int | None = Field(default=None, ge=1, le=2147483647)
    traps: bool = False


@dataclass(slots=True)
class Intent:
    alarms: bool
    traps: bool
    followup: bool
    view: str = "abiertas"
    hours: int | None = None
    family: str | None = None
    text: str | None = None
    severity: str | None = None
    site_id: int | None = None  # the site the question names (or inherits)
    node_id: int | None = None  # inherited only; a named device is resolved by the caller
    whole_network: bool = False


def _window(q: str) -> tuple[str, int | None] | None:
    if (span := _SPAN.search(q)) is not None:
        amount = int(span[1]) * (24 if span[2].startswith("d") else 1)
        return "ventana", max(1, min(amount, MAX_HOURS))
    if (one := _LAST_ONE.search(q)) is not None:
        return "ventana", {"hora": 1, "dia": 24, "semana": 168}[one[1]]
    if _TODAY.search(q):
        return "ventana", 24
    if _RESOLVED.search(q):
        return "resueltas", None
    if _RECENT.search(q):
        return "recientes", None
    if _NOW.search(q):
        return "abiertas", None
    return None


def named_site(question: str, sites: Sequence[tuple[int, str, str | None]]) -> int | None:
    """The one site a question names by mnemonic or full name (None if none or several)."""
    q = plain(question)
    hits = set()
    for site_id, name, code in sites:
        for word in (code, name):
            if (
                word
                and len(word) > 2
                and re.search(rf"(?<![\w-]){re.escape(plain(word))}(?![\w-])", q)
            ):
                hits.add(site_id)
    return hits.pop() if len(hits) == 1 else None


def interpret(
    question: str,
    *,
    families: Sequence[Family],
    sites: Sequence[tuple[int, str, str | None]],
    previous: Previous | None = None,
) -> Intent:
    q = plain(question).lstrip("¿¡ ").rstrip("?! .")
    fault, trap = bool(_FAULT.search(q)), bool(_TRAP.search(q))
    family = family_named(question, families)
    site = named_site(question, sites)
    window = _window(q)
    every, whole = bool(_EVERY_TYPE.search(q)), bool(_WHOLE.search(q))
    changes = bool(family or site or window or every or whole)
    followup = previous is not None and (
        (bool(_FOLLOW.search(q)) and (changes or not fault)) or (changes and not fault and not trap)
    )
    alarms = fault or trap or followup
    intent = Intent(
        alarms=alarms,
        traps=trap or bool(followup and previous and previous.traps and not fault),
        followup=followup,
    )
    if not alarms:
        return intent
    if followup and previous is not None:
        intent.view, intent.hours = previous.view, previous.hours
        intent.family, intent.text = previous.family, previous.text
        intent.severity, intent.site_id = previous.severity, previous.site_id
        intent.node_id = previous.node_id
    if window is not None:
        intent.view, intent.hours = window
    if family is not None:
        intent.family, intent.text = family.key, None
    elif (unknown := _ACRONYM.search(question)) is not None:
        intent.family, intent.text = None, unknown[1]
    if every:
        intent.family = intent.text = intent.severity = None
    if _CRITICAL.search(q):
        intent.severity = "critical"
    elif _WARNING.search(q):
        intent.severity = "warning"
    if site is not None:
        intent.site_id, intent.node_id = site, None
    if whole:
        intent.site_id, intent.node_id, intent.whole_network = None, None, True
    return intent


__all__ = ["Intent", "Previous", "interpret", "named_site"]
