"""Extract a POP mnemonic from a device row, using editable rules (ADR-037/040).

Order of authority: the value of the file's POP column (when the row has one) beats any rule; a rule
(first enabled match by vendor/role, by ``position``) reads the hostname; no rule means no mnemonic.
Every candidate is validated: the rule's ``validate_pattern`` decides what looks like a mnemonic, so
``PCS`` in ``...-PCS-ZM982`` is never taken for one. Nothing here knows a company or a vendor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import pops
from ztnms.core.models import NemonicoRule

STRATEGIES = ("last_segment", "regex", "column_only")
MAX_HOSTNAME = 255
_NESTED_QUANTIFIER = re.compile(r"\([^)]*[+*][^)]*\)\s*[+*{]")  # (a+)+ : catastrophic backtracking

Status = Literal["ok", "invalid", "none"]


class RuleError(ValueError):
    """A rule definition is not acceptable (message in Spanish, shown to the operator)."""


@dataclass(frozen=True, slots=True)
class Extraction:
    nemonico: str | None
    status: Status
    source: str  # "columna" | "regla" | ""
    rule: str | None
    reason: str


def _norm(text: str | None) -> str:
    return (text or "").strip().lower()


def matches(rule: NemonicoRule, vendor: str | None, role: str | None) -> bool:
    if not rule.enabled:
        return False
    rv, rr = _norm(rule.match_vendor), _norm(rule.match_role)
    return (not rv or rv in _norm(vendor)) and (not rr or rr in _norm(role))


def _checked(candidate: str, rule: NemonicoRule, where: str) -> Extraction:
    code = candidate.strip().upper()
    if not re.search(rule.validate_pattern, code):
        return Extraction(
            None,
            "invalid",
            "regla",
            rule.name,
            f"«{candidate}» no tiene forma de nemónico ({where}).",
        )
    try:
        valid = pops.validate_nemonico(code)
    except pops.PopError as exc:
        return Extraction(None, "invalid", "regla", rule.name, str(exc))
    return Extraction(valid, "ok", "regla", rule.name, f"{where}: {valid}")


def extract(
    rules: list[NemonicoRule],
    *,
    hostname: str | None,
    vendor: str | None = None,
    role: str | None = None,
    column: str | None = None,
) -> Extraction:
    """The mnemonic of one row (see the module docstring for the order of authority)."""
    if column and column.strip():
        try:
            code = pops.validate_nemonico(column)
        except pops.PopError as exc:
            return Extraction(None, "invalid", "columna", None, str(exc))
        return Extraction(code, "ok", "columna", None, "valor de la columna POP")
    rule = next((r for r in rules if matches(r, vendor, role)), None)
    if rule is None:
        return Extraction(None, "none", "", None, "ninguna regla aplica a este vendor/rol.")
    if rule.strategy == "column_only":
        return Extraction(
            None, "none", "regla", rule.name, "esta regla no lee el hostname: falta la columna POP."
        )
    name = (hostname or "").strip()[:MAX_HOSTNAME]
    if not name:
        return Extraction(None, "none", "regla", rule.name, "la fila no tiene hostname.")
    if rule.strategy == "last_segment":
        parts = [p for p in name.split(rule.separator or "-") if p]
        if len(parts) <= rule.segment_from_end:  # a bare name is not "<prefix>-<pop>"
            return Extraction(
                None, "none", "regla", rule.name, "el hostname no tiene los segmentos necesarios."
            )
        return _checked(parts[-rule.segment_from_end], rule, f"segmento -{rule.segment_from_end}")
    if rule.strategy == "regex" and rule.pattern:
        m = re.search(rule.pattern, name, re.IGNORECASE)
        if m is None:
            return Extraction(None, "none", "regla", rule.name, "el patrón no encontró nada.")
        group = m.groupdict().get("pop") or (m.group(1) if m.groups() else m.group(0))
        return _checked(group, rule, "patrón")
    return Extraction(None, "none", "regla", rule.name, "estrategia sin datos suficientes.")


def check_rule(
    *,
    name: str,
    strategy: str,
    separator: str,
    segment_from_end: int,
    pattern: str | None,
    validate_pattern: str,
) -> None:
    """Reject a definition the engine could not run safely."""
    if not name.strip():
        raise RuleError("La regla necesita un nombre.")
    if strategy not in STRATEGIES:
        raise RuleError(f"Estrategia desconocida: {strategy}.")
    if not 1 <= segment_from_end <= 20:
        raise RuleError("El segmento debe estar entre 1 y 20 (contado desde el final).")
    if strategy == "last_segment" and not separator:
        raise RuleError("Indique el separador de segmentos.")
    for label, pat in (("patrón", pattern), ("validación", validate_pattern)):
        if pat is None or pat == "":
            if label == "validación" or strategy == "regex":
                raise RuleError(f"Falta el {label}.")
            continue
        if len(pat) > 200:
            raise RuleError(f"El {label} es demasiado largo (máx. 200).")
        if _NESTED_QUANTIFIER.search(pat):
            raise RuleError(f"El {label} tiene cuantificadores anidados (riesgo de bloqueo).")
        try:
            re.compile(pat)
        except re.error as exc:
            raise RuleError(f"El {label} no es una expresión regular válida: {exc}.") from None


async def load_rules(db: AsyncSession, *, only_enabled: bool = True) -> list[NemonicoRule]:
    stmt = select(NemonicoRule).order_by(NemonicoRule.position, NemonicoRule.id)
    if only_enabled:
        stmt = stmt.where(NemonicoRule.enabled.is_(True))
    return list((await db.execute(stmt)).scalars())
