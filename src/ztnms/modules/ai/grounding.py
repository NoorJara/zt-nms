"""Guard for a model's claims against the facts they cite (M15, ADR-081). Pure.

``model.verify`` only checks that a claim cites evidence that exists. A model can still cite real
evidence and say something the evidence does not say (a node «caído» citing a reachability check
that says «up»). This module is a closed, deterministic set of checks, applied to claims written
by a model; the rules provider builds its claims from the evidence text and does not need it:

* **numbers:** every number in the claim must appear in the text of the cited evidence, or equal
  the number of distinct evidence ids it cites (a count the model made);
* **node state:** saying the node itself is down needs cited reachability evidence that says
  «down»; saying it is up needs evidence that says «up» and none that says «down». Sentences
  about interfaces, links, alerts and the like are not about the node as a whole;
* **severity:** naming a severity (crítica, warning) needs cited evidence of that severity.

It rejects; it never rewrites. A claim it cannot check (no numbers, no state, no severity) passes:
the guard narrows what a model may say, it does not prove the rest true.
"""

from __future__ import annotations

import re

from ztnms.modules.ai.model import Claim, Evidence

_NUMBER = re.compile(r"(?<![\w/.])\d+(?:[.,]\d+)?(?![\w])")
_EVIDENCE_ID = re.compile(r"\bE\d+\b")
_SUBJECT = r"(?:nodo|equipo|dispositivo|router|switch|node|device)"
_PART = re.compile(
    r"interfaz|interfaces|puerto|enlace|alerta|vecino|ítem|item|sensor|transceptor"
    r"|interface|port|link|alert|neighbou?r|transceiver"
)
_DOWN = (
    r"(?:ca[ií]d[oa]s?|down|inaccesible|inalcanzable|no responde|sin respuesta"
    r"|fuera de servicio|apagad[oa]|unreachable|offline|not responding|unresponsive"
    r"|out of service|powered off|shut down)"
)
_UP = r"(?:up|arriba|alcanzable|operativ[oa]|en l[ií]nea|reachable|operational|online)"
_NODE_DOWN = re.compile(rf"\b{_SUBJECT}\b(?P<gap>[^.;:]{{0,50}})\b{_DOWN}\b", re.I)
_NODE_UP = re.compile(rf"\b{_SUBJECT}\b(?P<gap>[^.;:]{{0,50}})\b{_UP}\b", re.I)
_REACH = re.compile(r"alcanzabilidad:\s*(\w+)", re.I)
_SEVERITY = {
    "critical": re.compile(r"\bcr[ií]tic[oa]s?\b|\bcritical\b", re.I),
    "warning": re.compile(r"\badvertencias?\b|\bwarning\b", re.I),
}


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in _NUMBER.findall(_EVIDENCE_ID.sub(" ", text))}


def _about_node(match: re.Match[str] | None) -> bool:
    """The state belongs to the node itself, not to a part named before or after «nodo»."""
    if match is None:
        return False
    before = re.split(r"[.;:]", match.string[: match.start()])[-1]
    return not (_PART.search(match.group("gap")) or _PART.search(before))


def _reachability(support: list[Evidence]) -> set[str]:
    return {m.group(1).lower() for e in support for m in _REACH.finditer(e.text)}


def check(claim: Claim, support: list[Evidence]) -> str | None:
    """Why the cited evidence does not back this claim, or None when nothing contradicts it."""
    texts = " ".join(e.text for e in support)
    allowed = _numbers(texts) | {str(len({e.id for e in support}))}
    stray = sorted(_numbers(claim.text) - allowed)
    if stray:
        return f"cifra sin respaldo en la evidencia citada ({', '.join(stray)})"
    states = _reachability(support)
    if _about_node(_NODE_DOWN.search(claim.text)) and "down" not in states:
        return "dice que el nodo está caído y la evidencia citada no lo indica"
    if _about_node(_NODE_UP.search(claim.text)) and ("up" not in states or "down" in states):
        return "dice que el nodo está activo y la evidencia citada no lo indica"
    for severity, pattern in _SEVERITY.items():
        backed = pattern.search(texts) or re.search(rf"\b{severity}\b", texts, re.I)
        if pattern.search(claim.text) and not backed:
            return f"nombra la severidad «{severity}» y la evidencia citada no la tiene"
    return None
