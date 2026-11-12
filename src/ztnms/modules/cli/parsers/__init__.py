"""CLI output parsers (ARCHITECTURE 5.1, ADR-029): pure functions text -> typed records.

A parser that does not recognise an output raises :class:`ParseError` naming the line; it never
invents data. Parsers are registered by the name a profile gives in ``cli.allowed.<key>.parser``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class ParseError(Exception):
    """The output does not look like what the parser knows. ``line`` is the first odd line."""

    def __init__(self, message: str, line: str = "") -> None:
        super().__init__(f"{message}: {line!r}" if line else message)
        self.line = line


REGISTRY: dict[str, Callable[[str], list[Any]]] = {}


def register(name: str) -> Callable[[Callable[[str], list[Any]]], Callable[[str], list[Any]]]:
    def deco(fn: Callable[[str], list[Any]]) -> Callable[[str], list[Any]]:
        REGISTRY[name] = fn
        return fn

    return deco


def get_parser(name: str) -> Callable[[str], list[Any]]:
    from ztnms.modules.cli.parsers import lldp  # noqa: F401  (registers the LLDP parsers)

    try:
        return REGISTRY[name]
    except KeyError:
        raise KeyError(f"no parser registered as {name!r}") from None
