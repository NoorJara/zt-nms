"""Hop-by-hop LSP trace over an explicitly supplied LFIB snapshot (M13, LDP/MPLS).

Input is a capture of every router's label forwarding table (what MPLS-LSR-MIB's in-segment /
out-segment / cross-connect tables say: in-label -> out-label + next hop). The tracer follows one
FEC from its ingress: push the ingress label, then at each router look up the incoming label until
the label is popped (egress) or the path breaks. It only reads the supplied capture: there is no
live query, and it reports exactly where and why a trace stops (loop, missing entry, unknown hop).
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

MAX_HOPS = 32
IMPLICIT_NULL = 3  # a router that advertises 3 asks its upstream neighbour to pop the label


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    in_label: int = Field(ge=16, le=1048575)
    out_label: int = Field(ge=0, le=1048575)  # 3 = pop (implicit null), 0 = explicit null
    next_hop: IPv4Address | None = None  # None at the egress (nothing left to forward to)


class Ingress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fec: IPv4Network
    label: int = Field(ge=16, le=1048575)  # label pushed by the ingress for this FEC
    next_hop: IPv4Address


class RouterLfib(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: IPv4Address
    site: str | None = Field(default=None, max_length=20)
    lfib: list[Entry] = Field(default_factory=list, max_length=4096)
    ingress: list[Ingress] = Field(default_factory=list, max_length=1024)


class LfibSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observed_at: AwareDatetime
    routers: list[RouterLfib] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _unique(self) -> LfibSnapshot:
        ids = [r.id for r in self.routers]
        if len(set(ids)) != len(ids):
            raise ValueError("La captura contiene router IDs repetidos.")
        for r in self.routers:
            labels = [e.in_label for e in r.lfib]
            if len(set(labels)) != len(labels):
                raise ValueError(f"El router {r.id} repite una etiqueta de entrada.")
        return self


class TraceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot: LfibSnapshot
    origin: IPv4Address
    fec: IPv4Network


def trace(request: TraceRequest) -> dict[str, object]:
    """The LSP of ``fec`` from ``origin``: hops with the label seen at each, and how it ends."""
    by_id = {r.id: r for r in request.snapshot.routers}
    start = by_id.get(request.origin)
    if start is None:
        return _result(request, [], "unknown_origin", "El origen no está en la captura.")
    push = next((i for i in start.ingress if i.fec == request.fec), None)
    if push is None:
        return _result(request, [], "no_binding", "El origen no tiene etiqueta para ese FEC.")
    hops: list[dict[str, object]] = [
        {"router": str(start.id), "site": start.site, "action": "push", "out_label": push.label}
    ]
    label, at = push.label, push.next_hop
    seen: set[tuple[IPv4Address, int]] = set()
    while len(hops) <= MAX_HOPS:
        router = by_id.get(at)
        if router is None:
            return _result(request, hops, "unknown_hop", f"El salto {at} no está en la captura.")
        if (router.id, label) in seen:
            return _result(request, hops, "loop", f"Bucle: {router.id} ya vio la etiqueta {label}.")
        seen.add((router.id, label))
        entry = next((e for e in router.lfib if e.in_label == label), None)
        if entry is None:
            return _result(
                request, hops, "no_entry", f"{router.id} no tiene entrada para la etiqueta {label}."
            )
        if entry.out_label == IMPLICIT_NULL or entry.next_hop is None:
            hops.append(
                {
                    "router": str(router.id),
                    "site": router.site,
                    "action": "egress",
                    "in_label": label,
                }
            )
            return _result(request, hops, "complete", "La etiqueta se retira en el egress.")
        hops.append(
            {
                "router": str(router.id),
                "site": router.site,
                "action": "swap",
                "in_label": label,
                "out_label": entry.out_label,
            }
        )
        label, at = entry.out_label, entry.next_hop
    return _result(request, hops, "too_long", f"Más de {MAX_HOPS} saltos.")


def _result(
    request: TraceRequest, hops: list[dict[str, object]], outcome: str, detail: str
) -> dict[str, object]:
    return {
        "origin": str(request.origin),
        "fec": str(request.fec),
        "observed_at": request.snapshot.observed_at.isoformat(),
        "outcome": outcome,
        "detail": detail,
        "hops": hops,
    }
