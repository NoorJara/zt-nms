"""Display classification from inventory and identification evidence."""

from ztnms.core.models import Node, Site

SOURCE_LABELS = {
    "explicit": "Inventario",
    "discovered": "Identificación descubierta",
    "inferred": "Inferida",
    "unknown": "Sin evidencia suficiente",
}
ROLE_LABELS = {
    "provider_edge": "Router PE · Provider Edge",
    "site_gateway": "Router CSG · sitio final",
    "aggregation_extension": "Extensión de agregación",
    "access_extension": "Extensión de acceso",
    "core_router": "Router P",
    "radio": "Equipo R6K",
    "server": "Servidor",
    "external": "Vecino externo",
    "unknown": "Equipo desconocido",
}
EXPLICIT_ROLES = {
    "pe": "provider_edge",
    "p": "core_router",
    "csg": "site_gateway",
    "site_gateway": "site_gateway",
    "servidor": "server",
}
DEVICE_TYPES = {
    "pe": "provider_edge",
    "csg": "site_gateway",
    "atn": "aggregation_extension",
    "acsr": "access_extension",
    "r6k": "radio",
    "server": "server",
}
# Only families that identify equipment with a defined function. Generic routing
# capabilities and ordinary LLDP adjacency do not establish PE versus CSG.
EXTENSION_FAMILIES = {"atn", "acsr"}


def classify(node: Node, site: Site | None) -> dict[str, str | None]:
    role = (node.role or "").casefold()
    kind = (node.tipo or "").casefold()
    family = (node.family or "").casefold()
    auto = (node.attrs or {}).get("tipo_source") == "auto"
    functional_role, source, evidence = "unknown", "unknown", None
    extension = ""

    if role in EXPLICIT_ROLES:
        functional_role, source, evidence = EXPLICIT_ROLES[role], "explicit", f"Rol {node.role}"
    elif kind in DEVICE_TYPES:
        functional_role = DEVICE_TYPES[kind]
        source = "discovered" if auto else "explicit"
        evidence = f"Tipo {node.tipo}" + (f" · familia {node.family}" if auto and family else "")
        extension = kind if kind in EXTENSION_FAMILIES else ""
    elif family in EXTENSION_FAMILIES:
        functional_role, source, evidence = (
            DEVICE_TYPES[family],
            "discovered",
            f"Familia {node.family}",
        )
        extension = family

    # The generic inventory roles refine the function once ATN/ACSR is known.
    # They do not on their own identify a device as an extension of a PE.
    if extension and role in {"acceso", "agregacion"}:
        functional_role = "access_extension" if role == "acceso" else "aggregation_extension"
        evidence = f"{evidence} · rol {node.role}"

    return {
        "functional_role": functional_role,
        "functional_label": f"Extensión {extension.upper()}"
        if extension
        else ROLE_LABELS[functional_role],
        "role_source": source,
        "role_source_label": SOURCE_LABELS[source],
        "role_evidence": evidence,
        "location_type": site.tipo if site else None,
        "location_name": site.name if site else None,
    }
