"""Backoff for targets that do not answer the monitoring protocol (M16, ADR-080).

zt-nms has NO independent reachability probe: availability is decided by SNMP (``sysUpTime`` GET
of the status check and the poller's own reads, see ``discovery.status``). So the only silence it
can establish is «no answer by the effective check», and that is what this machine calls
:attr:`Availability.UNREACHABLE`. It never means «down».

Every state below is kept apart; only ``UNREACHABLE`` backs off:

* ``REACHABLE``        the device answered (degraded or not): normal cadence;
* ``TRANSIENT``        silence, fewer than ``after`` consecutive reads: never enough to act on;
* ``UNREACHABLE``      ``after`` or more consecutive silent reads and no other sign of life;
* ``ALIVE_ELSEWHERE``  silent for SNMP but seen alive through another protocol (a fresh LLDP
                       sighting by a neighbour or a trap): the agent is the problem, not the box;
* ``CREDENTIAL``       access refused (wrong community, user or keys): fix the credential, backing
                       off would only hide it;
* ``OUT_OF_WINDOW``    outside the collection hours: nothing is attempted, nothing is a failure;
* ``MAINTENANCE``      an operator-declared maintenance window (input; not yet modelled in zt-nms).

A backoff stretches the gap between attempts to 2, 4, 8... cycles up to ``max_cycles``. The gap is a
whole number of nominal intervals, so the deadline stays on the nominal grid (the anchoring of the
M16 fix is never lost) and a per-host deterministic extra cycle keeps a mass outage from probing
all at once. Recovery needs no special case: the first answer returns the gap to one cycle and the
next attempt falls on the grid at the host's own phase offset, under the usual quotas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import blake2s

from ztnms.modules.snmp.client import ErrorKind

ACCESS_FAILURES = frozenset(
    {
        ErrorKind.UNKNOWN_USER,
        ErrorKind.AUTH_FAILURE,
        ErrorKind.DECRYPTION,
        ErrorKind.SECURITY_LEVEL,
        ErrorKind.NO_ACCESS,
    }
)


class Availability(StrEnum):
    REACHABLE = "reachable"
    TRANSIENT = "transient_timeout"
    UNREACHABLE = "unreachable_by_check"
    ALIVE_ELSEWHERE = "alive_other_protocol"
    CREDENTIAL = "credential"
    OUT_OF_WINDOW = "out_of_window"
    MAINTENANCE = "maintenance"


LABELS = {
    Availability.REACHABLE: "responde",
    Availability.TRANSIENT: "timeout transitorio",
    Availability.UNREACHABLE: "sin respuesta SNMP persistente",
    Availability.ALIVE_ELSEWHERE: "vivo por otro protocolo, sin respuesta SNMP",
    Availability.CREDENTIAL: "credencial rechazada",
    Availability.OUT_OF_WINDOW: "fuera de horario",
    Availability.MAINTENANCE: "en mantenimiento",
}


@dataclass(frozen=True, slots=True)
class Backoff:
    after: int = 3  # consecutive silent reads before backing off (never fewer than 2)
    max_cycles: int = 8  # longest gap, in cycles; 1 turns the backoff off

    def __post_init__(self) -> None:
        if self.after < 2:
            raise ValueError("un timeout aislado no puede activar el backoff (after >= 2)")
        if self.max_cycles < 1:
            raise ValueError("max_cycles debe ser al menos 1")


def classify(
    *,
    answered: bool,
    failure_kind: ErrorKind | None,
    fail_count: int,
    policy: Backoff,
    alive_elsewhere: bool = False,
    in_window: bool = True,
    in_maintenance: bool = False,
) -> Availability:
    """The availability of one target after a read. ``fail_count`` counts consecutive silent
    reads INCLUDING this one. Order matters: what the operator declared wins over what was read."""
    if in_maintenance:
        return Availability.MAINTENANCE
    if not in_window:
        return Availability.OUT_OF_WINDOW
    if answered:
        return Availability.REACHABLE
    if failure_kind in ACCESS_FAILURES:
        return Availability.CREDENTIAL
    if failure_kind not in (None, ErrorKind.TIMEOUT):
        return Availability.REACHABLE  # it answered, with an error or a malformed reply
    if fail_count < policy.after:
        return Availability.TRANSIENT
    return Availability.ALIVE_ELSEWHERE if alive_elsewhere else Availability.UNREACHABLE


def multiplier(state: Availability, fail_count: int, policy: Backoff) -> int:
    """Cycles between attempts: 1 except for ``UNREACHABLE``, then 2, 4, 8... up to the cap."""
    if state is not Availability.UNREACHABLE or policy.max_cycles <= 1:
        return 1
    steps = max(1, fail_count - policy.after + 1)
    return int(min(policy.max_cycles, 2 ** min(steps, 16)))


def gap_cycles(host: str, state: Availability, fail_count: int, policy: Backoff) -> int:
    """The multiplier plus a stable per-host extra cycle (never above the cap) so hosts that failed
    together do not all probe in the same cycle."""
    base = multiplier(state, fail_count, policy)
    if base < 4:
        return base
    spread = int.from_bytes(blake2s(f"{host}/backoff".encode(), digest_size=2).digest(), "big")
    return min(policy.max_cycles, base + spread % (base // 2))


def push_slot(slot: datetime, interval_s: int, gap: int) -> datetime:
    """Move an already-anchored deadline ``gap - 1`` whole intervals ahead: still on the grid."""
    return slot + timedelta(seconds=interval_s) * max(0, gap - 1)
