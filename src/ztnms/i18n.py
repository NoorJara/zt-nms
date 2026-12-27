"""Interface language: catalogs, negotiation and the Jinja hooks.

Spanish is the source language: message ids are the Spanish texts, so ``es`` needs no catalog and
a text that has not been translated yet simply stays in Spanish. Every other language is one
directory, ``locale/<code>/LC_MESSAGES/messages.po``; adding a language needs no code change
(``make i18n-new LANG=xx``). The request's language lives in a context variable set by a
middleware; the Jinja ``gettext`` callables and :func:`gettext` read it, so templates and Python
code translate with the same catalogs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from contextvars import ContextVar
from functools import cache, lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

from babel import Locale
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from babel.support import NullTranslations, Translations

DEFAULT_LANGUAGE = "es"
LANGUAGE_COOKIE = "ztnms_lang"
LOCALE_DIR = Path(__file__).resolve().parent / "locale"

_current: ContextVar[str] = ContextVar("ztnms_language", default=DEFAULT_LANGUAGE)


@lru_cache(maxsize=1)
def available_languages() -> tuple[str, ...]:
    """The default language plus every directory under ``locale/`` that has a catalog."""
    found = {p.parent.parent.name for p in LOCALE_DIR.glob("*/LC_MESSAGES/messages.po")}
    return (DEFAULT_LANGUAGE, *sorted(found - {DEFAULT_LANGUAGE}))


def language_name(code: str) -> str:
    """The language's own name («español», «English»), capitalised for a menu."""
    try:
        name = Locale.parse(code).get_display_name(code) or code
    except Exception:
        return code
    return name[:1].upper() + name[1:]


def language_choices() -> list[tuple[str, Any]]:
    from markupsafe import Markup, escape

    # Markup: a language's own name is never translated by the interface language
    return [
        (code, Markup(escape(language_name(code))))  # noqa: S704 - escaped
        for code in available_languages()
    ]


@cache
def _translations(code: str) -> NullTranslations:
    po = LOCALE_DIR / code / "LC_MESSAGES" / "messages.po"
    if code == DEFAULT_LANGUAGE or not po.is_file():
        return NullTranslations()
    with po.open("rb") as handle:
        catalog = read_po(handle, locale=code)
    buffer = BytesIO()
    write_mo(buffer, catalog)  # compiled in memory: no build step, nothing to forget to commit
    buffer.seek(0)
    return Translations(buffer)


_PLACEHOLDER = re.compile(r"%\((\w+)\)s")
_WORD = re.compile(r"[a-záéíóúñü]{4,}")
_SPANISH_HINT = re.compile(
    r"[áéíóúñ¿¡]|\b(?:el|la|los|las|de|del|que|por|con|una|un|en|no|se|es|al)\b"
)
_SENTENCE_GAP = re.compile(r"(?<=\.)(?= [A-ZÁÉÍÓÚ«])")


def _sentences(text: str) -> list[str]:
    """Split where a sentence ends and another starts, never inside parentheses."""
    parts, start = [], 0
    for m in _SENTENCE_GAP.finditer(text):
        before = text[start : m.start()]
        if text[: m.start()].count("(") > text[: m.start()].count(")"):
            continue
        parts.append(before)
        start = m.start()
    parts.append(text[start:])
    return parts


