"""A quick look at a SAMPLE of an import batch before confirming it: for one node per vendor/type
(up to ``MAX_SAMPLE``) it asks, read-only and with short timeouts, what a discovery would find.

It answers «does this node respond with this credential, and does it expose interfaces, CPU and
the system identity?». It is a sample, not the discovery: nothing is stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ztnms.modules.snmp.client import SnmpClient, SnmpError

MAX_SAMPLE = 10
SYS_DESCR, SYS_OBJECT_ID = "1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.2.0"  # SNMPv2-MIB (system)
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"  # IF-MIB::ifDescr
CPU_LOAD = "1.3.6.1.2.1.25.3.3.1.2"  # HOST-RESOURCES-MIB::hrProcessorLoad


@dataclass(frozen=True, slots=True)
class ProbeResult:
    ok: bool
    summary: str
    checks: list[tuple[str, bool]]


def pick_sample(rows: list[Any]) -> list[Any]:
    """One pending node per (vendor hint, node type), up to MAX_SAMPLE, in file order."""
    seen: set[tuple[str, str]] = set()
    out: list[Any] = []
    for r in rows:
        data = r.data or {}
        if data.get("kind") != "node" or r.status != "pending" or not r.mgmt_ip:
            continue
        key = ((data.get("hint_vendor") or "").lower(), (data.get("tipo_nodo") or "").lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
        if len(out) >= MAX_SAMPLE:
            break
    return out


async def probe(host: str, profile: Any) -> ProbeResult:
    """Identity GET plus a one-row look at interfaces and CPU. Never raises for SNMP problems."""
    checks: list[tuple[str, bool]] = []
    try:
        async with SnmpClient(host, profile, timeout=3.0, retries=0) as client:
            got = await client.get([SYS_DESCR, SYS_OBJECT_ID])
            descr = str(got.get(SYS_DESCR) or "")[:80]
            checks.append(("identidad", bool(got.get(SYS_OBJECT_ID))))
            for label, root in (("interfaces", IF_DESCR), ("CPU", CPU_LOAD)):
                found = await client.walk(root, max_pdus=1, max_seconds=4.0, max_repetitions=1)
                checks.append((label, bool(found.rows)))
    except SnmpError as exc:
        return ProbeResult(False, f"Sin respuesta: {exc.message}", checks)
    except (TimeoutError, OSError):
        return ProbeResult(False, "Sin respuesta: tiempo de espera agotado.", checks)
    return ProbeResult(True, descr or "responde", checks)
