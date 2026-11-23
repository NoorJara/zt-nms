"""Exact trap normalization and evidence rules for M17. No device I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from ztnms.modules.alerting import traps

STP_CHANGE = "1.3.6.1.2.1.17.0.2"  # BRIDGE-MIB topologyChange (enterprise-specific, code 2)
WINDOW_S = 120
SILENCE_S = 120
COOLDOWN_S = 300
MAX_EVIDENCE = 48
RULE = "l2-correlation-v1"
STRONG = frozenset({"guard", "mac_flap", "storm"})
KINDS = STRONG | {"stp", "interface_down", "interface_up", "recovery"}
LABELS = {
    "isolated": "Señal aislada",
    "suspected": "Loop sospechado",
    "confirmed": "Loop confirmado",
    "recovering": "Recuperándose",
    "recovered": "Recuperado",
    "insufficient": "Evidencia insuficiente",
}
KIND_LABELS = {
    "guard": "Protección de loop", "mac_flap": "Movimiento MAC", "storm": "Tormenta",
    "stp": "Cambio STP", "interface_down": "Interfaz caída", "interface_up": "Interfaz activa",
    "recovery": "Recuperación explícita",
}  # fmt: skip
OID = re.compile(r"(?:[0-2])(?:\.[0-9]{1,10}){1,63}\Z")
MAC = re.compile(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\Z", re.I)
BUILTINS = {
    STP_CHANGE: "stp",
    traps.LINK_DOWN: "interface_down",
    traps.LINK_UP: "interface_up",
}


@dataclass(frozen=True, slots=True)
class Profile:
    kind: str
    port: str | None = None
    other_port: str | None = None
    vlan: str | None = None
    mac: str | None = None


def profiles(raw: dict[str, dict[str, str]]) -> dict[str, Profile]:
    """Use exact OIDs from an audited mapping, never labels guessed from a MIB."""
    if len(raw) > 64:
        raise ValueError("M17 admite hasta 64 mapeos de traps")
    out = {}
    for oid, values in raw.items():
        fields = [v for k, v in values.items() if k != "kind"]
        if (
            oid in BUILTINS
            or not OID.fullmatch(oid)
            or values.get("kind") not in KINDS
            or any(k not in {"kind", "port", "other_port", "vlan", "mac"} for k in values)
            or any(not OID.fullmatch(v) for v in fields)
            or len(set(fields)) != len(fields)
        ):
            raise ValueError("Mapeo M17 inválido o reservado")
        out[oid] = Profile(**values)
    return out


def _integer(value: str | None, maximum: int) -> int | None:
    if value and value.isascii() and value.isdecimal() and len(value) <= 10:
        n = int(value)
        if 0 < n <= maximum:
            return n
    return None


def _mac(value: str | None) -> str | None:
    if value and MAC.fullmatch(value):
        return value.replace("-", ":").lower()
    if value and re.fullmatch(r"0x[0-9a-fA-F]{12}", value):
        return ":".join(value[i : i + 2].lower() for i in range(2, 14, 2))
    return None


def normalize(d: traps.Decoded, mappings: dict[str, Profile]) -> dict[str, Any] | None:
    oid = d.trap_oid or ""
    builtin = BUILTINS.get(oid)
    profile = mappings.get(oid)
    if builtin:
        kind, provenance = builtin, "BRIDGE-MIB" if builtin == "stp" else "IF-MIB/SNMPv2-MIB"
        port = traps.interface_index(d) if builtin != "stp" else None
        ports = [port] if port and port <= 2**31 - 1 else []
        vlan, mac = None, None
    elif profile:
        kind, provenance = profile.kind, "mapeo autorizado"
        keys = {profile.port, profile.other_port, profile.vlan, profile.mac} - {None}
        values: dict[str, traps.Varbind] = {}
        repeated = set()
        for var in d.varbinds:
            if var.oid in keys:
                if var.oid in values:
                    repeated.add(var.oid)
                values[var.oid] = var

        def value(key: str | None, kinds: set[str]) -> str | None:
            row = values.get(key or "")
            if row is None or row.oid in repeated or row.kind not in kinds:
                return None
            return ("0x" + row.octets_hex) if row.octets_hex else row.value

        numeric = {"Integer", "Integer32", "Unsigned32", "Gauge32"}
        ports = sorted({
            n for key in (profile.port, profile.other_port)
            if key and (n := _integer(value(key, numeric), 2**31 - 1)) is not None
        })  # fmt: skip
        vlan = _integer(value(profile.vlan, numeric), 4094)
        mac = _mac(value(profile.mac, {"OctetString"}))
    else:
        return None
    partial = (
        (kind == "mac_flap" and (mac is None or len(ports) != 2))
        or (kind != "stp" and not ports)
        or (profile is not None and profile.vlan is not None and vlan is None)
        or (profile is not None and profile.mac is not None and mac is None)
    )
    return {
        "kind": kind, "ports": ports, "vlan": vlan, "mac": mac, "provenance": provenance,
        "partial": partial, "state": "insufficient" if partial else "isolated", "rule": RULE,
    }  # fmt: skip


def related(a: dict[str, Any], b: dict[str, Any], lldp: set[tuple[int, int, int, int]]) -> bool:
    if a["mac"] and b["mac"] and a["mac"] != b["mac"]:
        return False
    if a["node"] == b["node"]:
        return not a["ports"] or not b["ports"] or bool(set(a["ports"]) & set(b["ports"]))
    return any(
        (a["node"], x, b["node"], y) in lldp or (b["node"], y, a["node"], x) in lldp
        for x in a["ports"]
        for y in b["ports"]
    )


def classify(
    signals: list[dict[str, Any]], lldp: set[tuple[int, int, int, int]]
) -> tuple[str, str, list[int]]:
    active = [s for s in signals if not s["partial"] and s["kind"] != "recovery"]
    pairs = [
        (a, b) for a, b in combinations(active, 2) if a["vlan"] == b["vlan"]
    ]  # fmt: skip
    for a, b in pairs:
        kinds = {a["kind"], b["kind"]}
        if len(kinds & STRONG) >= 2 and related(a, b, lldp):
            return (
                "confirmed",
                "dos familias independientes en puertos relacionados",
                [a["id"], b["id"]],
            )
    for a, b in pairs:
        if a["kind"] == b["kind"] == "stp" and a["node"] != b["node"]:
            return "suspected", "cambios STP en dos nodos del sitio", [a["id"], b["id"]]
        if {a["kind"], b["kind"]} & STRONG and a["kind"] != b["kind"] and related(a, b, lldp):
            return "suspected", "una señal de loop y otra señal compatible", [a["id"], b["id"]]
    for a in active:
        if a["kind"] not in {"interface_up", "interface_down"}:
            continue
        changes = [
            b for b in active if b["node"] == a["node"] and b["vlan"] == a["vlan"]
            and b["ports"] == a["ports"] and b["kind"] in {"interface_up", "interface_down"}
        ]  # fmt: skip
        if len(changes) >= 3 and len({b["kind"] for b in changes}) == 2:
            return (
                "suspected",
                "cambios repetidos en la misma interfaz",
                [b["id"] for b in changes[:3]],
            )
    if any(s["partial"] for s in signals):
        return "insufficient", "faltan campos requeridos en el trap", []
    return "isolated", "una señal por sí sola no acredita un loop", []
