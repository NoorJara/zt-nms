"""Names of the enumerated states stored as text in ``sample_status`` (RFC values, display only).

A metric without an entry here is stored as its numeric code."""

from __future__ import annotations

_IF = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notPresent",
       7: "lowerLayerDown"}  # fmt: skip

ENUMS: dict[str, dict[int, str]] = {
    "if.oper_status": _IF,
    "mpls.tunnel_oper_status": _IF,
    "mpls.vrf_oper_status": {1: "up", 2: "down"},
    "mpls.ldp_session_state": {
        1: "nonexistent", 2: "initialized", 3: "openrec", 4: "opensent", 5: "operational",
    },
    "mpls.pw_oper_status": {
        1: "up", 2: "down", 3: "testing", 4: "dormant", 5: "notPresent", 6: "lowerLayerDown",
    },
    "bgp.peer_state": {
        1: "idle", 2: "connect", 3: "active", 4: "opensent", 5: "openconfirm", 6: "established",
    },
    "ospf.neighbor_state": {
        1: "down", 2: "attempt", 3: "init", 4: "twoWay", 5: "exchangeStart", 6: "exchange",
        7: "loading", 8: "full",
    },
    "mpls.ldp_entity_state": {1: "unknown", 2: "enabled", 3: "disabled"},
    "mpls.xc_oper_status": {
        1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notPresent",
        7: "lowerLayerDown",
    },
    "mpls.cpw_oper_status": {
        1: "up", 2: "down", 3: "testing", 4: "dormant", 5: "notPresent", 6: "lowerLayerDown",
    },
    "mpls.hw_pw_status": {1: "up", 2: "down", 3: "plugout", 4: "backup"},
    "bfd.session_state": {1: "adminDown", 2: "down", 3: "init", 4: "up"},
    "bgp.peer2_state": {
        1: "idle", 2: "connect", 3: "active", 4: "opensent", 5: "openconfirm", 6: "established",
    },
    # ENVIRONMENT: Cisco CiscoEnvMonState, Huawei fan (normal/abnormal) and power (supply...)
    "env.fan_state": {1: "normal", 2: "warning", 3: "critical", 4: "shutdown", 5: "notPresent",
                      6: "notFunctioning"},
    "env.psu_state": {1: "normal", 2: "warning", 3: "critical", 4: "shutdown", 5: "notPresent",
                      6: "notFunctioning"},
    "env.hw_fan_state": {1: "normal", 2: "abnormal"},
    "env.hw_psu_state": {1: "supply", 2: "notSupply", 3: "sleep", 4: "unknown"},
    # ALARMS: ceAlarmSeverity (0 = no alarm)
    "alarm.entity_severity": {0: "none", 1: "critical", 2: "major", 3: "minor", 4: "info"},
}  # fmt: skip

# States that mean "healthy" for each metric (drives the colour of a state in the data view).
HEALTHY: dict[str, frozenset[str]] = {
    "if.oper_status": frozenset({"up"}),
    "mpls.tunnel_oper_status": frozenset({"up"}),
    "mpls.vrf_oper_status": frozenset({"up"}),
    "mpls.ldp_session_state": frozenset({"operational"}),
    "mpls.pw_oper_status": frozenset({"up"}),
    "bgp.peer_state": frozenset({"established"}),
    "ospf.neighbor_state": frozenset({"full"}),
    "mpls.ldp_entity_state": frozenset({"enabled"}),
    "mpls.xc_oper_status": frozenset({"up"}),
    "mpls.cpw_oper_status": frozenset({"up"}),
    "mpls.hw_pw_status": frozenset({"up"}),
    "bfd.session_state": frozenset({"up"}),
    "bgp.peer2_state": frozenset({"established"}),
    "env.fan_state": frozenset({"normal"}),
    "env.psu_state": frozenset({"normal"}),
    "env.hw_fan_state": frozenset({"normal"}),
    "env.hw_psu_state": frozenset({"supply"}),
    "alarm.entity_severity": frozenset({"none"}),
}


def state_name(metric_key: str, code: float | int) -> str:
    return ENUMS.get(metric_key, {}).get(int(code), str(int(code)))