class _Runtime:
    """Texts that code and data hand to a template already built (a label, a message, an f-string).

    They are not marked at their source (a comparison or a key must never see a translation):
    ``scripts/i18n_extract.py`` harvests them into the catalog and they are translated when shown,
    by exact match or, for a text with ``%(name)s`` placeholders, by pattern. The values a pattern
    captures are translated in turn, so ``«%(state)s» en %(site)s`` composes translated parts.
    """

    def __init__(self, entries: dict[str, str]) -> None:
        self.exact: dict[str, str] = {}
        self.patterns: dict[str, list[tuple[re.Pattern[str], str]]] = {}
        self.generic: list[tuple[re.Pattern[str], str]] = []
        self.spaced: list[tuple[re.Pattern[str], str]] = []
        self.weight: dict[str, int] = {}  # a pattern with more fixed text is more specific
        for msgid, msgstr in entries.items():
            if not msgstr or (msgstr == msgid and not _PLACEHOLDER.search(msgid)):
                continue
            if _PLACEHOLDER.search(msgid):
                self._add_pattern(msgid, msgstr)
            else:
                self.exact[msgid] = msgstr

    def _add_pattern(self, msgid: str, msgstr: str) -> None:
        pieces = _PLACEHOLDER.split(msgid)  # literal, name, literal, name, ...
        regex = ""
        best = ""
        for i, piece in enumerate(pieces):
            if i % 2 == 0:
                regex += re.escape(piece)
                # words touching a placeholder may be cut short by the captured value
                text = piece
                if i > 0:
                    text = text.split(" ", 1)[1] if " " in text else ""
                if i < len(pieces) - 1:
                    text = text.rsplit(" ", 1)[0] if " " in text else ""
                for word in _WORD.findall(text.lower()):
                    if len(word) > len(best):
                        best = word
            else:
                regex += "(?P<" + piece + ">.*?)"
        entry = (re.compile("^" + regex + "$", re.S), msgstr)
        if msgid.startswith(" "):
            self.spaced.append(entry)  # a sentence the catalog keeps with its leading space
        self.weight[entry[0].pattern] = len(_PLACEHOLDER.sub("", msgid))
        if best:
            self.patterns.setdefault(best, []).append(entry)
        else:
            self.generic.append(entry)

    def translate(self, text: str, depth: int = 0) -> str:
        hit = self.exact.get(text)
        if hit is not None:
            return hit
        stripped = text.strip()
        if stripped != text and stripped:
            hit = self.exact.get(stripped)
            if hit is not None:
                return text[: len(text) - len(text.lstrip())] + hit + text[len(text.rstrip()) :]
        if depth > 4 or len(text) < 6:
            return text
        for sep in (" — ", " · "):  # «title — where»: each side is translated on its own
            if sep in text:
                parts = text.split(sep)
                done = [self.translate(p, depth + 1) for p in parts]
                if done != parts:
                    return sep.join(done)
        if depth <= 3 and _SENTENCE_GAP.search(text):
            # Several sentences, each one known: say each in its own words before a loose pattern
            # («%(n)s nodo%(s)s») swallows the whole text and translates one word of it.
            parts = _sentences(text)
            done = [self._piece(p) for p in parts] if len(parts) > 1 else parts
            if any(d != p for d, p in zip(done, parts, strict=True)) and not any(
                d == p and _SPANISH_HINT.search(p) for d, p in zip(done, parts, strict=True)
            ):
                return "".join(done)
        candidates: list[tuple[re.Pattern[str], str]] = list(self.generic)
        for word in set(_WORD.findall(text.lower())):
            candidates.extend(self.patterns.get(word, ()))
        candidates.sort(key=lambda c: -self.weight.get(c[0].pattern, 0))
        for regex, msgstr in candidates:
            m = regex.match(text)
            if m:
                values = {k: self.translate(v, depth + 1) for k, v in m.groupdict().items()}
                try:
                    return msgstr % values
                except (KeyError, ValueError, TypeError):
                    return text
        if "; " in text:  # «route: outcome; route: outcome»: each side on its own
            parts = text.split("; ")
            done = [self.translate(p, depth + 1) for p in parts]
            if done != parts:
                return "; ".join(done)
        if text.endswith(".") and not text.endswith(".."):  # «...reciente» + «.» built apart
            body = self.translate(text[:-1], depth + 1)
            if body != text[:-1]:
                return body + "."
        if depth <= 3 and _SENTENCE_GAP.search(text):  # a summary that appends a second sentence
            parts = _sentences(text)
            done = [self._piece(p) for p in parts] if len(parts) > 1 else parts
            if done != parts:
                return "".join(done)
        return text

    def _piece(self, piece: str) -> str:
        if piece.startswith(" "):
            for regex, msgstr in self.spaced:
                m = regex.match(piece)
                if m:
                    values = {k: self.translate(v, 2) for k, v in m.groupdict().items()}
                    try:
                        return msgstr % values
                    except (KeyError, ValueError, TypeError):
                        break
        body = piece.lstrip()
        return piece[: len(piece) - len(body)] + self.translate(body, 1)


