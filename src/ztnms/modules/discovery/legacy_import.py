"""Convert offline inventory exports into an explicit, safe import plan."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Any

MAX_ROWS = 500
MAX_ITEMS = 5000
OID = re.compile(r"[0-2](?:\.[0-9]{1,10}){1,63}\Z")
INTERVAL = re.compile(r"([0-9]{1,6})([smh]?)\Z")
THRESHOLD = re.compile(r"last\(/[^\r\n()]{1,240}\)\s*([<>])\s*(-?[0-9]{1,12}(?:\.[0-9]{1,8})?)\Z")


@dataclass(slots=True)
class Item:
    name: str
    kind: str
    oid: str | None
    interval_s: int | None
    thresholds: list[str] = field(default_factory=list)
    unsupported_thresholds: int = 0


@dataclass(slots=True)
class Row:
    line: int
    reference: str
    name: str
    ip: str | None
    items: list[Item]
    status: str = "ready"
    reason: str = ""


def _text(value: Any, limit: int = 160) -> str:
    if isinstance(value, str):
        return "".join(c for c in value.strip() if c.isprintable())[:limit]
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)[:limit]
    return ""


def _objects(value: Any, max_rows: int, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > max_rows:
        raise ValueError(f"{label}: se esperaba una lista de hasta {max_rows} registros.")
    if not all(isinstance(row, dict) for row in value):
        raise ValueError(f"{label}: cada registro debe ser un objeto JSON.")
    return value


def _ip(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    try:
        parsed = ip_address(raw.strip())
    except ValueError:
        return None
    return (
        str(parsed)
        if not parsed.is_unspecified and not parsed.is_multicast and "%" not in raw
        else None
    )


def _interval(raw: Any) -> int | None:
    match = INTERVAL.fullmatch(_text(raw, 15))
    if not match:
        return None
    seconds = int(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2]]
    return seconds if 0 < seconds <= 86400 else None


def _row(i: int, reference: str, name: str, address: str | None, items: list[Item]) -> Row:
    if not reference or not name or not address:
        return Row(
            i,
            reference,
            name,
            address,
            items,
            "rejected",
            "Identidad o IP literal única ausente. No se resuelven nombres DNS.",
        )
    return Row(i, reference, name, address, items)


def _zabbix(root: dict[str, Any]) -> tuple[list[Row], list[str]]:
    export = root.get("zabbix_export")
    if not isinstance(export, dict):
        raise ValueError("El JSON debe contener zabbix_export.hosts.")
    devices = _objects(export.get("hosts"), MAX_ROWS, "hosts")
    rows = []
    instructions = []
    item_total = 0
    for i, host in enumerate(devices, 1):
        reference = _text(host.get("host"))
        interfaces = _objects(host.get("interfaces", []), 100, "interfaces")
        snmp = [r for r in interfaces if _text(r.get("type")) in {"SNMP", "2"}]
        selected = snmp or interfaces
        primary = [s for s in selected if _text(s.get("default")) in {"1", "YES"}]
        addresses = {
            address for s in primary or selected
            if (address := _ip(s.get("ip"))) and _text(s.get("useip", "YES")) in {"1", "YES"}
        }  # fmt: skip
        items = []
        raw_items = _objects(host.get("items", []), MAX_ITEMS, "items")
        item_total += len(raw_items)
        if item_total > MAX_ITEMS:
            raise ValueError(f"El archivo contiene más de {MAX_ITEMS} ítems.")
        for row in raw_items:
            kind = _text(row.get("type", "ZABBIX_PASSIVE"), 40)
            oid = _text(row.get("snmp_oid"), 256).lstrip(".")
            numeric_oid = oid if kind in {"SNMP_AGENT", "20"} and OID.fullmatch(oid) else None
            thresholds = []
            invalid = 0
            for trigger in _objects(row.get("triggers", []), 100, "triggers"):
                expression = _text(trigger.get("expression"), 300)
                match = THRESHOLD.fullmatch(expression)
                key = row.get("key")
                if (
                    match
                    and isinstance(key, str)
                    and expression.startswith(f"last(/{reference}/{key})")
                ):
                    thresholds.append(f"{match[1]} {match[2]}")
                else:
                    invalid += 1
            items.append(
                Item(
                    _text(row.get("name")) or "Ítem sin nombre",
                    kind,
                    numeric_oid,
                    _interval(row.get("delay")),
                    thresholds,
                    invalid,
                )
            )
        if host.get("templates"):
            instructions.append(
                f"Fila {i}: los ítems heredados solo aparecen si constan en la exportación."
            )
        rows.append(
            _row(
                i,
                reference,
                _text(host.get("name")) or reference,
                next(iter(addresses)) if len(addresses) == 1 else None,
                items,
            )
        )
    return rows, instructions


def _prtg(root: dict[str, Any]) -> tuple[list[Row], list[str]]:
    devices = _objects(root.get("devices"), MAX_ROWS, "devices")
    sensors = _objects(root.get("sensors", []), MAX_ITEMS, "sensors")
    device_ids = {_text(row.get("objid")) for row in devices}
    by_parent: dict[str, list[Item]] = defaultdict(list)
    orphans = 0
    for sensor in sensors:
        parent = _text(sensor.get("parentid"))
        if not parent or parent not in device_ids:
            orphans += 1
            continue
        by_parent[parent].append(
            Item(
                _text(sensor.get("sensor") or sensor.get("name")) or "Sensor sin nombre",
                _text(sensor.get("type"), 40),
                None,
                _interval(sensor.get("intervalx_raw", sensor.get("intervalx"))),
            )
        )
    rows = [
        _row(
            i,
            reference,
            _text(data.get("device") or data.get("name")),
            _ip(data.get("host")),
            by_parent[reference],
        )
        for i, data in enumerate(devices, 1)
        for reference in [_text(data.get("objid"))]
    ]
    messages = [f"{orphans} sensores sin parentid de un dispositivo cargado."] if orphans else []
    return rows, messages


def parse(source: str, payload: Any) -> tuple[list[Row], list[str]]:
    if not isinstance(payload, dict):
        raise ValueError("El archivo debe contener un objeto JSON.")
    if source == "zabbix":
        rows, messages = _zabbix(payload)
    elif source == "prtg":
        rows, messages = _prtg(payload)
    else:
        raise ValueError("Origen de importación no admitido.")
    ids = Counter(r.reference for r in rows if r.reference)
    ips = Counter(r.ip for r in rows if r.ip)
    for row in rows:
        if row.status == "ready" and row.ip and (ids[row.reference] > 1 or ips[row.ip] > 1):
            row.status, row.reason = "conflict", "Referencia o IP repetida en el archivo."
    return rows, messages


def inventory_csv(rows: list[Row], site: str) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["ip_gestion", "nodo", "sitio"])
    writer.writerows((row.ip, row.name, site) for row in rows if row.status == "ready")
    return out.getvalue()
