#!/usr/bin/env python3
"""Anonymize a .snmprec walk consistently, before it leaves the operator's network.

Python 3 standard library only (runs on a server without internet).

Replaced, always with the SAME substitute for the same original (a mapping file keeps it consistent
across every walk of the network, so LLDP neighbours, BGP/OSPF peers and management addresses still
match between nodes):

- IPv4 addresses: IpAddress values, dotted addresses inside text, IPv4 encoded in OID indexes
  (BGP peers, OSPF neighbours/interfaces, LLDP management addresses) and inside binary values
  (e.g. MPLS LDP identifiers). Kept: 0.0.0.0, broadcast, netmasks, loopback 127/8, multicast.
  Substitutes come from 198.18.0.0/15 (RFC 2544 benchmarking range).
- Names: sysName, LLDP local/remote system names (and those names anywhere else in text).
- sysContact, sysLocation.
- Descriptions that may name customers: ifAlias, LLDP port descriptions, entPhysicalAlias/AssetID,
  VRF descriptions; optionally ifDescr (--ifdescr).
- VRF names (MPLS-L3VPN-STD-MIB index and values).
- Serial numbers (entPhysicalSerialNum) and MAC addresses (vendor OUI kept).
- Secrets given with --secret (communities, passphrases): any value containing them.

Not touched: sysObjectID, sysDescr (model and software version are needed for fingerprinting),
interface names, counters and states.

    python3 tools/anonymize_walk.py node.snmprec --map mapping.json \\
        -o lab/recordings/real/node.snmprec --secret <community> [--secret ...] \\
        [--ifdescr] [--extra-oid 1.3.6.1.4.1.2011.x.y ...]

Writes the anonymized file, updates the mapping file (CONFIDENTIAL: real values, mode 600) and a
report <output>.report.txt (CONFIDENTIAL: lists original -> substitute). Exit code 2 if, after
anonymizing, any known original value is still present (leak check). Keep mapping and report inside
the operator's network; only the anonymized .snmprec may be shared.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

IPV4_TEXT = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
FAKE_NET = ipaddress.ip_network("198.18.0.0/15")

SYS_CONTACT = "1.3.6.1.2.1.1.4.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
NAME_OIDS = (SYS_NAME, "1.0.8802.1.1.2.1.3.3.0")  # sysName, lldpLocSysName
NAME_PREFIXES = ("1.0.8802.1.1.2.1.4.1.1.9.",)  # lldpRemSysName
ALIAS_PREFIXES = (
    "1.3.6.1.2.1.31.1.1.1.18.",  # ifAlias
    "1.0.8802.1.1.2.1.3.7.1.4.",  # lldpLocPortDesc
    "1.0.8802.1.1.2.1.4.1.1.8.",  # lldpRemPortDesc
    "1.3.6.1.2.1.47.1.1.1.1.14.",  # entPhysicalAlias
    "1.3.6.1.2.1.47.1.1.1.1.15.",  # entPhysicalAssetID
    "1.3.6.1.2.1.10.166.11.1.2.2.1.3.",  # mplsL3VpnVrfDescription (L3VPN)
    "1.3.6.1.4.1.2011.5.25.180.1.8.1.3.",  # hwActiveAlarmParameters (free text)
    "1.3.6.1.4.1.2011.5.25.177.1.1.1.1.6.",  # hwBgpPeerVrfName
    "1.3.6.1.4.1.2011.5.25.31.1.1.10.1.8.",  # hwEntityFanDesc
    "1.3.6.1.4.1.2011.5.25.31.1.1.10.1.9.",  # hwEntityFanName
    "1.3.6.1.4.1.2011.5.25.31.1.1.18.1.9.",  # hwEntityPwrDesc
)
# HUAWEI-ALARM-MIB hwAlarmActiveTable: col.<len>.<target name>.alarmIndex
HW_ALARM_PREFIX = "1.3.6.1.4.1.2011.5.25.180.1.8.1."
# HUAWEI-BGP-VPN-MIB hwBgpPeerAddrFamilyTable: col.instance.afi.safi.addrType.<len>.<address>
HW_BGP_PREFIX = "1.3.6.1.4.1.2011.5.25.177.1.1.1.1."
# InetAddressType -> (octets of the address, octets of its zone index)
INET_FORMS = {1: (4, 0), 2: (16, 0), 3: (4, 4), 4: (16, 4)}
IFDESCR_PREFIX = "1.3.6.1.2.1.2.2.1.2."
SERIAL_PREFIXES = ("1.3.6.1.2.1.47.1.1.1.1.11.",)  # entPhysicalSerialNum
MAC_PREFIXES = (
    "1.3.6.1.2.1.2.2.1.6.",  # ifPhysAddress
    "1.0.8802.1.1.2.1.3.2.0",  # lldpLocChassisId
    "1.0.8802.1.1.2.1.4.1.1.5.",  # lldpRemChassisId
    "1.0.8802.1.1.2.1.4.1.1.7.",  # lldpRemPortId (MAC when subtype is macAddress)
    "1.0.8802.1.1.2.1.3.7.1.3.",  # lldpLocPortId
)
VRF_INDEX_PREFIX = "1.3.6.1.2.1.10.166.11."  # MPLS-L3VPN-STD-MIB: index starts with the VRF name
# Subtrees where IPv4 addresses appear inside OID indexes (only these are rewritten).
IP_OID_SCOPES = ("1.3.6.1.2.1.14.", "1.3.6.1.2.1.15.", "1.3.6.1.2.1.10.166.", "1.0.8802.")
# Table column prefixes whose index starts with an IPv4 address (4 arcs right after the column).
IP_INDEX_PREFIXES = (
    "1.3.6.1.2.1.15.3.1.",  # bgpPeerTable: index = bgpPeerRemoteAddr
    "1.3.6.1.2.1.14.10.1.",  # ospfNbrTable: ospfNbrIpAddr.ospfNbrAddressLessIndex
    "1.3.6.1.2.1.14.7.1.",  # ospfIfTable: ospfIfIpAddress.ospfAddressLessIf
)
LLDP_MAN_ADDR_PREFIXES = (
    "1.0.8802.1.1.2.1.4.2.1.",  # lldpRemManAddrTable: col.timeMark.localPort.index.subtype.len.addr
    "1.0.8802.1.1.2.1.3.8.1.",  # lldpLocManAddrTable: col.subtype.len.addr
)


def is_kept_ip(ip: ipaddress.IPv4Address) -> bool:
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast or int(ip) == 0xFFFFFFFF:
        return True
    bits = f"{int(ip):032b}"
    return "01" not in bits and bits.startswith("1")  # contiguous netmask (e.g. 255.255.255.0)


@dataclass
class Mapping:
    ip: dict[str, str] = field(default_factory=dict)
    name: dict[str, str] = field(default_factory=dict)
    location: dict[str, str] = field(default_factory=dict)
    alias: dict[str, str] = field(default_factory=dict)
    serial: dict[str, str] = field(default_factory=dict)
    mac: dict[str, str] = field(default_factory=dict)
    vrf: dict[str, str] = field(default_factory=dict)
    contact: dict[str, str] = field(default_factory=dict)
    ipv6: dict[str, str] = field(default_factory=dict)
    target: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None) -> Mapping:
        if path is None or not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(**{k: dict(v) for k, v in data.items() if k in cls.__dataclass_fields__})

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.__dict__, fh, indent=1, ensure_ascii=False, sort_keys=True)
        tmp.replace(path)

    def ip_for(self, real: str) -> str:
        if real not in self.ip:
            used = set(self.ip.values())
            n = len(self.ip) + 1
            while True:
                fake = str(FAKE_NET.network_address + n)
                if fake not in used:
                    break
                n += 1
            self.ip[real] = fake
        return self.ip[real]

    def label_for(self, table: dict[str, str], real: str, prefix: str) -> str:
        if real not in table:
            table[real] = f"{prefix}-{len(table) + 1:03d}"
        return table[real]

    def mac_for(self, real: bytes) -> bytes:
        key = real.hex()
        if key not in self.mac:
            n = len(self.mac) + 1
            self.mac[key] = (real[:3] + n.to_bytes(3, "big")).hex()  # keep OUI (vendor)
        return bytes.fromhex(self.mac[key])


@dataclass
class Record:
    oid: str
    tag: str
    raw: str

    def as_bytes(self) -> bytes | None:
        base = self.tag.split(":", 1)[0]
        if base == "4x":
            return bytes.fromhex(self.raw)
        if base == "4":
            return self.raw.encode("utf-8")
        return None

    def as_text(self) -> str | None:
        data = self.as_bytes()
        if data is None:
            return None
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        # Binary values (MACs, LDP ids...) may decode as UTF-8 control characters: not text.
        return text if all(ch.isprintable() or ch in "\r\n\t" for ch in text) else None


def parse(path: Path) -> list[Record]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            out.append(Record(parts[0].lstrip("."), parts[1], parts[2]))
    return out


def _starts(oid: str, prefixes: tuple[str, ...]) -> bool:
    return any(oid.startswith(p) or oid == p.rstrip(".") for p in prefixes)


class Anonymizer:
    def __init__(
        self, mapping: Mapping, secrets: list[str], *, ifdescr: bool, extra: list[str]
    ) -> None:
        self.m = mapping
        self.secrets = [s for s in secrets if s]
        self.ifdescr = ifdescr
        self.extra = tuple(p.rstrip(".") + "." for p in extra)
        self.stats: Counter[str] = Counter()
        self.sensitive: set[str] = set()  # originals that must not survive (leak check)

    # --- pass 1: learn originals --------------------------------------------------------------

    def learn(self, records: list[Record]) -> None:
        for r in records:
            if r.tag == "64" and self._real_ip(r.raw):
                self.m.ip_for(r.raw)
            text = r.as_text()
            if text:
                for ip in IPV4_TEXT.findall(text):
                    if self._real_ip(ip):
                        self.m.ip_for(ip)
            for ip in self._ips_in_index(r.oid):
                self.m.ip_for(ip)
            if text and (r.oid in NAME_OIDS or _starts(r.oid, NAME_PREFIXES)):
                self.m.label_for(self.m.name, text, "node")
        self.sensitive.update(self.m.ip)
        self.sensitive.update(self.m.name)

    @staticmethod
    def _real_ip(value: str) -> bool:
        try:
            return not is_kept_ip(ipaddress.IPv4Address(value))
        except ValueError:
            return False

    def _ips_in_index(self, oid: str) -> list[str]:
        arcs = oid.split(".")
        found = []
        for prefix in IP_INDEX_PREFIXES:
            if oid.startswith(prefix):
                start = prefix.count(".") + 1  # skip the column arc
                ip = ".".join(arcs[start : start + 4])
                if self._real_ip(ip):
                    found.append(ip)
        if oid.startswith(HW_BGP_PREFIX):
            peer = self._hw_bgp_peer(arcs)
            if peer and len(peer[1]) == 4:
                ip = ".".join(str(b) for b in peer[1])
                if self._real_ip(ip):
                    found.append(ip)
        for prefix in LLDP_MAN_ADDR_PREFIXES:
            if oid.startswith(prefix):
                tail = arcs[prefix.count(".") + 1 :]  # after the column
                skip = 3 if prefix.endswith("4.2.1.") else 0  # timeMark.localPort.index
                addr = tail[skip:]
                if len(addr) >= 6 and addr[0] == "1" and addr[1] == "4":
                    ip = ".".join(addr[2:6])
                    if self._real_ip(ip):
                        found.append(ip)
        return found

    # --- pass 2: rewrite ----------------------------------------------------------------------

    def rewrite(self, records: list[Record]) -> list[Record]:
        out: dict[str, Record] = {}
        for r in records:
            if self._unreadable(r.oid):
                self.stats["row dropped (unknown index form)"] += 1
                continue
            new = self._rewrite_one(r)
            out[new.oid] = new
        return [out[k] for k in sorted(out, key=lambda o: tuple(int(x) for x in o.split(".")))]

    def _unreadable(self, oid: str) -> bool:
        """An index that may carry operator data and that we cannot parse: fail closed."""
        if oid.startswith(HW_BGP_PREFIX):
            return self._hw_bgp_peer(oid.split(".")) is None
        if oid.startswith(HW_ALARM_PREFIX):
            start = HW_ALARM_PREFIX.count(".") + 1
            return not self._octets(oid.split(".")[start:-1])
        return False

    def _rewrite_oid(self, oid: str) -> str:
        arcs = oid.split(".")
        # IPv4 inside indexes (routing/LLDP/MPLS tables only): replace 4-arc windows equal to a
        # known address, after the MIB part of the OID.
        if oid.startswith(IP_OID_SCOPES):
            i = 8
            while i <= len(arcs) - 4:
                window = ".".join(arcs[i : i + 4])
                if window in self.m.ip:
                    arcs[i : i + 4] = self.m.ip[window].split(".")
                    self.stats["ip (OID index)"] += 1
                    i += 4
                else:
                    i += 1
        oid = ".".join(arcs)
        if oid.startswith(HW_BGP_PREFIX):
            oid = self._rewrite_hw_bgp_index(oid) or oid  # unreadable rows never get here
        if oid.startswith(HW_ALARM_PREFIX):
            oid = self._rewrite_hw_alarm_index(oid) or oid
        if oid.startswith(VRF_INDEX_PREFIX):
            oid = self._rewrite_vrf_index(oid)
        return oid

    @staticmethod
    def _octets(arcs: list[str]) -> bytes | None:
        """``<len>.<octets>`` as bytes, or None when the arcs are not exactly that."""
        try:
            values = [int(a) for a in arcs]
            if not values or values[0] != len(values) - 1:
                return None
            return bytes(values[1:])
        except ValueError:
            return None

    def _hw_bgp_peer(self, arcs: list[str]) -> tuple[int, bytes, bytes] | None:
        """(where the address starts, address, zone) of a peer index of a form we understand."""
        start = HW_BGP_PREFIX.count(".") + 5  # column, instance, afi, safi, type
        if len(arcs) <= start:
            return None
        form = INET_FORMS.get(int(arcs[start - 1]))
        data = self._octets(arcs[start:])
        if form is None or data is None or len(data) != sum(form):
            return None
        return start, data[: form[0]], data[form[0] :]

    def _rewrite_hw_bgp_index(self, oid: str) -> str | None:
        """The peer address is in the index. None = unknown form: the row must not leave."""
        arcs = oid.split(".")
        peer = self._hw_bgp_peer(arcs)
        if peer is None:
            return None
        start, address, zone = peer
        if len(address) == 16:
            real = address.hex()
            if real not in self.m.ipv6:  # documentation range 2001:db8::/32
                self.m.ipv6[real] = "20010db8" + f"{len(self.m.ipv6) + 1:024x}"
            address = bytes.fromhex(self.m.ipv6[real])
            self.stats["ipv6 (OID index)"] += 1
        else:
            ip = ".".join(str(b) for b in address)
            if ip in self.m.ip:
                address = bytes(int(x) for x in self.m.ip[ip].split("."))
                self.stats["ip (OID index)"] += 1
        data = address + zone
        return ".".join([*arcs[:start], str(len(data)), *(str(b) for b in data)])

    def _rewrite_hw_alarm_index(self, oid: str) -> str | None:
        """The first index is the name of the SNMP target the operator configured, whatever its
        bytes. None = unknown form: the row must not leave."""
        arcs = oid.split(".")
        start = HW_ALARM_PREFIX.count(".") + 1
        raw = self._octets(arcs[start:-1])
        if not raw:
            return None
        try:
            name = raw.decode("utf-8")
        except UnicodeDecodeError:
            name = raw.hex()
        # every name is replaced, also one that looks like a substitute: no two end up equal
        fake = self.m.label_for(self.m.target, name, "target")
        if not re.fullmatch(r"target-\d+", name):
            self.sensitive.add(name)
        self.stats["alarm target (OID index)"] += 1
        new = [str(len(fake)), *(str(b) for b in fake.encode("ascii"))]
        return ".".join([*arcs[:start], *new, arcs[-1]])

    def _rewrite_vrf_index(self, oid: str) -> str:
        # MPLS-L3VPN-STD-MIB: <prefix>.1.2.<table>.1.<col>.<len>.<chars...>[.rest of index]
        prefix_len = len(VRF_INDEX_PREFIX.split(".")) - 1 + 5
        arcs = oid.split(".")
        if len(arcs) <= prefix_len:
            return oid
        try:
            n = int(arcs[prefix_len])
            name = bytes(int(a) for a in arcs[prefix_len + 1 : prefix_len + 1 + n]).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return oid
        if len(name) != n or not name:
            return oid
        fake = self.m.label_for(self.m.vrf, name, "vrf")
        self.sensitive.add(name)
        self.stats["vrf (OID index)"] += 1
        new = [str(len(fake)), *(str(b) for b in fake.encode("ascii"))]
        return ".".join(arcs[:prefix_len] + new + arcs[prefix_len + 1 + n :])

    def _rewrite_one(self, r: Record) -> Record:
        oid = self._rewrite_oid(r.oid)
        tag, raw = r.tag, r.raw
        data = r.as_bytes()
        text = r.as_text()

        if tag == "64" and raw in self.m.ip:
            self.stats["ip"] += 1
            return Record(oid, tag, self.m.ip[raw])
        if data is None:
            return Record(oid, tag, raw)

        def emit(value: bytes) -> Record:
            return Record(oid, "4x", value.hex())

        if self.secrets and any(s.encode() in data for s in self.secrets):
            self.stats["secret"] += 1
            return emit(b"REDACTED")
        if r.oid == SYS_CONTACT and data:
            self.sensitive.add(text or data.hex())
            self.stats["contact"] += 1
            return emit(b"noc@example.invalid")
        if r.oid == SYS_LOCATION and data:
            self.sensitive.add(text or data.hex())
            self.stats["location"] += 1
            return emit(self.m.label_for(self.m.location, text or data.hex(), "location").encode())
        if (r.oid in NAME_OIDS or _starts(r.oid, NAME_PREFIXES)) and text:
            self.stats["name"] += 1
            return emit(self.m.label_for(self.m.name, text, "node").encode())
        is_description = _starts(r.oid, ALIAS_PREFIXES + self.extra) or (
            self.ifdescr and r.oid.startswith(IFDESCR_PREFIX)
        )
        if is_description and data:
            key = text if text is not None else data.hex()
            self.sensitive.add(key)
            self.stats["description"] += 1
            return emit(self.m.label_for(self.m.alias, key, "desc").encode())
        if _starts(r.oid, SERIAL_PREFIXES) and data:
            key = text if text is not None else data.hex()
            self.sensitive.add(key)
            self.stats["serial"] += 1
            return emit(self.m.label_for(self.m.serial, key, "SN").encode())
        if _starts(r.oid, MAC_PREFIXES) and len(data) == 6 and any(data):
            self.sensitive.add(data.hex())
            self.stats["mac"] += 1
            return emit(self.m.mac_for(data))
        if len(data) == 6 and data.hex() in self.m.mac:  # same MAC elsewhere
            self.stats["mac"] += 1
            return emit(bytes.fromhex(self.m.mac[data.hex()]))

        # Binary values holding a known IPv4 (4 bytes, or LDP identifiers: 4 bytes + label space).
        if text is None and len(data) in (4, 6):
            ip = ".".join(str(b) for b in data[:4])
            if ip in self.m.ip:
                self.stats["ip (binary)"] += 1
                return emit(bytes(int(x) for x in self.m.ip[ip].split(".")) + data[4:])
        if text is not None:
            new = text
            for ip in sorted(set(IPV4_TEXT.findall(new)), key=len, reverse=True):
                if ip in self.m.ip:
                    new = re.sub(rf"(?<![\d.]){re.escape(ip)}(?![\d.])", self.m.ip[ip], new)
            for real, fake in sorted(self.m.name.items(), key=lambda kv: -len(kv[0])):
                if len(real) >= 3 and real in new:
                    new = new.replace(real, fake)
            if new != text:
                self.stats["text"] += 1
                return emit(new.encode("utf-8"))
        return Record(oid, tag, raw)

    # --- leak check ---------------------------------------------------------------------------

    def leaks(self, records: list[Record]) -> list[str]:
        haystack_text = []
        haystack_hex = []
        for r in records:
            haystack_text.append(r.oid)
            if r.tag == "64":
                haystack_text.append(r.raw)
            data = r.as_bytes()
            if data is not None:
                haystack_hex.append(data.hex())
                t = r.as_text()
                if t:
                    haystack_text.append(t)
        blob_text = "\n".join(haystack_text)
        blob_hex = "\n".join(haystack_hex)
        found = []
        for original in sorted(self.sensitive | set(self.secrets)):
            if not original or len(original) < 3:
                continue
            if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", original):
                pattern = rf"(?<![\d.]){re.escape(original)}(?![\d.])"
                if re.search(pattern, blob_text):
                    found.append(original)
                continue
            if re.fullmatch(r"[0-9a-f]{12}", original):  # MAC hex
                if original in blob_hex:
                    found.append(original)
                continue
            if original in blob_text or original.encode("utf-8", "ignore").hex() in blob_hex:
                found.append(original)
        return found


def write_report(path: Path, anon: Anonymizer, source: Path, leaks: list[str]) -> None:
    lines = [
        "CONFIDENCIAL - contiene valores reales. No sale de la red del operador.",
        f"Fuente: {source.name}",
        "",
        "Reemplazos en este archivo:",
        *(f"  {k}: {v}" for k, v in sorted(anon.stats.items())),
        "",
        "Fuga detectada (valores originales aún presentes): "
        + (", ".join(leaks) if leaks else "ninguna"),
        "",
        "Tabla de correspondencias acumulada (mapping):",
    ]
    for category, table in anon.m.__dict__.items():
        if table:
            lines.append(f"[{category}]")
            lines += [f"  {real} -> {fake}" for real, fake in sorted(table.items())]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("input", type=Path, help=".snmprec produced by walk2snmprec.py")
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument(
        "--map",
        type=Path,
        required=True,
        help="mapping JSON shared by all walks (created if missing)",
    )
    ap.add_argument(
        "--secret", action="append", default=[], help="community/passphrase to redact (repeatable)"
    )
    ap.add_argument(
        "--ifdescr", action="store_true", help="also anonymize ifDescr (free-text on some devices)"
    )
    ap.add_argument(
        "--extra-oid", action="append", default=[], help="extra column OID to anonymize as text"
    )
    ap.add_argument("--report", type=Path, help="default: <output>.report.txt")
    args = ap.parse_args(argv)

    secrets = list(args.secret)
    for env in ("ZTW_COMMUNITY", "ZTW_AUTH_PASS", "ZTW_PRIV_PASS"):
        if os.environ.get(env):
            secrets.append(os.environ[env])

    records = parse(args.input)
    if not records:
        print(f"no records in {args.input}", file=sys.stderr)
        return 1
    mapping = Mapping.load(args.map)
    anon = Anonymizer(mapping, secrets, ifdescr=args.ifdescr, extra=args.extra_oid)
    anon.learn(records)
    result = anon.rewrite(records)
    leaks = anon.leaks(result)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "\n".join(f"{r.oid}|{r.tag}|{r.raw}" for r in result) + "\n", encoding="utf-8"
    )
    mapping.save(args.map)
    report = args.report or args.output.with_name(args.output.name + ".report.txt")
    write_report(report, anon, args.input, leaks)

    print(f"{len(result)} records -> {args.output}", file=sys.stderr)
    print(
        "replaced: " + ", ".join(f"{k}={v}" for k, v in sorted(anon.stats.items())), file=sys.stderr
    )
    print(f"report (CONFIDENTIAL): {report}; mapping (CONFIDENTIAL): {args.map}", file=sys.stderr)
    if leaks:
        print(
            f"LEAK CHECK FAILED: {len(leaks)} original value(s) still present, see report",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