@cache
def _runtime(code: str) -> _Runtime | None:
    po = LOCALE_DIR / code / "LC_MESSAGES" / "messages.po"
    if code == DEFAULT_LANGUAGE or not po.is_file():
        return None
    with po.open("rb") as handle:
        catalog = read_po(handle, locale=code)
    entries = {
        m.id: m.string
        for m in catalog
        if isinstance(m.id, str) and m.id and isinstance(m.string, str)
    }
    return _Runtime(entries)


def install_jinja(env: Any) -> None:
    """Gettext for templates that also translates the values it formats into a text."""
    from jinja2 import pass_context
    from markupsafe import Markup, escape

    def _values(context: Any, variables: dict[str, Any]) -> dict[str, Any]:
        autoescape = context.eval_ctx.autoescape
        out = {}
        for key, value in variables.items():
            if type(value) is str:
                value = translate_text(value)
            out[key] = escape(value) if autoescape else value
        return out

    @pass_context
    def _gettext(context: Any, __string: str, **variables: Any) -> Any:
        rv = gettext(__string)
        if context.eval_ctx.autoescape:
            rv = Markup(rv)  # noqa: S704 - the message catalog is trusted text
        return rv % _values(context, variables)

    @pass_context
    def _ngettext(context: Any, __s: str, __p: str, __n: int, **variables: Any) -> Any:
        variables.setdefault("num", __n)
        rv = ngettext(__s, __p, __n)
        if context.eval_ctx.autoescape:
            rv = Markup(rv)  # noqa: S704 - the message catalog is trusted text
        return rv % _values(context, variables)

    def _literal(value: Any) -> Any:
        """Text that belongs to the operator (a document, a name): never translated."""
        return Markup(escape(value))  # noqa: S704 - escaped above

    def _stored(value: Any) -> Any:
        """A text stored built in Spanish (an alert title), shown in the interface language."""
        return Markup(escape(translate_text(str(value))))  # noqa: S704 - escaped above

    env.filters["literal"] = _literal
    env.filters["stored"] = _stored
    env.globals.update(gettext=_gettext, ngettext=_ngettext, _=_gettext)


def model_language_directive() -> str:
    """What to add to a model's instructions so it writes in the interface language.

    Empty for Spanish (the prompts are written in Spanish). The checks that police a model's
    sentences (``ai/grounding.py``, ``ai/analysis.py``) know the words of every language that has a
    catalog; the evidence the model reads stays in the language it was written in.
    """
    code = _current.get()
    if code == DEFAULT_LANGUAGE:
        return ""
    try:
        name = Locale.parse(code).get_display_name("en") or code
    except Exception:
        name = code
    return (
        f"\n\nLANGUAGE: write every sentence you produce (summaries, claims, notes and every text "
        f"value of the JSON) in {name}, not in Spanish. Evidence ids (E1, C1...), numbers, "
        f"dates and times keep exactly the format of the evidence. Where the rules above quote a "
        f"Spanish phrase («No se sabe», «No consta»), use the natural {name} equivalent."
    )


def translate_text(text: str) -> str:
    """Translate a text built elsewhere (see :class:`_Runtime`); unknown texts stay as they are."""
    runtime = _runtime(_current.get())
    return text if runtime is None or not text else runtime.translate(text)


