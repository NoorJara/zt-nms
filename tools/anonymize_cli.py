#!/usr/bin/env python3
"""Anonymize the output directory of tools/collect_cli.py before it leaves the operator's network.

Python 3 standard library only. It shares the ``mapping.json`` of tools/anonymize_walk.py, so the
same IP or device name gets the SAME substitute in a walk and in a CLI capture (LLDP neighbours
still match).

Replaced (consistently, through the mapping file):

- IPv4 addresses (kept: 0.0.0.0, netmasks, loopback, multicast, broadcast; substitutes come from
  198.18.0.0/15).
- Device names: the host in the prompt (``<host>``, ``[host]``, ``RP/0/RP0/CPU0:host#``,
  ``host#``), ``sysname``/``hostname`` lines, ``System name``/``Device ID`` fields and every
  ``--name`` given.
- Descriptions that may name customers (``description ...`` lines, ``Port Description`` fields).
- Serial numbers (``ESN``, ``BarCode``, ``Serial Number`` fields) and MAC addresses (OUI kept), in
  the ``aaaa-bbbb-cccc``, ``aa:bb:cc:dd:ee:ff`` and ``aabb.ccdd.eeff`` notations.
- Secrets given with ``--secret`` (or ``ZTW_SECRET``): a line containing one becomes ``REDACTED``.

Not touched: model and software version, interface names, counters and states.

    python3 tools/anonymize_cli.py pe1-cli --map mapping.json -o lab/cli-samples/real/pe1 \\
        [--name <neighbour-name> ...] [--secret <password> ...]

Writes the anonymized directory and updates the mapping file (CONFIDENTIAL: real values, mode 600).
Exit code 2 if, after anonymizing, any original value is still present (leak check).
"""

from __future__ import annotations

import argparse
import importlib.util
import ipaddress
import os
import re
import sys
from collections import Counter
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "anonymize_walk", Path(__file__).with_name("anonymize_walk.py")
)
if _spec is None or _spec.loader is None:
    raise ImportError("anonymize_walk.py not found next to anonymize_cli.py")
_walk = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("anonymize_walk", _walk)
_spec.loader.exec_module(_walk)
Mapping = _walk.Mapping
IPV4_TEXT = _walk.IPV4_TEXT
is_kept_ip = _walk.is_kept_ip

PROMPTS = (
    re.compile(r"^<([\w.\-/:]+)>", re.M),
    re.compile(r"^\[[~*]?([\w.\-/:]+)\]", re.M),
    re.compile(r"^RP/\S+:([\w.\-]+)#", re.M),
    re.compile(r"^([\w.\-]+)#\s*$", re.M),
)
NAME_FIELDS = re.compile(
    r"(?im)^\s*(?:sysname|hostname|system name|device id|neighbor dev|chassis name)\b"
    r"[\s:]+([\w.\-]{3,})"
)
DESC_FIELDS = re.compile(
    r"(?im)^(\s*(?:description|port description|interface description)\b[\s:]+)(\S.*)$"
)
SERIAL_FIELDS = re.compile(
    r"(?im)\b(?:esn|barcode|serial number|serial no\.?)\b[\s:=]+([A-Za-z0-9]{6,})"
)
MAC_RE = re.compile(
    r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
    r"|(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4})(?![0-9a-fA-F])"
)


