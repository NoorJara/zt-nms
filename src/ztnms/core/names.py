"""Names a device reports about itself that are not names.

Some devices (and the anonymised recordings of the lab) answer sysName with a placeholder such as
``<private>``. That is a value of the device, not something zt-nms hides: showing it as the node's
name makes every event and list read «<private>». ``clean_name`` returns ``None`` for those so the
interface falls back to the next name (the operator's, else the IP).
"""

from __future__ import annotations

import re

_WORDS = r"private|redacted|hidden|none|null|unknown|unset|n/?a"
_PLACEHOLDER = re.compile(rf"^<(?:{_WORDS})>$|^\(?(?:{_WORDS})\)?$", re.IGNORECASE)


def clean_name(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text or _PLACEHOLDER.match(text):
        return None
    return text


_STORED = re.compile(r"<(?:private|redacted|hidden)>", re.IGNORECASE)


def tidy_message(message: str, fallback: str | None) -> str:
    """Events written before ``Node.label`` ignored placeholders carry «<private>» in their text.
    Show the name the user can see for that node instead (its current label, else what the event
    kept); without one, say so. Nothing else in the message changes."""
    if not _STORED.search(message):
        return message
    return _STORED.sub(fallback or "(nodo sin nombre)", message)
