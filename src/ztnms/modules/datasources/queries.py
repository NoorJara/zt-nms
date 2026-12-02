# ruff: noqa: E501  (Cypher text is clearer on one line)
"""Parameterised, read-only Cypher over the external transport graph (M12, ADR-045).

Plain Cypher, no APOC. Labels, relationship types and property names come from the validated
:class:`Schema` (back-quoted); every VALUE travels as a query parameter. The only literal that is not
a parameter is the hop limit of a path, because Cypher does not accept a parameter there: it is an
integer clamped to ``1..MAX_HOPS``.

Every function returns JSON-serialisable dicts (they go into the PostgreSQL cache as they are).
A property that is null or empty in the graph (brand, model, tech, kind...) comes back as ``None``;
lists that arrive as a single string are made lists; ``lag_class`` is lower-cased.
"""

from __future__ import annotations

import re
from typing import Any

from ztnms.modules.datasources.client import GraphClient
from ztnms.modules.datasources.schema import MAX_HOPS, Schema

MICROWAVE_TECHS = {"MMOO", "MMOO_BE"}
TECH_LABELS = {"MMOO": "Microondas", "MMOO_BE": "Microondas banda E", "FO": "Fibra óptica"}
_SPLIT = re.compile(r"[,;|]\s*")


# --- normalisation ------------------------------------------------------------------------------


def text(value: Any) -> str | None:
    """None and blank strings are the same thing: a value the graph does not have."""
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def as_list(value: Any) -> list[str]:
    """A list property that may arrive as one string, a list, or nothing."""
    if value is None:
        return []
    if isinstance(value, list | tuple):
        return [s for s in (text(v) for v in value) if s]
    s = text(value)
    return [p for p in _SPLIT.split(s) if p] if s else []


