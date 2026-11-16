# ruff: noqa: E501
"""The closed vocabulary of «capabilities» per catalog category (ADR-047 addendum).

What the operator sees in «Qué monitorear»: the same short list of options per category, in plain
Spanish, whether or not a node has them. Each option names the metric keys that cover it. This is a
presentation and selection vocabulary, NOT a template: it holds no OIDs and no per-device lists (the
profiles still say how to read a device, the catalog what a node really has). A rule only says
«CPU and RAM»; each node contributes what its own catalog has behind those words.

Reviewed and approved as ``docs/plans/capacidades-borrador.md`` (commit bc9a53e).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Capability:
    key: str
    label: str
    help: str
    metrics: tuple[str, ...]
    star: bool = False  # on by default


def _c(key: str, label: str, help_: str, metrics: str, star: bool = False) -> Capability:
    return Capability(key, label, help_, tuple(m.strip() for m in metrics.split(",")), star)


EXPECTED: dict[str, tuple[Capability, ...]] = {
    "base": (
        _c("cpu", "CPU", "uso de procesador", "cpu.usage", True),
        _c("ram", "RAM", "memoria usada", "mem.usage, mem.used", True),
        _c("temperatura", "Temperatura", "sensores de temperatura", "sensor.temperature"),
        _c("voltaje", "Voltaje", "sensores de voltaje", "sensor.voltage"),
        _c("ventilador_rpm", "Velocidad de ventiladores", "rpm que mide el sensor", "sensor.fan"),
        _c("uptime", "Uptime", "tiempo encendido", "sys.uptime", True),
    ),
    "interfaces": (
        _c("estado", "Estado", "operativa arriba/abajo", "if.oper_status", True),
        _c("trafico", "Tráfico", "entrada y salida", "if.in_octets, if.out_octets", True),
        _c("errores", "Errores", "de entrada y salida", "if.in_errors, if.out_errors", True),
        _c("descartes", "Descartes", "paquetes descartados", "if.in_discards, if.out_discards"),
        _c("velocidad", "Velocidad", "velocidad negociada", "if.speed"),
    ),
    "optics": (
        _c("rx", "Potencia de recepción", "Rx en dBm", "optic.rx_power, optic.power", True),
        _c("tx", "Potencia de transmisión", "Tx en dBm", "optic.tx_power", True),
        _c("temp_modulo", "Temperatura del módulo", "del transceptor", "optic.temperature"),
        _c("bias", "Corriente de polarización", "bias del láser", "optic.bias"),
    ),
    "protocols": (
        _c("bgp", "Vecinos BGP", "estado de cada peer", "bgp.peer_state, bgp.peer2_state", True),
        _c("bgp_trans", "Transiciones BGP", "cambios de estado", "bgp.peer2_transitions"),
        _c("ospf", "Vecinos OSPF", "estado de adyacencias", "ospf.neighbor_state", True),
        _c("ospf_carga", "Carga OSPF", "LSAs y cálculos SPF", "ospf.area_lsa_count, ospf.area_spf_runs"),
    ),
    "mpls": (
        _c("ldp", "Sesiones LDP", "sesiones y entidades", "mpls.ldp_session_state, mpls.ldp_entity_state", True),
        _c("pw", "Pseudowires", "estado de cada PW", "mpls.pw_oper_status, mpls.cpw_oper_status, mpls.hw_pw_status", True),
        _c("te", "Túneles TE", "estado de túneles", "mpls.tunnel_oper_status", True),
        _c("bfd", "BFD", "sesiones BFD", "bfd.session_state", True),
        _c("vrf", "VRF", "estado e interfaces activas", "mpls.vrf_oper_status, mpls.vrf_active_interfaces"),
        _c("xc", "Cross-connects", "estado de cross-connects", "mpls.xc_oper_status"),
    ),
    "lldp": (_c("lldp", "Vecinos LLDP", "se descubre por CLI, no por SNMP", "lldp.neighbor", True),),
    "environment": (
        _c("psu", "Fuentes de poder", "estado de cada fuente", "env.psu_state, env.hw_psu_state", True),
        _c("ventilador_estado", "Estado de ventiladores", "normal, advertencia, crítico o ausente", "env.fan_state, env.hw_fan_state", True),
    ),
    "alarms": (_c("alarmas", "Severidad de entidades", "alarma por componente", "alarm.entity_severity", True),),
    "transport_radio": (
        _c("radio_pot", "Potencia Rx / Tx", "del enlace de radio", "radio.rx_power, radio.tx_power", True),
        _c("radio_estado", "Portadora y transmisor", "estado", "radio.carrier_status, radio.tx_status", True),
        _c("radio_acm", "Modulación adaptativa", "actual y máxima", "radio.acm_current, radio.acm_selected_max"),
        _c("radio_cap", "Capacidad", "actual y licenciada", "radio.capacity, radio.capacity_actual, radio.capacity_licensed"),
        _c("radio_cal", "Calidad del enlace", "errores y segundos con falla", "radio.es, radio.ses, radio.bbe, radio.uas"),
        _c("radio_temp", "Temperatura del radio", "del equipo de radio", "radio.temperature"),
    ),
}  # fmt: skip

ALL_KEYS = frozenset(c.key for caps in EXPECTED.values() for c in caps)


def of(category: str) -> tuple[Capability, ...]:
    return EXPECTED.get(category, ())


def capability_of(category: str, metric: str) -> str | None:
    """The key of the option that covers ``metric`` in ``category``; None for an «other» item."""
    for cap in of(category):
        if metric in cap.metrics:
            return cap.key
    return None


def default_picks(category: str) -> list[str]:
    return [c.key for c in of(category) if c.star]
