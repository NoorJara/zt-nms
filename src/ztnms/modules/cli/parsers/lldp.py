"""LLDP neighbour parsers (ADR-033: LLDP is learned ONLY from the CLI).

Families: Huawei VRP (``display lldp neighbor``), Cisco IOS XE and IOS XR
(``show lldp neighbors detail``) and Raisecom ROS (``show lldp remote detail``; written from the
documented format only, no real output yet: ``validated: false``). Ericsson has no parser until a
real sample exists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ztnms.modules.cli.parsers import ParseError, register

_MAC = re.compile(
    r"^(?:[0-9a-f]{2}[:.-]?){5}[0-9a-f]{2}$|^(?:[0-9a-f]{4}[.-]){2}[0-9a-f]{4}$", re.I
)
_IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


@dataclass(frozen=True, slots=True)
class LldpRecord:
    local_if: str
    chassis_id: str  # normalized: MAC as aa:bb:cc:dd:ee:ff, anything else lowercased
    port_id: str
    port_desc: str | None
    sys_name: str | None
    mgmt_ip: str | None
    ttl: int | None

    @property
    def remote_if(self) -> str:
        """Best interface name of the far end: the port id, unless that is a MAC address."""
        if _MAC.match(self.port_id) and self.port_desc:
            return self.port_desc
        return self.port_id


def normalize_chassis(value: str) -> str:
    value = value.strip()
    if _MAC.match(value):
        digits = re.sub(r"[^0-9a-fA-F]", "", value).lower()
        return ":".join(digits[i : i + 2] for i in range(0, 12, 2))
    return value.lower()


_PREFIXES = (
    ("gigabitethernet", "gigabitethernet"),
    ("gige", "gigabitethernet"),
    ("gi", "gigabitethernet"),
    ("ge", "gigabitethernet"),
    ("tengigabitethernet", "tengigabitethernet"),
    ("tengige", "tengigabitethernet"),
    ("te", "tengigabitethernet"),
    ("xgigabitethernet", "xgigabitethernet"),
    ("xge", "xgigabitethernet"),
    ("fastethernet", "fastethernet"),
    ("fa", "fastethernet"),
    ("ethernet", "ethernet"),
    ("eth", "ethernet"),
    ("hundredgige", "hundredgige"),
    ("hu", "hundredgige"),
)


def canon_if(name: str) -> str:
    """Comparable form of an interface name across vendors' abbreviations (Gi0/0/1 == GE0/0/1 ==
    GigabitEthernet0/0/1). Unknown names are only lowercased and stripped of blanks."""
    low = re.sub(r"\s+", "", name).lower()
    match = re.match(r"^([a-z]+)(.*)$", low)
    if not match:
        return low
    prefix, rest = match.groups()
    for short, full in _PREFIXES:
        if prefix == short:
            return full + rest
    return low


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if value and value.lower() not in {"-", "n/a", "not advertised"} else None


def _first_ip(text: str) -> str | None:
    for m in _IPV4.finditer(text):
        if all(int(p) <= 255 for p in m.group(1).split(".")):
            return m.group(1)
    return None


def _int(value: str | None) -> int | None:
    m = re.search(r"\d+", value or "")
    return int(m.group()) if m else None


def _fields(block: str, sep: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in block.split("\n"):
        key, found, value = line.partition(sep)
        if found and key.strip():
            out.setdefault(key.strip().lower(), []).append(value.strip())
    return out


def _first(fields: dict[str, list[str]], *names: str) -> str | None:
    for n in names:
        if n in fields:
            return fields[n][0]
    return None


def _unknown(text: str) -> ParseError:
    first = next((ln.strip() for ln in text.split("\n") if ln.strip()), "")
    return ParseError("output not recognised as LLDP neighbours", first)


def _is_empty_output(text: str) -> bool:
    return not text.strip() or bool(
        re.search(r"(?i)no (lldp )?neighbo(u)?rs?|total entries displayed:\s*0\b", text)
    )


# --- Huawei VRP: display lldp neighbor -------------------------------------------------------


@register("huawei_vrp.lldp_neighbor")
def huawei_vrp(text: str) -> list[LldpRecord]:
    ports = re.split(r"(?m)^(?=\S+ has \d+ neighbor\(s\):\s*$)", text)
    records: list[LldpRecord] = []
    seen_header = False
    for chunk in ports:
        head = re.match(r"(\S+) has \d+ neighbor\(s\):\s*\n", chunk)
        if not head:
            continue
        seen_header = True
        local_if = head.group(1)
        for neighbor in re.split(r"(?m)^(?=Neighbor index\s*:)", chunk[head.end() :]):
            if not neighbor.strip():
                continue
            f = _fields(neighbor, ":")
            chassis = _first(f, "chassis id")
            port_id = _first(f, "port id")
            if not chassis or not port_id:
                raise ParseError("LLDP neighbour without chassis or port id", neighbor.strip()[:80])
            records.append(
                LldpRecord(
                    local_if=local_if,
                    chassis_id=normalize_chassis(chassis),
                    port_id=port_id,
                    port_desc=_clean(_first(f, "port description")),
                    sys_name=_clean(_first(f, "system name")),
                    mgmt_ip=_first_ip(" ".join(f.get("management address", []))),
                    ttl=_int(_first(f, "expired time")),
                )
            )
    if not seen_header:
        if _is_empty_output(text):
            return []
        raise _unknown(text)
    return records


# --- Cisco IOS XE / IOS XR: show lldp neighbors detail ---------------------------------------


def _cisco(text: str, local_labels: tuple[str, ...]) -> list[LldpRecord]:
    blocks = re.split(r"(?m)^-{10,}\s*$", text)
    records: list[LldpRecord] = []
    for block in blocks:
        f = _fields(block, ":")
        local = _first(f, *local_labels)
        if local is None:
            continue
        chassis = _first(f, "chassis id")
        port_id = _first(f, "port id")
        if not chassis or not port_id:
            raise ParseError("LLDP neighbour without chassis or port id", block.strip()[:80])
        mgmt = re.search(r"(?is)management addresses?:(.*?)(?:\n\s*\n|\Z)", block)
        records.append(
            LldpRecord(
                local_if=local,
                chassis_id=normalize_chassis(chassis),
                port_id=port_id,
                port_desc=_clean(_first(f, "port description")),
                sys_name=_clean(_first(f, "system name")),
                mgmt_ip=_first_ip(mgmt.group(1)) if mgmt else None,
                ttl=_int(_first(f, "time remaining")),
            )
        )
    if not records and not _is_empty_output(text):
        raise _unknown(text)
    return records


@register("cisco_iosxe.lldp_neighbor")
def cisco_iosxe(text: str) -> list[LldpRecord]:
    return _cisco(text, ("local intf",))


@register("cisco_iosxr.lldp_neighbor")
def cisco_iosxr(text: str) -> list[LldpRecord]:
    return _cisco(text, ("local interface",))


# --- Raisecom ROS: show lldp remote detail (synthetic format, validated: false) -------------


@register("raisecom_ros.lldp_neighbor")
def raisecom_ros(text: str) -> list[LldpRecord]:
    records: list[LldpRecord] = []
    for block in re.split(r"(?m)^(?=Port\s*:)", text):
        f = _fields(block, ":")
        local = _first(f, "port")
        if local is None:
            continue
        chassis = _first(f, "chassis id")
        port_id = _first(f, "port id")
        if not chassis or not port_id:
            raise ParseError("LLDP neighbour without chassis or port id", block.strip()[:80])
        records.append(
            LldpRecord(
                local_if=local,
                chassis_id=normalize_chassis(chassis),
                port_id=port_id,
                port_desc=_clean(_first(f, "port description")),
                sys_name=_clean(_first(f, "system name")),
                mgmt_ip=_first_ip(_first(f, "management address") or ""),
                ttl=_int(_first(f, "ttl")),
            )
        )
    if not records and not _is_empty_output(text):
        raise _unknown(text)
    return records
