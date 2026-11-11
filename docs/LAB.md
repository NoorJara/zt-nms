# Laboratorio simulado — zt-nms

No hay equipos reales Cisco/Huawei/Raisecom/Ericsson disponibles. El desarrollo y las pruebas se hacen
contra nodos simulados. Todo lo del laboratorio vive en `lab/` y **nunca** se instala en producción.

## Referencia LibreNMS (solo lectura)
Clon de LibreNMS en `lab/reference/librenms` (ignorado por git, ~1,1 GB), fijado al tag estable `26.10.2`
(commit `17387db6dcb8`). Para recrearlo:
```bash
git clone --depth 1 --branch 26.10.2 https://github.com/librenms/librenms.git lab/reference/librenms
```
Sirve para consultar qué OIDs/tablas y reglas de detección usa cada OS
(`resources/definitions/os_detection/*.yaml`, `resources/definitions/os_discovery/*.yaml`;
hay `vrp`, `ios`, `iosxe`, `iosxr`, `raisecom`, `raisecom-ros`, `ericsson-ipos`, `ericsson-tn`,
`ericsson-ml`, `ericsson-6600`). Licencia GPLv3: **nunca** se copia nada al producto (ADR-007).

## Qué valida y qué no
| Valida | No valida |
|---|---|
| Discovery, fingerprint, catálogo, poller, BD, alertas, traps, topología, UI | Bugs de firmware reales |
| Escala (prueba puntual ~500 nodos) | Índices raros, contadores que se reinician de forma inesperada |
| Fallas: interfaz caída, BGP caído, nodo sin respuesta, timeouts | Tablas lentas u OIDs declarados pero no implementados |

Cuando exista un walk real (anonimizado), se agrega a `lab/recordings/real/` y pasa a ser prueba de regresión.

## Uso rápido
```bash
make lab-up     # descarga grabaciones fijadas, construye zt-lab/snmpsim, recrea el contenedor y espera "healthy"
snmpwalk -v2c -c zt-huawei-vrp 172.31.10.11 system
make lab-down   # elimina SOLO el proyecto compose zt-lab
```
Nodos actuales (`lab/snmpsim/nodes.conf`):

| IP | Comunidad | Grabación | sysObjectID |
|---|---|---|---|
| 172.31.10.11 | `zt-huawei-vrp` | `librenms/vrp_ne8000-m8.snmprec` (NE8000 M8, VRP 8) | 1.3.6.1.4.1.2011.2.360.1.9 |
| 172.31.10.12 | `zt-cisco-iosxe` | `librenms/iosxe_asr920.snmprec` (ASR920, IOS-XE) | 1.3.6.1.4.1.9.1.2102 |
| 172.31.10.13 | `zt-generic` | `synthetic/generic-linux.snmprec` (net-snmp Linux, contadores que avanzan) | 1.3.6.1.4.1.8072.3.2.10 |

Para agregar un nodo: una línea `<ip> <comunidad> <grabación>` en `nodes.conf` (IP en 172.31.10.2–127,
comunidad única) y `make lab-up`.

## Capa 1 — snmpsim (identidad de vendor y volumen)
- Paquete `snmpsim` (lextudio) 1.2.2. Responde con datos de archivos `.snmprec` (`OID|tipo|valor`).
  Las versiones de la imagen salen de `uv.lock` (grupo `lab`, `make lab-requirements`, con hashes).
- Un nodo simulado = **una IP de laboratorio + una comunidad propia + un archivo `.snmprec`**.
  snmpsim selecciona el archivo por comunidad (`<comunidad>.snmprec`); la IP la asigna el entrypoint
  como IP secundaria del contenedor.
- **Limitación conocida:** todas las IPs responden a todas las comunidades del laboratorio; un par
  IP/comunidad equivocado devuelve datos de otro nodo. Siempre usar el par de `nodes.conf`.
  (snmpsim 1.2.2 solo permite elegir archivo por IP en v2c mediante directorios con nombres md5,
  un mecanismo no documentado; se descartó por frágil — ADR-006.)
- Contenedor `zt-lab-snmpsim` en la red Docker `zt-lab-sim` (172.31.10.0/24), una IP por nodo simulado.
  Docker asigna IPs dinámicas solo en .128–.255; .2–.127 quedan para nodos simulados.
- Detalles verificados en M0:
  - snmpsim abre sus sockets antes de poder responder (las primeras consultas tardan ~20 s), por eso
    el healthcheck hace un `GET sysObjectID.0` real a cada nodo.
  - Al recrear el contenedor cambia su MAC; el entrypoint envía ARP gratuito por cada IP secundaria
    para que el host no siga usando la MAC vieja (sin esto las primeras consultas se pierden).
  - `make lab-up` siempre recrea el contenedor y el índice de snmpsim se reconstruye en cada arranque,
    para que un cambio en `nodes.conf` o en una grabación no quede oculto por la caché.
  - snmpsim 1.2.2 importa `pysmi` sin declararlo como dependencia; se agregó al grupo `lab`.