def coordinate(value: Any, limit: float) -> float | None:
    """A latitude/longitude as the graph may hold it (number, or text with a decimal comma)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    return number if abs(number) <= limit and number == number else None  # NaN is not a place


def usable_coords(lat: Any, lon: Any) -> tuple[float | None, float | None]:
    """Both or neither; (0, 0) is a missing value in disguise, not a place."""
    la, lo = coordinate(lat, 90.0), coordinate(lon, 180.0)
    if la is None or lo is None or (la == 0 and lo == 0):
        return None, None
    return la, lo


def lag_class(value: Any) -> str | None:
    s = text(value)
    return s.lower() if s else None


def link_class(link_types: list[str], schema: Schema) -> str:
    """physical (radio or fibre) / logical (service VLAN) / unknown, from the link types."""
    types = {t.upper() for t in link_types}
    if types & {t.upper() for t in schema.physical()}:
        return "physical"
    if types & {t.upper() for t in schema.logical()}:
        return "logical"
    return "unknown"


def tech_label(tech: str | None) -> str:
    """A readable name for a technology (MMOO -> Microondas); anything unknown is shown as it is."""
    if not tech:
        return "—"
    return TECH_LABELS.get(tech.upper(), tech)


def tech_family(tech: str | None, kind: str | None) -> str:
    """microwave / fibre / other. Microwave hosts have no tipo_equipo: tech tells them apart."""
    t = (tech or "").upper()
    if t in MICROWAVE_TECHS:
        return "microwave"
    if t == "FO":
        return "fibre"
    return "other"


def clamp_hops(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = 12
    return max(1, min(n, MAX_HOPS))


# --- building blocks ----------------------------------------------------------------------------


def host_map(schema: Schema, var: str) -> str:
    """Cypher map literal with the fields of a Host (aliases are ours, properties the map's)."""
    p = schema.props["host"]
    fields = ", ".join(f"{k}: {var}.`{v}`" for k, v in p.items())
    return f"{{{fields}, is_agg: '{schema.labels['agg']}' IN labels({var})}}"


def _host(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "name": text(row.get("name")),
        "nemo": text(row.get("nemo")),
        "ip": text(row.get("ip")),
        "ip_mgmt": text(row.get("ip_mgmt")),
        "brand": (text(row.get("brand")) or "").upper() or None,
        "model": text(row.get("model")),
        "tech": text(row.get("tech")),
        "kind": text(row.get("kind")),
        "is_agg": bool(row.get("is_agg")),
        "zabbix_id": text(row.get("zabbix_id")),
        "chassis_id": text(row.get("chassis_id")),
        "lldp_name": text(row.get("lldp_name")),
        "family": tech_family(text(row.get("tech")), text(row.get("kind"))),
    }


def _rel_props(schema: Schema, var: str) -> str:
    p = schema.props["topology"]
    return "{" + ", ".join(f"{k}: {var}.`{v}`" for k, v in p.items()) + "}"


def _site_of(schema: Schema, var: str) -> str:
    return (
        f"head([({var})-[:{schema.rel('located_in')}]->(s:{schema.label('site')}) "
        f"| s.{schema.prop('site', 'nemo')}])"
    )


# --- queries ------------------------------------------------------------------------------------


async def site(client: GraphClient, schema: Schema, nemo: str) -> dict[str, Any] | None:
    p = schema.props["site"]
    fields = ", ".join(f"{k}: s.`{v}`" for k, v in p.items())
    rows = await client.read(
        f"MATCH (s:{schema.label('site')}) WHERE s.{schema.prop('site', 'nemo')} = $nemo "
        f"RETURN {{{fields}}} AS s LIMIT 1",
        nemo=nemo,
    )
    if not rows:
        return None
    s = rows[0]["s"]
    lat, lon = usable_coords(s.get("lat"), s.get("lon"))
    return {
        "nemo": text(s.get("nemo")),
        "name": text(s.get("name")),
        "region": text(s.get("region")),
        "comuna": text(s.get("comuna")),
        "lat": lat,
        "lon": lon,
        "status": text(s.get("status")),
    }


async def hosts_of_site(client: GraphClient, schema: Schema, nemo: str) -> list[dict[str, Any]]:
    rows = await client.read(
        f"MATCH (h:{schema.label('host')})-[:{schema.rel('located_in')}]->(s:{schema.label('site')}) "
        f"WHERE s.{schema.prop('site', 'nemo')} = $nemo "
        f"RETURN {host_map(schema, 'h')} AS h ORDER BY h.{schema.prop('host', 'name')}",
        nemo=nemo,
    )
    return [h for h in (_host(r["h"]) for r in rows) if h]


def _link(row: dict[str, Any], schema: Schema) -> dict[str, Any]:
    rel = row["r"] or {}
    outgoing = bool(row["outgoing"])
    is_radiolink = row["rel"] == schema.rels["radiolink"]
    other = _host(row["other"]) or {}
    types = as_list(rel.get("link_types")) or (["RADIO"] if is_radiolink else [])
    techs = as_list(rel.get("techs")) or (
        [other["tech"]] if is_radiolink and other.get("tech") else []
    )
    src_ports, dst_ports = as_list(rel.get("source_ports")), as_list(rel.get("target_ports"))
    local_ports, remote_ports = (src_ports, dst_ports) if outgoing else (dst_ports, src_ports)
    raw_lines = rel.get("line_count")
    try:
        lines = int(raw_lines) if raw_lines is not None else 1
    except (TypeError, ValueError):
        lines = 1
    return {
        "id": str(row["id"]),
        "local": row["host"],
        "remote": other.get("name"),
        "remote_host": other,
        "remote_site": text(row.get("other_site")) or other.get("nemo"),
        "outgoing": outgoing,
        "relation": row["rel"],
        "techs": techs,
        "link_types": types,
        "local_ports": local_ports,
        "remote_ports": remote_ports,
        "line_count": lines,
        "source": text(rel.get("source")),
        "kind": link_class(types, schema),
    }


async def _links(
    client: GraphClient, schema: Schema, where: str, **params: Any
) -> list[dict[str, Any]]:
    rels = f"{schema.rel('topology')}|{schema.rel('radiolink')}"
    rows = await client.read(
        f"MATCH (h:{schema.label('host')}) WHERE {where} "
        f"MATCH (h)-[r:{rels}]-(o:{schema.label('host')}) "
        f"RETURN elementId(r) AS id, type(r) AS rel, startNode(r) = h AS outgoing, "
        f"h.{schema.prop('host', 'name')} AS host, {host_map(schema, 'o')} AS other, "
        f"{_site_of(schema, 'o')} AS other_site, {_rel_props(schema, 'r')} AS r",
        **params,
    )
    links = [_link(r, schema) for r in rows]
    links.sort(key=lambda x: (x["local"] or "", x["remote"] or "", x["kind"], x["techs"], x["id"]))
    return links


async def links_of_host(client: GraphClient, schema: Schema, name: str) -> list[dict[str, Any]]:
    """Neighbours of a host: TOPOLOGY_LINK and the direct RadioLink relation, both directions."""
    return await _links(client, schema, f"h.{schema.prop('host', 'name')} = $name", name=name)


async def links_of_site(client: GraphClient, schema: Schema, nemo: str) -> list[dict[str, Any]]:
    """Links of every host of a site. A link between two hosts of the site appears once."""
    where = (
        f"exists {{ (h)-[:{schema.rel('located_in')}]->(s:{schema.label('site')}) "
        f"WHERE s.{schema.prop('site', 'nemo')} = $nemo }}"
    )
    links = await _links(client, schema, where, nemo=nemo)
    seen: set[str] = set()
    unique = []
    for ln in links:
        if ln["id"] not in seen:
            seen.add(ln["id"])
            unique.append(ln)
    return unique


AREA_LEVELS = 8
AREA_HOSTS = 300


async def area_of_host(client: GraphClient, schema: Schema, name: str) -> dict[str, Any]:
    """The PHYSICAL neighbourhood of a host, level by level up to the aggregators: who depends on
    whom (ADR-097). The walk does not go past an aggregator; it is bounded and says if it was cut."""
    p = schema.props["host"]["name"]
    first = await client.read(
        f"MATCH (h:{schema.label('host')}) WHERE h.`{p}` = $name RETURN {host_map(schema, 'h')} AS h LIMIT 1",
        name=name,
    )
    root = _host(first[0]["h"]) if first else None
    if root is None:
        return {"found": False}
    hosts: dict[str, dict[str, Any]] = {name: root}
    links: dict[str, dict[str, Any]] = {}
    frontier, truncated = [name], False
    for _level in range(AREA_LEVELS):
        if not frontier:
            break
        nxt: list[str] = []
        for ln in await _links(client, schema, f"h.`{p}` IN $names", names=frontier):
            here, there = ln["local"], ln["remote"]
            if (
                not here
                or not there
                or (ln["kind"] != "physical" and ln["relation"] != schema.rels["radiolink"])
            ):
                continue
            if there not in hosts:
                if len(hosts) >= AREA_HOSTS:
                    truncated = True
                    continue
                hosts[there] = ln["remote_host"]
                if not ln["remote_host"].get("is_agg"):
                    nxt.append(there)
            links.setdefault(
                ln["id"],
                {
                    "a": here,
                    "b": there,
                    "a_ports": ln["local_ports"],
                    "b_ports": ln["remote_ports"],
                    "lines": ln["line_count"],
                },
            )
        frontier = nxt
    return {"found": True, "host": name, "hosts": hosts, "links": list(links.values()),
            "truncated": truncated or bool(frontier)}  # fmt: skip


async def radios_of_host(client: GraphClient, schema: Schema, name: str) -> list[dict[str, Any]]:
    """Radios of a host (Slot > Port > Radio > RadioLink). Empty, without error, for a brand
    that has no slots (Aviat)."""
    sl, po, ra, rl = (schema.props[k] for k in ("slot", "port", "radio", "radiolink"))
    h = schema.prop("host", "name")
    rows = await client.read(
        f"MATCH (h:{schema.label('host')})-[:{schema.rel('has_slot')}]->(s:{schema.label('slot')})"
        f"-[:{schema.rel('has_port')}]->(p:{schema.label('port')})"
        f"-[:{schema.rel('has_radio')}]->(r:{schema.label('radio')}) WHERE h.{h} = $name "
        f"OPTIONAL MATCH (r)-[:{schema.rel('uses_link')}]->(l:{schema.label('radiolink')}) "
        f"OPTIONAL MATCH (l)<-[:{schema.rel('uses_link')}]-(r2:{schema.label('radio')})"
        f"<-[:{schema.rel('has_radio')}]-(p2:{schema.label('port')})"
        f"<-[:{schema.rel('has_port')}]-(:{schema.label('slot')})"
        f"<-[:{schema.rel('has_slot')}]-(h2:{schema.label('host')}) WHERE r2 <> r "
        f"RETURN s.`{sl['slot_id']}` AS slot, s.`{sl['card']}` AS card, "
        f"p.`{po['name']}` AS port, p.`{po['port_type']}` AS port_type, "
        f"p.`{po['adm_status']}` AS adm_status, p.`{po['lag_class']}` AS lag_class, "
        f"r.`{ra['radio_id']}` AS radio_id, r.`{ra['model']}` AS radio_model, "
        f"l.`{rl['type']}` AS link_type, h2.{h} AS far_host, p2.`{po['name']}` AS far_port "
        f"ORDER BY port, far_host",
        name=name,
    )
    return [
        {
            "slot": text(r["slot"]),
            "card": text(r["card"]),
            "port": text(r["port"]),
            "port_type": text(r["port_type"]),
            "adm_status": text(r["adm_status"]),
            "lag_class": lag_class(r["lag_class"]),
            "radio_id": text(r["radio_id"]),
            "radio_model": text(r["radio_model"]),
            "link_type": text(r["link_type"]),
            "far_host": text(r["far_host"]),
            "far_port": text(r["far_port"]),
        }
        for r in rows
    ]


async def services_of_host(client: GraphClient, schema: Schema, name: str) -> list[dict[str, Any]]:
    """Services of a host and their route, ordered by route and hop."""
    sv, ca = schema.props["service"], schema.props["carries"]
    po, vl = schema.props["port"], schema.props["vlan"]
    owner = (
        f"head([(hh:{schema.label('host')})-[:{schema.rel('has_slot')}|{schema.rel('has_port')}"
        f"|{schema.rel('alias')}|{schema.rel('has_vlan')}*1..3]->(x) | hh.{schema.prop('host', 'name')}])"
    )
    rows = await client.read(
        f"MATCH (h:{schema.label('host')})-[:{schema.rel('has_service')}]->(sv:{schema.label('service')}) "
        f"WHERE h.{schema.prop('host', 'name')} = $name "
        f"OPTIONAL MATCH (x)-[c:{schema.rel('carries')}]->(sv) "
        f"WHERE x:{schema.label('port')} OR x:{schema.label('vlan')} "
        f"RETURN sv.`{sv['uid']}` AS uid, sv.`{sv['transport']}` AS transport, "
        f"sv.`{sv['agg']}` AS agg, collect(CASE WHEN x IS NULL THEN NULL ELSE {{"
        f"kind: CASE WHEN x:{schema.label('vlan')} THEN 'vlan' ELSE 'port' END, "
        f"ref: coalesce(x.`{po['name']}`, x.`{vl['name']}`, x.`{po['uid']}`), host: {owner}, "
        f"route_id: c.`{ca['route_id']}`, hop: c.`{ca['hop']}`, "
        f"route_roles: c.`{ca['route_roles']}`, source: c.`{ca['source']}`}} END) AS route "
        f"ORDER BY uid",
        name=name,
    )
    out = []
    for r in rows:
        steps = [
            {
                "kind": s["kind"],
                "ref": text(s["ref"]),
                "host": text(s["host"]),
                "route_id": text(s["route_id"]),
                "hop": s["hop"] if isinstance(s["hop"], int) else None,
                "roles": as_list(s["route_roles"]),
                "source": text(s["source"]),
            }
            for s in r["route"]
        ]
        steps.sort(key=lambda s: (s["route_id"] or "", s["hop"] if s["hop"] is not None else 10**6))
        out.append(
            {
                "uid": text(r["uid"]),
                "transport": text(r["transport"]),
                "agg": text(r["agg"]),
                "route": steps,
            }
        )
    return out


async def host_by_ip(client: GraphClient, schema: Schema, ip: str) -> dict[str, Any] | None:
    """A host by management IP: ``ip``, or ``ip_gestion`` on aggregators (``ip`` wins)."""
    p = schema.props["host"]
    rows = await client.read(
        f"MATCH (h:{schema.label('host')}) WHERE h.`{p['ip']}` = $ip OR h.`{p['ip_mgmt']}` = $ip "
        f"RETURN {host_map(schema, 'h')} AS h, h.`{p['ip']}` = $ip AS exact "
        f"ORDER BY exact DESC, h.`{p['name']}` LIMIT 1",
        ip=ip,
    )
    return _host(rows[0]["h"]) if rows else None


async def host_by_name(client: GraphClient, schema: Schema, name: str) -> dict[str, Any] | None:
    p = schema.props["host"]
    rows = await client.read(
        f"MATCH (h:{schema.label('host')}) WHERE toLower(h.`{p['name']}`) = toLower($name) "
        f"RETURN {host_map(schema, 'h')} AS h ORDER BY h.`{p['name']}` LIMIT 1",
        name=name,
    )
    return _host(rows[0]["h"]) if rows else None


def _path_where(schema: Schema) -> str:
    link_types = f"r.`{schema.props['topology']['link_types']}`"
    return (
        f"all(r IN relationships(p) WHERE type(r) = '{schema.rels['radiolink']}' OR "
        f"any(t IN CASE WHEN {link_types} IS :: LIST<ANY> THEN {link_types} "
        f"ELSE [{link_types}] END WHERE toUpper(toString(t)) IN $allowed))"
    )


async def shortest_path(
    client: GraphClient,
    schema: Schema,
    *,
    source: str,
    target: str,
    by: str = "host",
    max_hops: int = 12,
    include_logical: bool = False,
) -> dict[str, Any]:
    """Shortest path between two hosts (``by="host"``, names) or two sites (``by="site"``, nemos).

    By default only physical links count (radio and fibre link types, plus the direct RadioLink
    relation); ``include_logical`` also lets logical (service VLAN) links in. ``max_hops`` caps it.
    """
    hops = clamp_hops(max_hops)
    allowed = {t.upper() for t in schema.physical()}
    if include_logical:
        allowed |= {t.upper() for t in schema.logical()}
    rels = f"{schema.rel('topology')}|{schema.rel('radiolink')}"
    h, s = schema.prop("host", "name"), schema.prop("site", "nemo")
    if by == "site":
        start = (
            f"MATCH (sa:{schema.label('site')})<-[:{schema.rel('located_in')}]-(a:{schema.label('host')}), "
            f"(sb:{schema.label('site')})<-[:{schema.rel('located_in')}]-(b:{schema.label('host')}) "
            f"WHERE sa.{s} = $source AND sb.{s} = $target AND a <> b "
        )
    else:
        start = (
            f"MATCH (a:{schema.label('host')}), (b:{schema.label('host')}) "
            f"WHERE a.{h} = $source AND b.{h} = $target AND a <> b "
        )
    rel_map = _rel_props(schema, "r")
    rows = await client.read(
        f"{start}MATCH p = shortestPath((a)-[:{rels}*..{hops}]-(b)) WHERE {_path_where(schema)} "
        f"RETURN [n IN nodes(p) | {host_map(schema, 'n')}] AS hosts, "
        f"[n IN nodes(p) | {_site_of(schema, 'n')}] AS sites, "
        f"[r IN relationships(p) | {{rel: type(r), props: {rel_map}}}] AS links, length(p) AS hops "
        f"ORDER BY hops LIMIT 1",
        source=source,
        target=target,
        allowed=sorted(allowed),
    )
    base = {"by": by, "source": source, "target": target, "max_hops": hops,
            "include_logical": include_logical}  # fmt: skip
    if not rows:
        return {**base, "found": False, "hops": 0, "hosts": [], "links": [], "sites": []}
    row = rows[0]
    links = []
    ordered_hosts = [_host(known) or {} for known in row["hosts"]]
    hop_sites = [text(site) for site in row["sites"]]
    for index, ln in enumerate(row["links"]):
        props = ln["props"] or {}
        is_rl = ln["rel"] == schema.rels["radiolink"]
        types = as_list(props.get("link_types")) or (["RADIO"] if is_rl else [])
        links.append(
            {
                "relation": ln["rel"],
                "techs": as_list(props.get("techs")),
                "link_types": types,
                "kind": link_class(types, schema),
                "from_host": ordered_hosts[index].get("name"),
                "to_host": ordered_hosts[index + 1].get("name"),
            }
        )
    hosts = [h or {"name": None, "nemo": None} for h in ordered_hosts]
    sites: list[str] = []
    for nemo in row["sites"]:
        if nemo and (not sites or sites[-1] != nemo):
            sites.append(nemo)
    return {**base, "found": True, "hops": int(row["hops"]), "hosts": hosts, "links": links,
            "sites": sites, "hop_sites": hop_sites}  # fmt: skip


# --- the whole transport topology, for the map ---------------------------------------------------------


def aggregate_site_links(raw: list[dict[str, Any]], schema: Schema) -> list[dict[str, Any]]:
    """Host-to-host links -> one entry per pair of places and technology: what the map draws.

    ``raw`` rows: ``a``/``b`` (place nemonics), ``rel``, ``props`` (the TOPOLOGY_LINK properties) and
    the two host names. A link inside one place, or with an end that has no place, is not drawable
    and is left out. The two bands of a dual-band link stay two entries."""
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in raw:
        a, b = text(row.get("a")), text(row.get("b"))
        if not a or not b or a == b:
            continue
        props = row.get("props") or {}
        is_rl = row.get("rel") == schema.rels["radiolink"]
        types = as_list(props.get("link_types")) or (["RADIO"] if is_rl else [])
        techs = as_list(props.get("techs")) or (as_list(row.get("tech")) if is_rl else [])
        kind = link_class(types, schema)
        lo, hi = sorted((a, b))
        tech = "+".join(sorted(t.upper() for t in techs)) or "?"
        entry = groups.setdefault(
            (lo, hi, kind, tech),
            {"a": lo, "b": hi, "kind": kind, "techs": sorted(set(techs)), "link_types": [],
             "links": []},
        )  # fmt: skip
        entry["link_types"] = sorted({*entry["link_types"], *types})
        entry["links"].append(
            {
                "from": row.get("ha") if a == lo else row.get("hb"),
                "to": row.get("hb") if a == lo else row.get("ha"),
                "ports_from": as_list(props.get("source_ports" if a == lo else "target_ports")),
                "ports_to": as_list(props.get("target_ports" if a == lo else "source_ports")),
                "lines": raw_int(props.get("line_count")),
            }
        )
    out = sorted(groups.values(), key=lambda g: (g["a"], g["b"], g["kind"], ",".join(g["techs"])))
    for g in out:
        g["count"] = len(g["links"])
    return out


def raw_int(value: Any) -> int:
    try:
        return int(value) if value is not None else 1
    except (TypeError, ValueError):
        return 1


async def overview(client: GraphClient, schema: Schema) -> dict[str, Any]:
    """Every place with its equipment and every link between places (read-only, two queries)."""
    sp = schema.props["site"]
    place_fields = ", ".join(f"{k}: s.`{v}`" for k, v in sp.items())
    rows = await client.read(
        f"MATCH (s:{schema.label('site')}) "
        f"OPTIONAL MATCH (h:{schema.label('host')})-[:{schema.rel('located_in')}]->(s) "
        f"RETURN {{{place_fields}}} AS s, collect(CASE WHEN h IS NULL THEN NULL ELSE "
        f"{host_map(schema, 'h')} END) AS hosts"
    )
    places = []
    for r in rows:
        s = r["s"]
        nemo = text(s.get("nemo"))
        if not nemo:
            continue
        lat, lon = usable_coords(s.get("lat"), s.get("lon"))
        hosts = sorted(
            (h for h in (_host(x) for x in r["hosts"]) if h), key=lambda h: h["name"] or ""
        )
        places.append(
            {
                "nemo": nemo,
                "name": text(s.get("name")),
                "region": text(s.get("region")),
                "comuna": text(s.get("comuna")),
                "status": text(s.get("status")),
                "lat": lat,
                "lon": lon,
                "hosts": [
                    {
                        k: h[k]
                        for k in ("name", "brand", "model", "tech", "kind", "is_agg", "family")
                    }
                    for h in hosts
                ],
            }
        )
    places.sort(key=lambda p: str(p["nemo"]))
    rels = f"{schema.rel('topology')}|{schema.rel('radiolink')}"
    raw = await client.read(
        f"MATCH (a:{schema.label('host')})-[r:{rels}]->(b:{schema.label('host')}) "
        f"RETURN {_site_of(schema, 'a')} AS a, {_site_of(schema, 'b')} AS b, type(r) AS rel, "
        f"{_rel_props(schema, 'r')} AS props, a.{schema.prop('host', 'name')} AS ha, "
        f"b.{schema.prop('host', 'name')} AS hb, b.{schema.prop('host', 'tech')} AS tech"
    )
    return {"places": places, "links": aggregate_site_links(raw, schema)}