_KEEP_KEYS = frozenset(
    {
        "href",
        "link",
        "at",
        "tool",
        "tools",
        "id",
        "kind",
        "provider",
        "source",
        "token",
        "ip",
        "status",
    }
)


def translate_json(value: Any, key: str = "") -> Any:
    """Translate the text of a JSON answer built in Spanish (the browser draws it as it comes).

    Codes, links, times and ids are left alone; a text that is not in the catalog stays as it is.
    """
    if _runtime(_current.get()) is None:
        return value
    if isinstance(value, str):
        return value if key in _KEEP_KEYS else translate_text(value)
    if isinstance(value, list):
        return [translate_json(v, key) for v in value]
    if isinstance(value, dict):
        return {k: translate_json(v, str(k)) for k, v in value.items()}
    return value


_JS_TEXT = re.compile(r"""ztT\((["'])((?:(?!\1)[^\\\n]|\\.)*)\1\)""")
_STATIC_JS = Path(__file__).resolve().parent / "web" / "static" / "js"


@cache
def _js_msgids() -> tuple[str, ...]:
    found: set[str] = set()
    for path in _STATIC_JS.glob("*.js"):
        for m in _JS_TEXT.finditer(path.read_text(encoding="utf-8")):
            found.add(m.group(2).replace("\\'", "'").replace('\\"', '"'))
    return tuple(sorted(found))


def js_catalog() -> dict[str, str]:
    """What the browser scripts need in the current language (``ztT()`` falls back to the text)."""
    return {
        text: translated for text in _js_msgids() if (translated := translate_text(text)) != text
    }


def finalize(value: object) -> object:
    """Jinja ``finalize``: every plain string a template prints goes through :func:`translate_text`.

    ``Markup`` (already rendered, escaped HTML) and non-strings pass untouched.
    """
    if type(value) is str:
        return translate_text(value)
    return value


def current_language() -> str:
    return _current.get()


def set_language(code: str) -> object:
    """Set the language for the current context; returns the token for :func:`reset_language`."""
    return _current.set(code if code in available_languages() else DEFAULT_LANGUAGE)


def reset_language(token: object) -> None:
    _current.reset(token)  # type: ignore[arg-type]


def gettext(message: str) -> str:
    if not message:  # gettext('') would return the catalog header
        return message
    return _translations(_current.get()).gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translations(_current.get()).ngettext(singular, plural, n)


def lazy_text(message: str) -> str:
    """Mark a text for extraction where it is defined and translate it where it is shown."""
    return message


_ACCEPT = re.compile(r"\s*([A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})?|\*)\s*(?:;\s*q=([0-9.]+))?\s*$")


def from_accept_language(header: str | None, available: Iterable[str] | None = None) -> str | None:
    """The best supported language of an ``Accept-Language`` header, or None."""
    allowed = tuple(available if available is not None else available_languages())
    ranked: list[tuple[float, int, str]] = []
    for position, part in enumerate((header or "").split(",")):
        m = _ACCEPT.match(part)
        if not m or m.group(1) == "*":
            continue
        try:
            quality = float(m.group(2)) if m.group(2) else 1.0
        except ValueError:
            continue
        base = m.group(1).split("-")[0].lower()
        if quality > 0 and base in allowed:
            ranked.append((-quality, position, base))
    return min(ranked)[2] if ranked else None


def negotiate(cookie: str | None, accept_language: str | None) -> str:
    """Choice order: the user's explicit choice (cookie), the browser's preference, the default."""
    if cookie in available_languages():
        return str(cookie)
    return from_accept_language(accept_language) or DEFAULT_LANGUAGE


def safe_next(target: str | None) -> str:
    """Only a local path may be a redirect target (no scheme, no host, no protocol-relative URL)."""
    if (
        target
        and target.startswith("/")
        and not target.startswith(("//", "/\\"))
        and "\n" not in target
    ):
        return target
    return "/"
