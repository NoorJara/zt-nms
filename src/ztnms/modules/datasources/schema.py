"""Schema map of an external graph (M12, ADR-045).

The Cypher text is built from this map, never from fixed names: a graph whose site label is not
``Lugar`` is configured, not coded. Labels, relationship types and property names cannot be query
parameters in Cypher, so every one is validated as a plain identifier and back-quoted before it is
put in a query: a map edited from the web cannot inject Cypher.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

# role -> label in the external graph
LABELS: dict[str, str] = {
    "site": "Lugar",
    "host": "Host",
    "agg": "AGG_DEVICE",
    "slot": "Slot",
    "port": "Port",
    "radio": "Radio",
    "radiolink": "RadioLink",
    "service": "PCS_SERVICE",
    "vlan": "Vlan",
    "lag": "LAG",
}
# role -> relationship type
RELS: dict[str, str] = {
    "located_in": "LOCATED_IN",
    "topology": "TOPOLOGY_LINK",
    "radiolink": "RadioLink",
    "has_slot": "HAS_SLOT",
    "has_port": "HAS_PORT",
    "has_radio": "HAS_RADIO",
    "uses_link": "USES_LINK",
    "lldp": "LLDP_LINK",
    "alias": "CONNECTED_BY_ALIAS",
    "has_service": "HAS_SERVICE",
    "carries": "CARRIES_SERVICE",
    "has_vlan": "HAS_VLAN",
    "uses_lag": "USES_LAG",
}
# role -> {field -> property name}
PROPS: dict[str, dict[str, str]] = {
    "site": {
        "nemo": "nemo",
        "name": "nombre_lugar",
        "region": "region",
        "comuna": "comuna",
        "lat": "latitud",
        "lon": "longitud",
        "status": "estado",
    },
    "host": {
        "name": "name",
        "nemo": "nemo",
        "ip": "ip",
        "ip_mgmt": "ip_gestion",
        "brand": "marca",
        "model": "modelo",
        "tech": "tech",
        "kind": "tipo_equipo",
        "zabbix_id": "zabbix_id",
        "chassis_id": "chassis_id",
        "lldp_name": "lldp_sys_name",
    },
    "slot": {"uid": "uid", "slot_id": "slot_id", "name": "name", "card": "card"},
    "port": {
        "uid": "uid",
        "port_id": "port_id",
        "name": "name",
        "interface": "interface",
        "alias": "alias",
        "port_type": "port_type",
        "adm_status": "adm_status",
        "lag_class": "lag_class",
    },
    "radio": {"uid": "uid", "radio_id": "radio_id", "model": "modelo_radio"},
    "radiolink": {"uid": "uid", "type": "type"},
    "service": {"uid": "uid", "transport": "transporte", "agg": "equipo_agg"},
    "vlan": {"uid": "uid", "vlan_id": "vlan_id", "name": "name"},
    "lag": {"uid": "uid", "id": "id_lag"},
    # properties of the relationships
    "topology": {
        "techs": "techs",
        "link_types": "link_types",
        "source_ports": "source_ports",
        "target_ports": "target_ports",
        "line_count": "line_count",
        "source": "source",
    },
    "carries": {
        "route_id": "route_id",
        "hop": "hop",
        "route_roles": "route_roles",
        "source": "source",
    },
}
# values that classify links; they are data of the graph, so they are configurable too
VALUES: dict[str, list[str]] = {
    "physical_link_types": ["RADIO", "FO"],
    "logical_link_types": ["SERVICE_VLAN", "SERVICE_VLAN_L1_TN"],
}
MAX_HOPS = 30


class SchemaError(ValueError):
    """The schema map has an unknown role, a bad identifier or a wrong shape."""


def default_schema() -> dict[str, Any]:
    return {
        "labels": dict(LABELS),
        "rels": dict(RELS),
        "props": {k: dict(v) for k, v in PROPS.items()},
        "values": copy.deepcopy(VALUES),
    }


def _ident(value: Any, where: str) -> str:
    if not isinstance(value, str) or not IDENT.match(value):
        raise SchemaError(f"{where}: '{value}' no es un identificador válido (letras, dígitos, _)")
    return value


def _section(raw: Mapping[str, Any], name: str, defaults: Mapping[str, Any]) -> dict[str, Any]:
    given = raw.get(name)
    given = {} if given is None else given
    if not isinstance(given, Mapping):
        raise SchemaError(f"'{name}' debe ser un objeto")
    unknown = set(given) - set(defaults)
    if unknown:
        raise SchemaError(f"'{name}': claves desconocidas {sorted(unknown)}")
    return {**defaults, **given}


class Schema:
    """A validated schema map. Build it with :func:`Schema.from_map` (missing entries take the
    defaults, so a map only lists what differs)."""

    def __init__(
        self,
        labels: dict[str, str],
        rels: dict[str, str],
        props: dict[str, dict[str, str]],
        values: dict[str, list[str]],
    ) -> None:
        self.labels, self.rels, self.props, self.values = labels, rels, props, values

    @classmethod
    def from_map(cls, raw: Mapping[str, Any] | None) -> Schema:
        raw = raw or {}
        if not isinstance(raw, Mapping):
            raise SchemaError("el mapa de esquema debe ser un objeto JSON")
        unknown = set(raw) - {"labels", "rels", "props", "values"}
        if unknown:
            raise SchemaError(f"claves desconocidas {sorted(unknown)}")
        labels = _section(raw, "labels", LABELS)
        rels = _section(raw, "rels", RELS)
        for role, name in labels.items():
            _ident(name, f"labels.{role}")
        for role, name in rels.items():
            _ident(name, f"rels.{role}")
        given = raw.get("props")
        given = {} if given is None else given
        if not isinstance(given, Mapping):
            raise SchemaError("'props' debe ser un objeto")
        if set(given) - set(PROPS):
            raise SchemaError(f"'props': roles desconocidos {sorted(set(given) - set(PROPS))}")
        props: dict[str, dict[str, str]] = {}
        for role, fields in PROPS.items():
            props[role] = _section(given, role, fields)
            for field, name in props[role].items():
                _ident(name, f"props.{role}.{field}")
        values = _section(raw, "values", VALUES)
        for key, items in values.items():
            if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                raise SchemaError(f"values.{key} debe ser una lista de textos")
        return cls(labels, rels, props, {k: [str(i) for i in v] for k, v in values.items()})

    # --- identifiers, already validated, ready to be placed in Cypher ---
    def label(self, role: str) -> str:
        return f"`{self.labels[role]}`"

    def rel(self, role: str) -> str:
        return f"`{self.rels[role]}`"

    def prop(self, role: str, field: str) -> str:
        """``var.`name```-ready property name (quoted); use as ``f"n.{schema.prop(...)}"``."""
        return f"`{self.props[role][field]}`"

    def physical(self) -> list[str]:
        return list(self.values["physical_link_types"])

    def logical(self) -> list[str]:
        return list(self.values["logical_link_types"])

    def labels_to_count(self) -> list[tuple[str, str]]:
        """(role, label) of every node label, for the connection test."""
        return [(role, name) for role, name in self.labels.items()]

    def as_map(self) -> dict[str, Any]:
        return {
            "labels": dict(self.labels),
            "rels": dict(self.rels),
            "props": {k: dict(v) for k, v in self.props.items()},
            "values": {k: list(v) for k, v in self.values.items()},
        }
