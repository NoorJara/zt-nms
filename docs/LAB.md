# Laboratorio simulado — zt-nms

No hay equipos reales Cisco/Huawei/Raisecom/Ericsson disponibles. El desarrollo y las pruebas se hacen
contra nodos simulados. Todo lo del laboratorio vive en `lab/` y **nunca** se instala en producción.

## Qué valida y qué no
| Valida | No valida |
|---|---|
| Discovery, fingerprint, catálogo, poller, BD, alertas, traps, topología, UI | Bugs de firmware reales |
| Escala (prueba puntual ~500 nodos) | Índices raros, contadores que se reinician de forma inesperada |
| Fallas: interfaz caída, BGP caído, nodo sin respuesta, timeouts | Tablas lentas u OIDs declarados pero no implementados |

Cuando exista un walk real (anonimizado), se agrega a `lab/recordings/real/` y pasa a ser prueba de regresión.

## Capa 1 — snmpsim (identidad de vendor y volumen)
- Paquete `snmpsim` (lextudio). Responde con datos de archivos `.snmprec` (`OID|tipo|valor`).
- Un nodo simulado = **una IP de laboratorio + un archivo `.snmprec`**. La comunidad SNMP selecciona el
  archivo (snmpsim mapea comunidad → nombre de archivo).
- Contenedor `zt-lab-snmpsim` en la red Docker `zt-lab-sim` (172.31.10.0/24), una IP por nodo simulado.
- Contadores que avanzan: usar los módulos de variación de snmpsim (`numeric`) para `ifHCInOctets` etc.
- Fuentes de grabaciones:
  - `lab/recordings/librenms/`: subconjunto de `tests/snmpsim/*.snmprec` de LibreNMS (walks reales).
    Licencia GPL → **solo datos de prueba del laboratorio**, no se empaquetan en el producto.
    Descargar con `lab/scripts/fetch_librenms_recordings.sh` (Huawei VRP, Cisco IOS/IOS-XE/IOS-XR;
    verificar si hay Raisecom/Ericsson).
  - `lab/recordings/synthetic/`: generados por `lab/generator/` a partir de perfiles YAML de modelo
    (interfaces, CPU, memoria, temperatura, DOM, MPLS/BGP) con valores coherentes.
  - `lab/recordings/real/`: walks reales anonimizados (si se consiguen).
- Objetivo inicial: 30–50 nodos (mezcla de los cuatro vendors + genéricos).

## Capa 2 — containerlab + FRRouting (red viva)
- Topología `lab/topologies/core.clab.yml`, nombre de lab `zt-lab`, red de gestión propia
  `zt-lab-mgmt` 172.31.0.0/24 (no usar la red por defecto de containerlab).
- Imagen propia `zt-lab/frr-snmp`: FRRouting + net-snmp `snmpd` (AgentX) + `lldpd`.
  FRR exporta por AgentX sus MIBs (BGP4, OSPF, LDP…); `snmpd` aporta IF-MIB/sistema; `lldpd` aporta LLDP-MIB.
  Verificar qué MIBs exporta realmente la versión de FRR elegida y documentarlo aquí.
- Topología base: 8–10 routers (2 P, 4 PE, 2–4 CE/agregación) con OSPF + LDP/MPLS + iBGP con RR.
- Escenarios scriptados (`lab/scenarios/`): bajar un enlace, caer sesión BGP, reiniciar un router,
  saturar una interfaz (iperf3), aislar un sitio.
- Cada router envía traps a la IP del `zt-trapd` del laboratorio (puerto 1162).

## Capa 3 — generador de traps
- `lab/traps/send_trap.py` (pysnmp): envía traps v2c/v3 definidos en YAML
  (`linkDown`, `linkUp`, `bgpBackwardTransition`, alarmas Huawei/Cisco de ejemplo).
- Modo ráfaga para probar deduplicación y pérdida UDP.

## Opcional — imágenes de vendor reales
Cisco Catalyst 8000v / XRd / CML requieren licencia o registro. Fuera del alcance inicial.

## Recursos estimados en `ia-rag`
| Componente | RAM |
|---|---|
| snmpsim (50 nodos) | < 1 GB |
| containerlab 10 routers FRR | 1,5–2 GB |
| Stack zt-nms (BD + app) | 5–8 GB |

## Reglas
- Todo recurso del laboratorio lleva prefijo `zt-lab`. `make lab-down` borra SOLO esos recursos.
- El laboratorio nunca apunta a redes reales.
