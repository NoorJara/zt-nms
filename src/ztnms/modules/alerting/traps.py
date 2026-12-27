"""SNMP v2c trap decoding (pure) and the trap pipeline (ADR-036 D3).

The receiver decodes datagrams itself (pysnmp's protocol modules, no engine): that is what lets it
keep a record of traps a normal engine silently drops (wrong community, unknown source). Nothing a
sender controls can crash it: every datagram is decoded defensively and rate limited when untrusted.
The community string is NEVER stored or logged, only whether it was accepted."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from pyasn1.codec.ber import decoder, encoder
from pyasn1.error import PyAsn1Error
from pysnmp.proto import api
from pysnmp.proto.api import v2c as pmod

SYS_UPTIME_0 = "1.3.6.1.2.1.1.3.0"
SNMP_TRAP_OID_0 = "1.3.6.1.6.3.1.1.4.1.0"
# snmpTrapCommunity.0 carries the community of a forwarded v1 trap: it is a secret, never stored
SNMP_TRAP_COMMUNITY_0 = "1.3.6.1.6.3.18.1.4.0"
LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
LINK_UP = "1.3.6.1.6.3.1.1.5.4"
COLD_START = "1.3.6.1.6.3.1.1.5.1"
WARM_START = "1.3.6.1.6.3.1.1.5.2"
AUTH_FAILURE = "1.3.6.1.6.3.1.1.5.5"
IF_INDEX = "1.3.6.1.2.1.2.2.1.1"
SEVERITY = {LINK_DOWN: "warning", COLD_START: "warning", WARM_START: "info",
            AUTH_FAILURE: "warning"}  # fmt: skip
MAX_VARBINDS = 32
MAX_VALUE = 200
MAX_DATAGRAM = 16384


class TrapError(Exception):
    """The datagram is not a usable v2c trap. ``kind`` says why (it becomes an event)."""

    def __init__(self, kind: str, message: str = "") -> None:
        super().__init__(message or kind)
        self.kind = kind  # malformed | unsupported_version | not_a_trap


@dataclass(frozen=True, slots=True)
class Varbind:
    oid: str
    value: str
    kind: str
    octets_hex: str | None = None


@dataclass(slots=True)
class Decoded:
    version: int
    community: str
    inform: bool
    request_id: int
    uptime: int | None
    trap_oid: str | None
    varbinds: list[Varbind] = field(default_factory=list)


def _render(value: object) -> tuple[str, str]:
    kind = type(value).__name__
    raw = getattr(value, "asOctets", None)
    if raw is not None and kind == "OctetString":
        data: bytes = raw()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")  # many devices send Latin-1 text
        if all(c.isprintable() or c in "\t\r\n" for c in text):
            return text[:MAX_VALUE], kind
        return "0x" + data.hex()[: MAX_VALUE * 2], kind
    return str(value.prettyPrint())[:MAX_VALUE], kind  # type: ignore[attr-defined]


def decode(data: bytes) -> Decoded:
    """Decode one datagram. Raises TrapError; never anything else."""
    if not data or len(data) > MAX_DATAGRAM:
        raise TrapError("malformed", "tamaño de datagrama inválido")
    try:
        version = int(api.decodeMessageVersion(data))
    except Exception:
        raise TrapError("malformed", "no SNMP version") from None
    if version != api.SNMP_VERSION_2C:
        raise TrapError("unsupported_version", f"SNMP version code {version}")
    try:
        msg, rest = decoder.decode(data, asn1Spec=pmod.Message())
        if rest:
            raise TrapError("malformed", "datos después del mensaje SNMP")
        community = str(pmod.apiMessage.get_community(msg))
        pdu = pmod.apiMessage.get_pdu(msg)
        inform = bool(pdu.isSameTypeWith(pmod.InformRequestPDU()))
        if not inform and not pdu.isSameTypeWith(pmod.TrapPDU()):
            raise TrapError("not_a_trap", "the PDU is not a trap or an inform")
        out = Decoded(version, community, inform, int(pmod.apiPDU.get_request_id(pdu)), None, None)
        for oid, val in list(pmod.apiPDU.get_varbinds(pdu))[:MAX_VARBINDS]:
            name = oid.prettyPrint()
            if name == SNMP_TRAP_COMMUNITY_0:
                continue
            text, kind = _render(val)
            if name == SYS_UPTIME_0:
                out.uptime = int(val) if kind == "TimeTicks" else None
            elif name == SNMP_TRAP_OID_0:
                if kind != "ObjectIdentifier" or out.trap_oid is not None:
                    raise TrapError("malformed", "identificador de trap inválido")
                out.trap_oid = text
            mac_bytes = val.asOctets() if kind == "OctetString" else b""
            out.varbinds.append(
                Varbind(name, text, kind, mac_bytes.hex() if len(mac_bytes) == 6 else None)
            )
        return out
    except TrapError:
        raise
    except (PyAsn1Error, ValueError, TypeError, AttributeError, IndexError, KeyError) as exc:
        raise TrapError("malformed", type(exc).__name__) from None


def inform_response(data: bytes) -> bytes | None:
    """The response a v2c INFORM expects (None if it cannot be built)."""
    try:
        msg, _ = decoder.decode(data, asn1Spec=pmod.Message())
        rsp = pmod.apiMessage.get_response(msg)
        rsp_pdu = pmod.apiMessage.get_pdu(rsp)
        pmod.apiPDU.set_error_status(rsp_pdu, 0)
        return bytes(encoder.encode(rsp))
    except Exception:
        return None


def signature(d: Decoded) -> str:
    """Identity of a trap for de-duplication: its OID and varbinds, without the changing uptime."""
    fields = sorted(
        (v.oid, v.kind, v.octets_hex or v.value) for v in d.varbinds if v.oid != SYS_UPTIME_0
    )
    return hashlib.sha256(json.dumps([d.trap_oid, fields]).encode()).hexdigest()


def interface_index(d: Decoded) -> int | None:
    """The ifIndex a link trap is about (the instance of the ifIndex varbind)."""
    prefix = IF_INDEX + "."
    for v in d.varbinds:
        if v.oid.startswith(prefix):
            tail = v.oid[len(prefix) :]
            if tail.isdigit():
                return int(tail)
    return None


class Limiter:
    """Per-key events per minute, with a global cap: how untrusted datagrams are kept from filling
    the log. ``allow`` is O(1); the suppressed count is reported, never silently lost."""

    def __init__(self, per_key: int, global_cap: int) -> None:
        self.per_key = per_key
        self.global_cap = global_cap
        self.window = 0
        self.counts: dict[str, int] = {}
        self.total = 0
        self.suppressed = 0

    def allow(self, key: str, minute: int) -> bool:
        if minute != self.window:
            self.window, self.counts, self.total = minute, {}, 0
        used = self.counts.get(key, 0)
        if used >= self.per_key or self.total >= self.global_cap:
            self.suppressed += 1
            return False
        self.counts[key] = used + 1
        self.total += 1
        return True

    def take_suppressed(self) -> int:
        n, self.suppressed = self.suppressed, 0
        return n
