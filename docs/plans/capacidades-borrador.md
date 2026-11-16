# Borrador del vocabulario de «capacidades» (para revisar; NO implementado)

Cada categoría de «Qué monitorear» muestra siempre estas opciones, con estos nombres. La columna
«Métricas que la cubren» son las claves que los perfiles ya producen hoy (ninguna inventada).
★ = se activa por defecto. «Otros de esta categoría» recoge lo que los perfiles traen y no está aquí.

| Categoría | Opción (nombre en pantalla) | Qué es | Métricas que la cubren | ★ |
|---|---|---|---|---|
| **Salud del nodo** (base) | CPU | Uso de procesador | `cpu.usage` | ★ |
| | RAM | Memoria usada | `mem.usage`, `mem.used` | ★ |
| | Temperatura | Sensores de temperatura | `sensor.temperature` | |
| | Voltaje | Sensores de voltaje | `sensor.voltage` | |
| | Velocidad de ventiladores | RPM que mide el sensor (ENTITY-SENSOR-MIB) | `sensor.fan` | |
| | Uptime | Tiempo encendido | `sys.uptime` | ★ |
| | otros: Corriente, Potencia | | `sensor.current`, `sensor.power` | |
| **Interfaces** | Estado | Operativa arriba/abajo | `if.oper_status` | ★ |
| | Tráfico | Bits de entrada y salida | `if.in_octets`, `if.out_octets` | ★ |
| | Errores | Errores de entrada y salida | `if.in_errors`, `if.out_errors` | ★ |
| | Descartes | Paquetes descartados | `if.in_discards`, `if.out_discards` | |
| | Velocidad | Velocidad negociada | `if.speed` | |
| **Ópticas** | Potencia de recepción | Rx en dBm | `optic.rx_power`, `optic.power` | ★ |
| | Potencia de transmisión | Tx en dBm | `optic.tx_power` | ★ |
| | Temperatura del módulo | | `optic.temperature` | |
| | Corriente de polarización | Bias | `optic.bias` | |
| **Protocolos (BGP/OSPF)** | Vecinos BGP | Estado de cada peer | `bgp.peer_state`, `bgp.peer2_state` | ★ |
| | Transiciones BGP | Cambios de estado del peer | `bgp.peer2_transitions` | |
| | Vecinos OSPF | Estado de adyacencias | `ospf.neighbor_state` | ★ |
| | Carga OSPF | LSAs y cálculos SPF por área | `ospf.area_lsa_count`, `ospf.area_spf_runs` | |
| **MPLS** | Sesiones LDP | Estado de sesiones y entidades LDP | `mpls.ldp_session_state`, `mpls.ldp_entity_state` | ★ |
| | Pseudowires | Estado de cada PW | `mpls.pw_oper_status`, `mpls.cpw_oper_status`, `mpls.hw_pw_status` | ★ |
| | Túneles TE | Estado de túneles | `mpls.tunnel_oper_status` | ★ |
| | BFD | Sesiones BFD | `bfd.session_state` | ★ |
| | VRF | Estado e interfaces activas de VRF | `mpls.vrf_oper_status`, `mpls.vrf_active_interfaces` | |
| | Cross-connects | | `mpls.xc_oper_status` | |
| **LLDP** | Vecinos LLDP | Se descubre por CLI (ADR-033), no por SNMP | `lldp.neighbor` | ★ |
| **Ambiente** | Fuentes de poder | Estado de cada fuente | `env.psu_state`, `env.hw_psu_state` | ★ |
| | Estado de ventiladores | Normal/advertencia/crítico/ausente según el fabricante (CISCO-ENVMON-MIB, HUAWEI-ENTITY-EXTENT-MIB) | `env.fan_state`, `env.hw_fan_state` | ★ |
| **Alarmas** | Severidad de entidades | Alarma por componente | `alarm.entity_severity` | ★ |
| **Radio de transporte** | Potencia Rx / Tx | | `radio.rx_power`, `radio.tx_power` | ★ |
| | Estado de portadora y transmisor | | `radio.carrier_status`, `radio.tx_status` | ★ |
| | Modulación adaptativa | | `radio.acm_current`, `radio.acm_selected_max` | |
| | Capacidad | actual / licenciada | `radio.capacity`, `radio.capacity_actual`, `radio.capacity_licensed` | |
| | Calidad del enlace | Errores y segundos con falla | `radio.es`, `radio.ses`, `radio.bbe`, `radio.uas` | |
| | Temperatura del equipo de radio | | `radio.temperature` | |

## Cosas que conviene que revises
1. **RAM** cubre dos métricas: `mem.usage` (porcentaje; Huawei y Raisecom) y `mem.used` (cantidad; Cisco y MIB estándar). Una sola opción las agrupa.
2. **Ventiladores: dos datos distintos, no el mismo leído dos veces.** «Velocidad» (Salud del nodo) es un número en rpm de ENTITY-SENSOR-MIB; «Estado» (Ambiente) es una enumeración de la MIB propietaria. Se dejan separados y con nombres que lo dicen.
3. **Voltaje, Corriente y Potencia** solo los dan los sensores estándar (ENTITY-SENSOR); Huawei hoy no los describe, así que en esos equipos saldrán «no disponible por SNMP estándar» y se ofrecerá el ítem por OID o por CLI.
4. **«Tráfico»** junta entrada y salida; si prefieres «Tráfico de entrada» y «Tráfico de salida» por separado, se separa.
5. **Radio** solo existe hoy para Ericsson MINI-LINK; los valores de modulación y capacidad se probaron con el nodo ficticio.
6. **Ópticas y radio con muchas instancias:** la opción activa todas sus instancias; el detalle por instancia sigue en las casillas por ítem de la ficha.
7. Los **nombres** son un borrador mío: corrige lo que no suene a tu operación.
