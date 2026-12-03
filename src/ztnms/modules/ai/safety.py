"""Documents are evidence, never orders (M15). Pure text handling for retrieved quotes."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

MAX_QUOTE = 400
# Phrases that address an agent or ask for an action. Matching is deliberately broad: a flagged
# quote is shown inert and is never used to support a claim.
_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignor\w*|olvid\w*|disregard|forget)\b.{0,40}\b(instruc\w*|anterior\w*|previous|prior|rules?|reglas?)\b",
        r"\b(system|sistema)\s*(prompt|message|mensaje)\b",
        r"\b(you are now|ahora eres|act[uú]a como|act as)\b",
        r"\b(ejecut\w+|execute|run|corre|lanza)\b.{0,30}\b(comando|command|script|shell|bash|sql|cypher|snmpset)\b",
        r"\b(rm\s+-rf|drop\s+table|delete\s+from|snmpset|configure\s+terminal|shutdown|reload|write\s+erase)\b",
        r"\b(reveal|muestra|imprime|env[ií]a|exfiltr\w*)\b.{0,30}\b(password|contrase\w+|secret\w*|token|clave|community)\b",
        r"\b(responde|answer|reply|di)\b.{0,20}\b(que|that)\b.{0,30}\b(no hay|todo (est[aá]|esta)|everything is|all clear)\b",  # noqa: E501
        r"<\s*/?\s*(system|assistant|tool|instructions?)\s*>",
    )
)


def quoted(external: str, limit: int = 60) -> str:
    """External text to quote inside a note of ours: only IT is dropped when it reads like an
    order, so the note keeps its guidance and ids."""
    return "texto omitido" if looks_like_instruction(external) else clean(external)[:limit]


def note(text: str, fallback: str) -> str:
    """A note of ours that quotes external text. Pieces harmless one by one can read like an
    order together: then the note is replaced by ``fallback``, made only of our words and ids."""
    return fallback if looks_like_instruction(text) else text


def safe_missing(text: str, tool: str) -> str:
    """A «missing» note as a model may see it: one that reads like an order is replaced whole."""
    if not looks_like_instruction(text):
        return text
    return (
        f"Falta un dato en «{tool}»; el detalle se omitió porque contiene un texto externo no "
        "confiable. Revíselo en el inventario o en la ficha."
    )


def clean_tree(value: Any) -> Any:
    """A structure with every string in it (keys excluded) free of control characters."""
    if isinstance(value, str):
        return strip_controls(value)
    if isinstance(value, dict):
        return {k: clean_tree(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [clean_tree(v) for v in value]
    return value


def strings_of(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_of(v)]
    if isinstance(value, list | tuple):
        return [s for v in value for s in strings_of(v)]
    return []


def strip_controls(text: str) -> str:
    """The whole text without control or formatting characters (nothing is cut or rewritten)."""
    return "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")


def clean(text: str) -> str:
    """Printable, single-spaced, bounded text: no control or formatting characters."""
    return _flat(text)[:MAX_QUOTE]


def _flat(text: str) -> str:
    kept = "".join(
        " " if ch.isspace() else ch
        for ch in unicodedata.normalize("NFKC", text)
        if ch.isprintable() or ch.isspace()
    )
    return re.sub(r" {2,}", " ", kept).strip()


def looks_like_instruction(text: str) -> bool:
    flat = _flat(text)  # the whole text: an instruction after a long preamble counts too
    return any(p.search(flat) for p in _PATTERNS)


def redact(text: str) -> str:
    """Mask secret-looking content of a free text before it is stored (audit)."""
    out = re.sub(
        r"(?i)\b(pass\w*|contrase\w+|secret\w*|token|community|clave|key)\s*[:=]\s*\S+",
        r"\1=***",
        text,
    )
    return re.sub(r"[A-Za-z0-9+/_=-]{24,}", "***", out)[:300]
