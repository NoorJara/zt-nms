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

from ztnms.i18n import translate_text as _t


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
        _c("cpu", _t("CPU"), _t("uso de procesador"), "cpu.usage", True),
        _c("ram", _t("RAM"), _t("memoria usada"), "mem.usage, mem.used", True),
        _c("temperatura", _t("Temperatura"), _t("sensores de temperatura"), "sensor.temperature"),
        _c("voltaje", _t("Voltaje"), _t("sensores de voltaje"), "sensor.voltage"),
        _c("ventilador_rpm", _t("Velocidad de ventiladores"), _t("rpm que mide el sensor"), "sensor.fan"),
        _c("uptime", _t("Uptime"), _t("tiempo encendido"), "sys.uptime", True),
    ),
    "interfaces": (
        _c("estado", _t("Estado"), _t("operativa arriba/abajo"), "if.oper_status", True),
        _c("trafico", _t("Tráfico"), _t("entrada y salida"), "if.in_octets, if.out_octets", True),
        _c("errores", _t("Errores"), _t("de entrada y salida"), "if.in_errors, if.out_errors", True),
        _c("descartes", _t("Descartes"), _t("paquetes descartados"), "if.in_discards, if.out_discards"),
        _c("velocidad", _t("Velocidad"), _t("velocidad negociada"), "if.speed"),
    ),
    "optics": (
        _c("rx", _t("Potencia de recepción"), _t("Rx en dBm"), "optic.rx_power, optic.power", True),
        _c("tx", _t("Potencia de transmisión"), _t("Tx en dBm"), "optic.tx_power", True),
        _c("temp_modulo", _t("Temperatura del módulo"), _t("del transceptor"), "optic.temperature"),
        _c("bias", _t("Corriente de polarización"), _t("bias del láser"), "optic.bias"),
    ),
    "protocols": (
        _c("bgp", _t("Vecinos BGP"), _t("estado de cada peer"), "bgp.peer_state, bgp.peer2_state", True),
        _c("bgp_trans", _t("Transiciones BGP"), _t("cambios de estado"), "bgp.peer2_transitions"),
        _c("ospf", _t("Vecinos OSPF"), _t("estado de adyacencias"), "ospf.neighbor_state", True),
        _c("ospf_carga", _t("Carga OSPF"), _t("LSAs y cálculos SPF"), "ospf.area_lsa_count, ospf.area_spf_runs"),
    ),
    "mpls": (
        _c("ldp", _t("Sesiones LDP"), _t("sesiones y entidades"), "mpls.ldp_session_state, mpls.ldp_entity_state", True),
        _c("pw", _t("Pseudowires"), _t("estado de cada PW"), "mpls.pw_oper_status, mpls.cpw_oper_status, mpls.hw_pw_status", True),
        _c("te", _t("Túneles TE"), _t("estado de túneles"), "mpls.tunnel_oper_status", True),
        _c("bfd", _t("BFD"), _t("sesiones BFD"), "bfd.session_state", True),
        _c("vrf", _t("VRF"), _t("estado e interfaces activas"), "mpls.vrf_oper_status, mpls.vrf_active_interfaces"),
        _c("xc", _t("Cross-connects"), _t("estado de cross-connects"), "mpls.xc_oper_status"),
    ),
    "lldp": (_c("lldp", "Vecinos LLDP", "se descubre por CLI, no por SNMP", "lldp.neighbor", True),),
    "environment": (
        _c("psu", _t("Fuentes de poder"), _t("estado de cada fuente"), "env.psu_state, env.hw_psu_state", True),
        _c("ventilador_estado", _t("Estado de ventiladores"), _t("normal, advertencia, crítico o ausente"), "env.fan_state, env.hw_fan_state", True),
    ),
    "alarms": (_c("alarmas", "Severidad de entidades", "alarma por componente", "alarm.entity_severity", True),),
    "transport_radio": (
        _c("radio_pot", _t("Potencia Rx / Tx"), _t("del enlace de radio"), "radio.rx_power, radio.tx_power", True),
        _c("radio_estado", _t("Portadora y transmisor"), _t("estado"), "radio.carrier_status, radio.tx_status", True),
        _c("radio_acm", _t("Modulación adaptativa"), _t("actual y máxima"), "radio.acm_current, radio.acm_selected_max"),
        _c("radio_cap", _t("Capacidad"), _t("actual y licenciada"), "radio.capacity, radio.capacity_actual, radio.capacity_licensed"),
        _c("radio_cal", _t("Calidad del enlace"), _t("errores y segundos con falla"), "radio.es, radio.ses, radio.bbe, radio.uas"),
        _c("radio_temp", _t("Temperatura del radio"), _t("del equipo de radio"), "radio.temperature"),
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