- Contadores que avanzan: usar los módulos de variación de snmpsim (`numeric`) para `ifHCInOctets` etc.
- Fuentes de grabaciones:
  - `lab/recordings/librenms/`: subconjunto de `tests/snmpsim/*.snmprec` de LibreNMS (walks reales).
    Licencia GPL → **solo datos de prueba del laboratorio**, no se empaquetan en el producto.
    Descargar con `lab/scripts/fetch_librenms_recordings.sh` (`make lab-fetch`): commit de LibreNMS
    fijado y sha256 por archivo. Verificado en M0 (commit `b05a925`, 2026-11-11): hay Huawei VRP
    (`vrp_ne8000-m8`, `vrp_ne`, `vrp_ne05e`, …), Cisco IOS/IOS-XE/IOS-XR (`iosxr_asr9001`,
    `iosxr_ncs540`, …), **Raisecom** (`raisecom-ros`, `raisecom`) y **Ericsson** (`ericsson-ipos_ssr8020`,
    `ericsson-tn_tn`, `ericsson-ml`, `ericsson-6600_6600`). Ojo: algunas grabaciones cubren solo
    una parte (p. ej. `vrp_ne8000` trae solo BGP, sin interfaces); revisar antes de usarlas.
  - `lab/recordings/synthetic/`: generados por `lab/generator/` a partir de perfiles YAML de modelo
    (interfaces, CPU, memoria, temperatura, DOM, MPLS/BGP) con valores coherentes.
  - `lab/recordings/real/`: walks reales anonimizados (si se consiguen).
- Objetivo inicial: 30–50 nodos (mezcla de los cuatro vendors + genéricos).

## SNMPv3 en el laboratorio (desde M2)
El laboratorio debe tener al menos un nodo simulado respondiendo por SNMPv3 (ADR-019), con usuarios que cubran
los niveles `noAuthNoPriv`/`authNoPriv`/`authPriv` y los protocolos SHA-1/SHA-2 y AES-128/192/256.
Verificado: snmpsim 1.2.2 autentica v3 pero **descarta las peticiones con contexto vacío** (las que usan los
equipos reales); por eso los nodos v3 se implementan con otro agente (ver plan de M2).

## Capa 2 — containerlab + FRRouting (red viva)
- Topología `lab/topologies/core.clab.yml`, nombre de lab `zt-lab`, red de gestión propia
  `zt-lab-mgmt` 172.31.0.0/24 (no usar la red por defecto de containerlab).
- Imagen propia `zt-lab/frr-snmp`: FRRouting + net-snmp `snmpd` (AgentX) + `lldpd`.
  FRR exporta por AgentX sus MIBs (BGP4, OSPF, LDP…); `snmpd` aporta IF-MIB/sistema; `lldpd` aporta
  **LLDP-MIB vía AgentX** (`lldpd -x`), así los vecinos LLDP del laboratorio son reales y coherentes.
- Los routers `zt-lab` exponen además una **CLI de prueba por SSH y por Telnet** (usuario de solo lectura)
  para probar el adaptador CLI (M5). Es el único destino SSH/Telnet permitido durante el desarrollo.
  Verificar qué MIBs exporta realmente la versión de FRR elegida y documentarlo aquí.
- Topología base: 8–10 routers (2 P, 4 PE, 2–4 CE/agregación) con OSPF + LDP/MPLS + iBGP con RR.
- Escenarios scriptados (`lab/scenarios/`): bajar un enlace, caer sesión BGP, reiniciar un router,
  saturar una interfaz (iperf3), aislar un sitio.
- Cada router envía traps a la IP del `zt-trapd` del laboratorio (puerto 1162).

## Topología LLDP en el laboratorio (M5)
- **snmpsim:** grabaciones con tablas LLDP coherentes entre vecinos (si A ve a B por el puerto X, B ve a A
  por el puerto correspondiente), generadas por `lab/generator/` a partir de una topología YAML. Incluye
  casos de prueba: vecino desconocido (→ sugerencia de alta) y discrepancia entre fuentes (→ revisión).
- **containerlab + FRR + lldpd:** LLDP real entre contenedores.
- **CLI:** los parsers se prueban con salidas reales anonimizadas guardadas como fixtures en
  `tests/fixtures/cli/<familia>/` (p. ej. `display lldp neighbor` de VRP, `show lldp neighbors detail` de IOS-XE).
- **Traps:** el generador incluye `lldpRemTablesChange` para probar la recolección anticipada.

## Capa 3 — generador de traps
- `lab/traps/send_trap.py` (pysnmp): envía traps **v1 y v2c** definidos en YAML
  (`linkDown`, `linkUp`, `bgpBackwardTransition`, `lldpRemTablesChange`, alarmas Huawei/Cisco de ejemplo).
- Modo ráfaga para probar deduplicación y pérdida UDP.
- Casos negativos: comunidad inválida y origen desconocido (deben quedar como evento, nunca descartarse).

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
