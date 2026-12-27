#!/usr/bin/env python3
"""Rebuild ``src/ztnms/locale/messages.pot`` and merge it into every language catalog.

Three sources feed the catalog (see ``ztnms/i18n.py``):

* texts marked in templates and code with ``_()`` / ``{% trans %}`` (Babel's own extractors);
* Spanish literals and f-strings found in the Python code (not marked: they are translated when they
  are shown, by exact match or by pattern, so the program's logic never sees a translated text);
* Spanish literals in Jinja code (``{{ "texto" }}``, ``{% set x = "texto" %}``).

    uv run python scripts/i18n_extract.py            # rewrite the .pot and update the .po files
    uv run python scripts/i18n_extract.py --check    # exit 1 if the .pot is out of date
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import read_po, write_po

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "ztnms"
LOCALE = SRC / "locale"
METHODS = [("**.py", "python"), ("**/templates/**.html", "jinja2")]
OPTIONS = {"**/templates/**.html": {"extensions": "jinja2.ext.i18n"}}

ACCENT = re.compile(r"[áéíóúñüÁÉÍÓÚÑ¿¡]")
STOP = {
    "el", "la", "los", "las", "de", "del", "para", "con", "sin", "no", "se", "un", "una", "por",
    "que", "es", "en", "al", "y", "o", "su", "sus", "ya", "hay", "más", "este", "esta", "como",
    "desde", "hasta", "ni", "si", "lo", "le", "fue", "son", "ser", "solo", "todos", "cada",
}  # fmt: skip
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "bind", "log"}
# calls whose string arguments are program data, never text for a person
DATA_CALLS = {
    "getattr", "hasattr", "setattr", "isinstance", "re.compile", "re.match", "re.search",
    "re.sub", "re.fullmatch", "re.findall", "re.split", "text", "select", "bindparam",
    "startswith", "endswith", "split", "rsplit", "strip", "lstrip", "rstrip", "get", "pop",
    "setdefault", "index", "count", "find", "encode", "decode", "join", "execute", "fetch",
    "fetchrow", "fetchval", "add_argument", "getenv", "environ", "open", "Path", "Literal",
}  # fmt: skip


# the pre-update report is a command-line artifact in Spanish (docs/INSTALL.md), not the web UI
NOT_INTERFACE = {"preflight.py", "preflight_cli.py", "preflight_reader.py"}

VOCAB: set[str] = set()  # words of the texts already marked in templates (filled by build_catalog)


def looks_spanish(text: str) -> bool:
    """A text meant for a person, in Spanish (a heuristic: accents, or Spanish function words)."""
    t = text.strip()
    if VOCAB and re.fullmatch(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{3,}", t) and t.lower() in VOCAB:
        return True  # a one-word label such as «Salud»
    if len(t) < 4 or ("\n" in t and len(t) > 400):
        return False
    if not re.search(r"[A-Za-zñáéíóú]{3}", t):
        return False
    if re.fullmatch(r"[\w./:\-@#%()\[\]=+*,;|<>{}$^\\]+", t) and not ACCENT.search(t):
        return False  # one token with symbols: a code, a path, a regex
    if ACCENT.search(t):
        return True
    words = re.findall(r"[a-záéíóúñ]+", t.lower())
    strict = STOP - {"no", "y", "o", "es", "en", "de", "al", "si", "lo", "le", "un"}
    return len(words) >= 2 and (
        sum(w in STOP for w in words) >= 2 or any(w in strict for w in words)
    )


def _name_of(node: ast.expr, used: set[str], index: int) -> str:
    base = ""
    n = node
    while isinstance(n, (ast.Call, ast.Subscript)):
        n = n.func if isinstance(n, ast.Call) else n.value
    if isinstance(n, ast.Name):
        base = n.id
    elif isinstance(n, ast.Attribute):
        base = n.attr
    base = re.sub(r"\W", "", base.lower()) or f"v{index}"
    name, k = base, 2
    while name in used:
        name = f"{base}{k}"
        k += 1
    used.add(name)
    return name


def _fstring_pattern(node: ast.JoinedStr) -> str | None:
    used: set[str] = set()
    parts: list[str] = []
    for i, value in enumerate(node.values):
        if isinstance(value, ast.Constant):
            parts.append(str(value.value).replace("%", "%%") if False else str(value.value))
        elif isinstance(value, ast.FormattedValue):
            parts.append(f"%({_name_of(value.value, used, i)})s")
    return "".join(parts)


_PCT = re.compile(r"%(?:\((\w+)\))?[-#0 +]*\d*(?:\.\d+)?[sdifr]")
_BRACE = re.compile(r"\{(\w*)(?:![rsa])?(?::[^{}]*)?\}")


def _format_pattern(text: str) -> str:
    """Turn ``%s`` / ``{}`` placeholders of a template string into ``%(name)s``."""
    counter = iter(range(1, 100))

    def pct(m: re.Match[str]) -> str:
        return f"%({m.group(1)})s" if m.group(1) else f"%(p{next(counter)})s"

    def brace(m: re.Match[str]) -> str:
        name = m.group(1)
        return f"%({name if name and not name.isdigit() else 'p' + str(next(counter))})s"

    return _BRACE.sub(brace, _PCT.sub(pct, text))


class Harvester(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.found: list[tuple[str, int]] = []
        self.stack: list[ast.AST] = []

    # --- context ------------------------------------------------------------------------
    def _skip_context(self) -> bool:
        parent = self.stack[-2] if len(self.stack) > 1 else None
        grand = self.stack[-3] if len(self.stack) > 2 else None
        node = self.stack[-1]
        if isinstance(parent, ast.Compare):
            return True
        if isinstance(parent, ast.Subscript) and parent.slice is node:
            return True
        if isinstance(parent, ast.Dict) and node in parent.keys:
            return True
        if isinstance(parent, (ast.Assert, ast.Delete)):
            return True
        if isinstance(parent, ast.keyword) and parent.arg in {"extra", "pattern", "alias"}:
            return True
        for ancestor in (parent, grand):
            if isinstance(ancestor, ast.Call) and _call_is_data(ancestor):
                return True
        return isinstance(parent, ast.AnnAssign) and parent.annotation is node  # annotations

    def generic_visit(self, node: ast.AST) -> None:
        self.stack.append(node)
        super().generic_visit(node)
        self.stack.pop()

    def _docstring(self, node: ast.AST) -> None:
        pass

    # --- nodes --------------------------------------------------------------------------
    def visit_Module(self, node: ast.Module) -> None:
        self._visit_body(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_body(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815
    visit_ClassDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815

    def _visit_body(self, node: ast.AST) -> None:
        body = getattr(node, "body", [])
        skip = None
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            skip = body[0]
        self.stack.append(node)
        for child in ast.iter_child_nodes(node):
            if child is skip:
                continue
            if isinstance(child, ast.expr) and getattr(node, "returns", None) is child:
                continue
            self.visit(child)
        self.stack.pop()

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        self.stack.append(node)
        pattern = _fstring_pattern(node)
        literal = re.sub(r"%\(\w+\)s", " ", pattern or "")
        if pattern and looks_spanish(literal) and not self._skip_context():
            self.found.append((pattern, node.lineno))
        self.stack.pop()  # nested expressions are not harvested

    def visit_Constant(self, node: ast.Constant) -> None:
        if not isinstance(node.value, str):
            return
        self.stack.append(node)
        text = node.value
        if looks_spanish(text) and not self._skip_context() and len(text) <= 600:
            parent = self.stack[-2] if len(self.stack) > 1 else None
            fmt = False
            if (
                isinstance(parent, ast.BinOp)
                and isinstance(parent.op, ast.Mod)
                and parent.left is node
            ):
                fmt = True
            if (
                isinstance(parent, ast.Attribute)
                and parent.attr == "format"
                and parent.value is node
            ):
                fmt = True
            self.found.append((_format_pattern(text) if fmt else text, node.lineno))
        self.stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if _is_log_call(node):
            return
        self.generic_visit(node)


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        base = f.value.id if isinstance(f.value, ast.Name) else ""
        return f"{base}.{f.attr}" if base == "re" else f.attr
    return ""


def _call_is_data(node: ast.Call) -> bool:
    return _call_name(node) in DATA_CALLS


def _is_log_call(node: ast.Call) -> bool:
    f = node.func
    if isinstance(f, ast.Attribute) and f.attr in LOG_METHODS:
        base = f.value
        name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
        return name in {"log", "logger", "logging", "_log", "_logger", "structlog", "LOG"}
    return False


def harvest_python() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        if path.name in NOT_INTERFACE:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover
            continue
        h = Harvester(path)
        h.visit(tree)
        rel = path.relative_to(ROOT).as_posix()
        for text, line in h.found:
            out.setdefault(text, []).append(f"{rel}:{line}")
        for call in ast.walk(tree):  # a text handed to _t() is marked on purpose: no heuristic
            if isinstance(call, ast.Call) and _call_name(call) in {"_t", "translate_text"}:
                for arg in call.args[:1]:
                    for const in ast.walk(arg):
                        if isinstance(const, ast.Constant) and isinstance(const.value, str):
                            out.setdefault(const.value, []).append(f"{rel}:{const.lineno}")
    return out


_JINJA_CODE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)
_LIT = re.compile(r"""(["'])((?:(?!\1)[^\\\n]|\\.)*)\1""")


# a capitalised label made of plain words («Potencias degradadas»): not a class name or a key
_LABEL = re.compile(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{3,}( [a-záéíóúñ]{2,})*")


def harvest_jinja_literals() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for path in sorted(SRC.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        for m in _JINJA_CODE.finditer(text):
            code = m.group(0)
            if re.match(r"\{%-?\s*(import|from|include|extends|block)\b", code):
                continue
            if "_(" in code or "gettext" in code:
                continue
            for lit in _LIT.finditer(code):
                s = lit.group(2)
                before = code[: lit.start()].rstrip()
                after = code[lit.end() :].lstrip()
                if before.endswith(("==", "!=", "in", "[")) or after.startswith(("==", "!=", "]")):
                    continue
                if looks_spanish(s) or _LABEL.fullmatch(s):
                    line = text.count("\n", 0, m.start()) + 1
                    out.setdefault(s, []).append(f"{path.relative_to(ROOT).as_posix()}:{line}")
    return out


_JS_CALL = re.compile(r"""ztT\((["'])((?:(?!\1)[^\\\n]|\\.)*)\1\)""")


def harvest_js() -> dict[str, list[str]]:
    """The texts the browser scripts pass to ``ztT()`` (served by ``/ui/i18n.js``)."""
    out: dict[str, list[str]] = {}
    for path in sorted((SRC / "web" / "static" / "js").glob("*.js")):
        text = path.read_text(encoding="utf-8")
        for m in _JS_CALL.finditer(text):
            msgid = m.group(2).replace("\\'", "'").replace('\\"', '"')
            line = text.count("\n", 0, m.start()) + 1
            out.setdefault(msgid, []).append(f"{path.relative_to(ROOT).as_posix()}:{line}")
    return out


def harvest_yaml() -> dict[str, list[str]]:
    """Display texts of the profiles, the default alert rules and the validators."""
    import yaml

    out: dict[str, list[str]] = {}

    def walk(node: object, rel: str) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value, rel)
        elif isinstance(node, list):
            for value in node:
                walk(value, rel)
        elif isinstance(node, str) and looks_spanish(node) and len(node) <= 600:
            out.setdefault(node, []).append(f"{rel}:1")

    for pattern in ("profiles/**/*.yaml", "alerts/*.yaml", "validations/**/*.yaml"):
        for path in sorted(ROOT.glob(pattern)):
            walk(
                yaml.safe_load(path.read_text(encoding="utf-8")), path.relative_to(ROOT).as_posix()
            )
    return out


# prompts for a model and regular expressions are never shown to a person: not catalog texts
_NOT_SHOWN = re.compile(
    r"\(\?:|\\[bdw]|^\s*LANGUAGE:|LANGUAGE: write every|JSON con el esquema indicado"
)


def build_catalog() -> Catalog:
    catalog = Catalog(
        project="zt-nms",
        header_comment="# Translations template for zt-nms (source language: Spanish).",
        charset="utf-8",
    )
    for fname, lineno, message, comments, context in extract_from_dir(
        str(SRC),
        method_map=METHODS,
        options_map=OPTIONS,
        comment_tags=(),
        strip_comment_tags=False,
    ):
        if isinstance(message, tuple):
            message = message[0]
        catalog.add(
            message,
            locations=[(f"src/ztnms/{fname}", lineno)],
            auto_comments=list(comments),
            context=context,
        )
    for message in catalog:
        if message.id and isinstance(message.id, str):
            VOCAB.update(
                re.findall(
                    r"[a-záéíóúñ]{4,}", re.sub(r"<[^>]+>|%\(\w+\)s", " ", message.id.lower())
                )
            )
    sources = (
        (harvest_yaml(), "runtime"),
        (harvest_python(), "runtime"),
        (harvest_jinja_literals(), "runtime"),
        (harvest_js(), "js"),
    )
    for source, found in sources:
        for text, where in source.items():
            if _NOT_SHOWN.search(text):
                continue
            locs = []
            for w in where[:3]:
                f, _, n = w.rpartition(":")
                locs.append((f, int(n)))
            existing = catalog.get(text)
            if existing is not None:
                if found == "js" and found not in existing.auto_comments:
                    existing.auto_comments.append(found)
                continue
            catalog.add(text, locations=locs, auto_comments=[found])
    return catalog


def main() -> int:
    catalog = build_catalog()
    pot = LOCALE / "messages.pot"
    pot.parent.mkdir(parents=True, exist_ok=True)
    if "--check" in sys.argv:
        from io import BytesIO

        buf = BytesIO()
        write_po(buf, catalog, width=100, omit_header=True, sort_by_file=True)
        current = pot.read_bytes() if pot.exists() else b""
        return 0 if buf.getvalue() in current or current.endswith(buf.getvalue()) else 1
    with pot.open("wb") as handle:
        write_po(handle, catalog, width=100, sort_by_file=True)
    print(f"{len(catalog)} messages -> {pot.relative_to(ROOT)}")
    for po in sorted(LOCALE.glob("*/LC_MESSAGES/messages.po")):
        with po.open("rb") as handle:
            current = read_po(handle, locale=po.parent.parent.name)
        current.update(catalog, no_fuzzy_matching=True)
        with po.open("wb") as handle:
            write_po(handle, current, width=100, sort_by_file=True)
        done = sum(1 for m in current if m.id and m.string)
        print(f"{po.relative_to(ROOT)}: {done}/{len(current)} translated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
