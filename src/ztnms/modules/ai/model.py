"""Evidence model of the operational assistant (M15). Pure: no database, no network.

Every statement of a report is a :class:`Claim` that points to :class:`Evidence` by id. A claim has
a *kind* (what sort of knowledge it is) and a *confidence*; :func:`verify` enforces the rules for
any reasoning provider, so a provider cannot invent a reference or promote a guess to a fact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# What sort of knowledge a statement is.
OBSERVED = "observed"  # read from zt-nms' own saved measurements or records
IMPORTED = "imported"  # given by an external source (graph, document); not verified by zt-nms
INFERRED = "inferred"  # computed from other evidence (impact, alternative route)
UNKNOWN = "unknown"  # nothing supports an answer
KINDS = (OBSERVED, IMPORTED, INFERRED, UNKNOWN)

CONFIRMED = "confirmed"
PROBABLE = "probable"
INDETERMINATE = "indeterminate"
INSUFFICIENT = "insufficient"
CONFIDENCE = (CONFIRMED, PROBABLE, INDETERMINATE, INSUFFICIENT)  # strongest first
LABELS = {
    CONFIRMED: "Confirmado",
    PROBABLE: "Probable",
    INDETERMINATE: "Indeterminado",
    INSUFFICIENT: "Datos insuficientes",
}
KIND_LABELS = {
    OBSERVED: "Hecho observado",
    IMPORTED: "Dato importado",
    INFERRED: "Inferencia",
    UNKNOWN: "Desconocido",
}
FRESH_S = 15 * 60  # a reading older than this cannot confirm a current state


@dataclass(frozen=True, slots=True)
class Evidence:
    id: str
    tool: str
    kind: str
    text: str
    source: str
    at: datetime | None = None
    age_s: int | None = None
    href: str | None = None
    suspicious: bool = False  # a document quote that reads like an instruction

    @property
    def fresh(self) -> bool:
        return self.age_s is not None and self.age_s <= FRESH_S


@dataclass(frozen=True, slots=True)
class Claim:
    text: str
    kind: str
    confidence: str
    refs: tuple[str, ...] = ()
    section: str = "what"  # what | impact


@dataclass(frozen=True, slots=True)
class Check:
    """A safe verification the operator can do: always a read-only screen of zt-nms."""

    label: str
    href: str


@dataclass(slots=True)
class Report:
    scope: dict[str, Any]
    summary: str
    claims: list[Claim] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    confidence: str = INSUFFICIENT
    provider: str = "rules"
    tools: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # claims dropped by ``verify``

    def by_section(self, section: str) -> list[Claim]:
        return [c for c in self.claims if c.section == section]

    def evidence_of(self, claim: Claim) -> list[Evidence]:
        index = {e.id: e for e in self.evidence}
        return [index[r] for r in claim.refs if r in index]

    @property
    def citations(self) -> list[Evidence]:
        return [e for e in self.evidence if e.tool == "docs"]


def weakest(levels: list[str]) -> str:
    return max(levels, key=CONFIDENCE.index) if levels else INSUFFICIENT


def verify(report: Report) -> Report:
    """Enforce the evidence rules on a report from ANY provider (mutates and returns it).

    * a claim that is not ``unknown`` needs at least one reference, and every reference must exist
      in the report's evidence: otherwise it is dropped and listed in ``rejected``;
    * ``observed`` needs observed evidence, ``imported`` imported or observed, ``inferred`` any;
    * ``confirmed`` needs fresh observed evidence; otherwise it is lowered to ``probable``;
    * evidence flagged as suspicious never supports a claim.
    """
    index = {e.id: e for e in report.evidence}
    kept: list[Claim] = []
    for claim in report.claims:
        if claim.kind not in KINDS or claim.confidence not in CONFIDENCE:
            report.rejected.append(f"Afirmación con tipo o confianza inválidos: {claim.text[:80]}")
            continue
        if claim.kind == UNKNOWN:
            kept.append(Claim(claim.text, UNKNOWN, INSUFFICIENT, claim.refs, claim.section))
            continue
        cited = [index.get(ref) for ref in claim.refs]
        if not claim.refs or any(e is None for e in cited):
            report.rejected.append(f"Cita inexistente o ausente: {claim.text[:80]}")
            continue
        support = [e for e in cited if e is not None]
        if any(e.suspicious for e in support):
            report.rejected.append(f"Evidencia con instrucciones, no usada: {claim.text[:80]}")
            continue
        kinds = {e.kind for e in support}
        if claim.kind == OBSERVED and OBSERVED not in kinds:
            report.rejected.append(f"Hecho sin evidencia observada: {claim.text[:80]}")
            continue
        confidence = claim.confidence
        if confidence == CONFIRMED and not any(e.kind == OBSERVED and e.fresh for e in support):
            confidence = PROBABLE
        kept.append(Claim(claim.text, claim.kind, confidence, claim.refs, claim.section))
    report.claims = kept
    known = [c for c in kept if c.kind != UNKNOWN and c.section == "what"]
    # documents describe the product, not the network: they set the level only when alone
    operational = [c for c in known if c.kind != IMPORTED]
    report.confidence = weakest([c.confidence for c in operational or known])
    return report
