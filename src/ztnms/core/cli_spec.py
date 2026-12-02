"""The ``cli:`` block of a profile (ARCHITECTURE 5.1, ADR-011, ADR-029).

The CLOSED list of read-only commands that may be sent to a device of that family.
Pure data + the guard functions; no I/O.

Callers name a command **key**, never the text. Parameters are typed: a value is checked against
the type's pattern here, and by the caller against the inventory of that very node. There is no
free text, no control characters, no pipes.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Typed parameters. Every type has a strict pattern; the inventory check is the caller's job.
PARAM_TYPES: dict[str, re.Pattern[str]] = {
    "interface": re.compile(r"^[A-Za-z][A-Za-z0-9/.:_-]{1,63}$"),
}
# Session commands that are allowed besides the read commands: only to remove paging.
PAGING_COMMANDS = frozenset({"screen-length 0 temporary", "terminal length 0"})
READ_VERBS = frozenset({"display", "show"})
# What a command may be used FOR (audit #2): the web console, an item the poller reads, or a
# collector of the discovery (LLDP). Enforced by ``cli.service`` before any connection is opened.
# ``live``: a single value the chat asks for on demand (``AllowedCommand.value``), also over a SAFE
# console line when the usual management path is down (ADR-094).
USES = ("console", "item", "discovery", "live")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class CliRefusedError(Exception):
    """A command, key or parameter the allowed list does not permit, or a config-mode prompt."""


def _regex(value: str) -> str:
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(f"invalid regex {value!r}: {exc}") from None
    return value


class ValueSpec(BaseModel):
    """How to read ONE fact out of a command's output (what the ``live`` use reads).

    ``kind``: ``number`` (``regex`` has a group ``value``), ``text`` (same, the text is kept) or
    ``row`` (a table: groups ``ifname``, ``ip`` and ``value``; the row of one IP is taken)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    metric: str  # the closed word callers map a question or a check to, e.g. "cpu", "uptime"
    label: str
    unit: str = ""
    regex: str
    kind: str = "number"

    @field_validator("metric")
    @classmethod
    def _metric(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", value):
            raise ValueError(f"invalid metric word {value!r}")
        return value

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value not in ("number", "text", "row"):
            raise ValueError(f"unknown value kind {value!r}")
        return value

    @model_validator(mode="after")
    def _groups(self) -> ValueSpec:
        try:
            pattern = re.compile(self.regex)
        except re.error as exc:
            raise ValueError(f"invalid regex {self.regex!r}: {exc}") from None
        needed = {"ifname", "ip", "value"} if self.kind == "row" else {"value"}
        missing = needed - set(pattern.groupindex)
        if missing:
            raise ValueError(f"the regex needs a group named {sorted(missing)[0]!r}")
        return self

    def extract(self, output: str) -> float | None:
        found = re.search(self.regex, output)
        if found is None:
            return None
        try:
            return float(found.group("value"))
        except (TypeError, ValueError):
            return None

    def extract_text(self, output: str) -> str | None:
        found = re.search(self.regex, output)
        text = (found.group("value") if found else "") or ""
        return " ".join(text.split())[:120] or None

    def extract_row(self, output: str, ip: str) -> tuple[str, str] | None:
        """(interface, state) of the row whose address is ``ip`` (with or without a mask)."""
        for row in re.finditer(self.regex, output):
            if row.group("ip") == ip:
                return row.group("ifname"), " ".join(row.group("value").split())
        return None


class AllowedCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    command: str
    parser: str | None = None  # registry name, e.g. "huawei_vrp.lldp_neighbor"
    why: str = ""
    params: dict[str, str] = Field(default_factory=dict)  # placeholder -> type in PARAM_TYPES
    # Shown in the web CLI menu. Commands that need no parameter are listed first.
    web: bool = True
    # What the key is authorized for. Left out, it follows the command itself: the console when
    # ``web``; an item when it needs no parameter and no collector parses it; the discovery when a
    # parser reads it (a collector's command is not something to point a regex at). Say it
    # explicitly (``uses: [console, item, discovery]``) to widen or narrow it.
    uses: list[str] | None = None
    # A number the command yields (what ``live`` reads). Only for commands without parameters.
    value: ValueSpec | None = None

    @field_validator("uses")
    @classmethod
    def _known_uses(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            bad = sorted(set(value) - set(USES))
            if bad:
                raise ValueError(f"unknown use(s) {bad}; known: {list(USES)}")
        return value

    @property
    def resolved_uses(self) -> frozenset[str]:
        if self.uses is not None:
            return frozenset(self.uses)
        out: set[str] = set()
        if self.web:
            out.add("console")
        if self.parser:
            out.add("discovery")
        elif not self.params:
            out.add("item")
        return frozenset(out)

    @field_validator("command")
    @classmethod
    def _no_junk(cls, value: str) -> str:
        if _CONTROL.search(value) or "|" in value or ";" in value or "&" in value:
            raise ValueError(f"control characters, pipes or separators in {value!r}")
        return " ".join(value.split())


class CliSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    read_verb: str
    prompt_regex: str
    config_prompt_regex: str
    more_regex: str = r"\s*-{2,}\s*More\s*-{2,}\s*$"
    quit: str = "quit"
    session_setup: list[str] = Field(default_factory=list)
    allowed: dict[str, AllowedCommand]

    @field_validator("prompt_regex", "config_prompt_regex", "more_regex")
    @classmethod
    def _regexes(cls, value: str) -> str:
        return _regex(value)

    @field_validator("read_verb")
    @classmethod
    def _verb(cls, value: str) -> str:
        if value not in READ_VERBS:
            raise ValueError(f"read_verb must be one of {sorted(READ_VERBS)}")
        return value

    @field_validator("session_setup")
    @classmethod
    def _setup(cls, values: list[str]) -> list[str]:
        for v in values:
            if v not in PAGING_COMMANDS:
                raise ValueError(f"session_setup may only remove paging, got {v!r}")
        return values

    @model_validator(mode="after")
    def _commands(self) -> CliSpec:
        for key, item in self.allowed.items():
            if not _KEY_RE.match(key):
                raise ValueError(f"invalid command key {key!r}")
            if not item.command.startswith(self.read_verb + " "):
                raise ValueError(f"{key}: a command must start with {self.read_verb!r}")
            declared = set(_PLACEHOLDER.findall(item.command))
            if declared != set(item.params):
                raise ValueError(
                    f"{key}: placeholders {sorted(declared)} != params {sorted(item.params)}"
                )
            for name, ptype in item.params.items():
                if ptype not in PARAM_TYPES:
                    raise ValueError(f"{key}: unknown parameter type {ptype!r} for {name!r}")
            if ("live" in item.resolved_uses) != (item.value is not None):
                raise ValueError(f"{key}: «live» and «value» go together")
            if item.params and ({"item", "discovery", "live"} & item.resolved_uses):
                raise ValueError(f"{key}: a command with parameters is only for the console")
        return self

    def check_use(self, key: str, use: str) -> None:
        """Raise ``CliRefusedError`` unless ``key`` is in the list AND authorized for ``use``."""
        if use not in USES:
            raise CliRefusedError(f"unknown use {use!r}")
        item = self.allowed.get(key)
        if item is None:
            raise CliRefusedError(f"command key {key!r} is not in the allowed list")
        if use not in item.resolved_uses:
            raise CliRefusedError(f"command key {key!r} is not authorized for {use}")


def build_command(spec: CliSpec, key: str, params: dict[str, str] | None = None) -> str:
    """The exact text for an allowed key, with validated parameters. Raises CliRefusedError."""
    item = spec.allowed.get(key)
    if item is None:
        raise CliRefusedError(f"command key {key!r} is not in the allowed list")
    params = params or {}
    extra = set(params) - set(item.params)
    if extra:
        raise CliRefusedError(f"{key}: unexpected parameter(s) {sorted(extra)}")
    text = item.command
    for name, ptype in item.params.items():
        value = params.get(name)
        if value is None:
            raise CliRefusedError(f"{key} needs the parameter {name!r}")
        if not PARAM_TYPES[ptype].match(value):
            raise CliRefusedError(f"invalid value for parameter {name!r}")
        text = text.replace("{" + name + "}", value)
    return text


def guard_line(spec: CliSpec, line: str, allowed_lines: set[str]) -> str:
    """The single gate every line passes just before it is sent to the device."""
    if _CONTROL.search(line):
        raise CliRefusedError("control characters are not allowed")
    if line in spec.session_setup or line == spec.quit:
        return line
    if line not in allowed_lines or not line.startswith(spec.read_verb + " ") or "|" in line:
        raise CliRefusedError(f"refused to send {line!r}: not an allowed read-only command")
    return line


def spec_from_mapping(data: Any) -> CliSpec:
    return CliSpec.model_validate(data)