class CliAnonymizer:
    def __init__(self, mapping: Mapping, names: list[str], secrets: list[str]) -> None:
        self.m = mapping
        self.secrets = [s for s in secrets if s]
        self.sensitive: set[str] = set()
        self.stats: Counter[str] = Counter()
        for n in names:
            self._name(n)

    def _name(self, real: str) -> None:
        if len(real) >= 3:
            self.m.label_for(self.m.name, real, "node")
            self.sensitive.add(real)

    def learn(self, text: str) -> None:
        for pat in PROMPTS:
            for host in pat.findall(text):
                self._name(host)
        for host in NAME_FIELDS.findall(text):
            self._name(host)
        for ip in IPV4_TEXT.findall(text):
            if self._real_ip(ip):
                self.m.ip_for(ip)
                self.sensitive.add(ip)
        for sn in SERIAL_FIELDS.findall(text):
            self.m.label_for(self.m.serial, sn, "SN")
            self.sensitive.add(sn)
        for _, desc in DESC_FIELDS.findall(text):
            desc = desc.strip()
            self.m.label_for(self.m.alias, desc, "desc")
            self.sensitive.add(desc)

    @staticmethod
    def _real_ip(value: str) -> bool:
        try:
            return not is_kept_ip(ipaddress.IPv4Address(value))
        except ValueError:
            return False

    def _mac(self, match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"[^0-9a-fA-F]", "", raw).lower()
        if not any(digits.strip("0")) or digits == "f" * 12:
            return raw
        self.sensitive.add(digits)
        fake = self.m.mac_for(bytes.fromhex(digits)).hex()
        self.stats["mac"] += 1
        if "-" in raw:
            return "-".join(fake[i : i + 4] for i in (0, 4, 8))
        if ":" in raw:
            return ":".join(fake[i : i + 2] for i in range(0, 12, 2))
        return ".".join(fake[i : i + 4] for i in (0, 4, 8))

    def rewrite(self, text: str) -> str:
        out_lines = []
        for line in text.split("\n"):
            if self.secrets and any(s in line for s in self.secrets):
                self.stats["secret"] += 1
                out_lines.append("REDACTED")
                continue
            out_lines.append(line)
        text = "\n".join(out_lines)
        text = DESC_FIELDS.sub(
            lambda m: m.group(1) + self.m.label_for(self.m.alias, m.group(2).strip(), "desc"), text
        )
        text = MAC_RE.sub(self._mac, text)
        for sn, fake in self.m.serial.items():
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(sn)}(?![A-Za-z0-9])", fake, text)
        for ip in sorted(set(IPV4_TEXT.findall(text)), key=len, reverse=True):
            if self._real_ip(ip):
                text = re.sub(rf"(?<![\d.]){re.escape(ip)}(?![\d.])", self.m.ip_for(ip), text)
                self.stats["ip"] += 1
        for real, fake in sorted(self.m.name.items(), key=lambda kv: -len(kv[0])):
            if len(real) >= 3 and real in text:
                text = text.replace(real, fake)
                self.stats["name"] += 1
        return text

    def leaks(self, text: str) -> list[str]:
        found = []
        for original in sorted(self.sensitive | set(self.secrets)):
            if len(original) < 3:
                continue
            if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", original):
                if re.search(rf"(?<![\d.]){re.escape(original)}(?![\d.])", text):
                    found.append(original)
            elif re.fullmatch(r"[0-9a-f]{12}", original):
                squeezed = re.sub(r"[^0-9a-fA-F]", "", text).lower()
                if (
                    any(
                        re.sub(r"[^0-9a-f]", "", m.group(0).lower()) == original
                        for m in MAC_RE.finditer(text)
                    )
                    and original in squeezed
                ):
                    found.append(original)
            elif original in text:
                found.append(original)
        return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("input", type=Path, help="directory written by collect_cli.py")
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--map", type=Path, required=True, help="mapping JSON shared with the walks")
    ap.add_argument("--name", action="append", default=[], help="extra device name to replace")
    ap.add_argument("--secret", action="append", default=[], help="password/community to redact")
    args = ap.parse_args(argv)

    secrets = list(args.secret)
    if os.environ.get("ZTW_SECRET"):
        secrets.append(os.environ["ZTW_SECRET"])
    files = sorted(p for p in args.input.iterdir() if p.is_file() and p.suffix in (".txt", ".meta"))
    if not files:
        print(f"no .txt/.meta files in {args.input}", file=sys.stderr)
        return 1
    anon = CliAnonymizer(Mapping.load(args.map), args.name, secrets)
    texts = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in files}
    for text in texts.values():
        anon.learn(text)
    args.output.mkdir(parents=True, exist_ok=True)
    leaks: list[str] = []
    for name, text in texts.items():
        new = anon.rewrite(text)
        (args.output / name).write_text(new, encoding="utf-8")
        leaks += anon.leaks(new)
    anon.m.save(args.map)
    print(
        f"{len(files)} files -> {args.output}; replaced: "
        + ", ".join(f"{k}={v}" for k, v in sorted(anon.stats.items())),
        file=sys.stderr,
    )
    if leaks:
        print(
            f"LEAK CHECK FAILED: {len(set(leaks))} original value(s) still present", file=sys.stderr
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
