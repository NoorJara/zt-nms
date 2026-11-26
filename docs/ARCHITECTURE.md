# Arquitectura — zt-nms

Versión 0.3 · 2026-11-13 · Estado: base implementada (M0–M7 ✅), M8 en curso

## 1. Objetivo y alcance

zt-nms monitorea redes de transporte y agregación multi-vendor **sin templates**: el operador agrega
un nodo, el sistema lo identifica (fingerprint), descubre **todo** lo que expone según su vendor profile
y presenta un catálogo completo de métricas para elegir qué recolectar — individualmente, por grupo
o con políticas masivas.

**Filosofía:** combinar lo mejor de tres mundos:
- **LibreNMS** → auto-discovery exhaustivo (el sistema encuentra todo lo que el equipo tiene).
- **Zabbix** → potencia y flexibilidad (métricas, alertas, correlación, escala).
- **PRTG** → simplicidad de reconocimiento (agrega IP, el sistema hace el resto, tú eliges).

**Dentro del alcance**
- Descubrimiento SNMP v2c/v3 dirigido por vendor (Cisco, Huawei, Ericsson, Raisecom, genérico MIB-II).
- **Equipos de transporte** como ciudadanos de primera clase: microondas (Ericsson MINI-LINK, Huawei RTN),
  óptico (Huawei OptiX OSN, Cisco NCS), DWDM — no solo routers y switches.
- Base de MIBs compilada propia (estándar + propietarias), sin `snmptranslate`.
- Polling programado, almacenamiento de series de tiempo, umbrales y alertas.
- Receptor de traps v2c/v3 con traducción de OIDs y vínculo al nodo.
- Topología automática (LLDP/CDP, vecindades OSPF/BGP/LDP, sesiones MPLS, enlaces de transporte).
- **Integración Neo4j**: lectura del grafo de transporte externo (equipos TX, rutas entre sitios),
  unión por nemónico/POP para superponer la capa de transporte sobre la vista de sitio.
- **Correlación de ruta end-to-end**: PE origen → transporte (desde Neo4j) → PE destino, con análisis de impacto.
- **NMS Self-Health**: el sistema se monitorea a sí mismo (poller, DB, trapd, queues).
- **Selección masiva**: por vendor, por POP/sitio, por rol, con perfiles reutilizables.
- Módulos opcionales: ML (baselines/anomalías), RAG e IA, activables por configuración.
- Importadores opcionales desde Zabbix/PRTG (futuro, ver §12).

**Fuera del alcance (por ahora)**
- Gráficos estilo dashboard general (solo gráficos puntuales de condiciones específicas).
- Agentes en servidores, monitoreo web/apps, VMware, NetFlow.
- Configuración de equipos (zt-nms es **solo lectura** sobre la red).
- Escritura en Neo4j (zt-nms solo lee el grafo de transporte).

**Supuestos de escala**
- Fase 1 (lab): 30–50 nodos simulados.
- Fase 2 (producción inicial): ~100 nodos reales.
- Diseño: hasta ~10.000 nodos con varios pollers.
- Servidor destino: modesto (8–16 vCPU, 16–32 GB RAM), posiblemente **sin internet** → instalación offline.

## 2. Vista general

```
                ┌───────────────────────── imagen zt-nms (un código, varios roles) ─────────────────────────┐
Operador ──HTTP─► api     FastAPI + UI (Jinja/HTMX)   alta de nodos, catálogo, estado, eventos, topología │
                │   │     pestaña Sistema (self-health), pestaña POPs, selección masiva                    │
                │   │     vista de sitio con capa TX (desde Neo4j)                                         │
                │   ├─► discovery (en worker)  fingerprint → walks COMPLETOS por profile → catálogo        │
                │                                                                                         │
Equipos ◄─SNMP──┤ poller  scheduler async, GetBulk, rate-limit por nodo → muestras + estado               │
  (router,      │         métricas internas → nodo virtual "zt-nms" (self-monitoring)                     │
  switch,       │                                                                                         │
  transporte)   │                                                                                         │
Equipos ──trap──► trapd   UDP 162 → decodifica con mibdb → eventos                                         │
                │ worker  alertas, topología, discovery, sync Neo4j, ML/RAG (opcional)                    │
                └──────────────┬───────────────┬───────────────────────────────────────────────────────────┘
                               ▼               ▼
              PostgreSQL 16 + TimescaleDB    Neo4j (externo, solo lectura)
              + pgvector                     grafo de transporte: equipos TX,
              (inventario, métricas,         rutas MW/FO entre sitios,
               topología IP/MPLS)            con nemónico como clave de unión
```

Un **monolito modular**: un repositorio, una imagen Docker, un rol por contenedor (`ZTNMS_ROLE`).
Los módulos se comunican por la base de datos (tablas + `LISTEN/NOTIFY` de Postgres para avisos).
Sin colas externas (no Kafka/Redis/RabbitMQ) para mantener la instalación simple. Si en el futuro
hiciera falta, la interfaz `bus` (§6) permite cambiar la implementación.

## 3. Módulos del código

```
src/ztnms/
  core/        config (env), logging, db (SQLAlchemy async), crypto (Fernet), bus (NOTIFY)
  mibdb/       compilación pysmi→JSON, carga a BD, resolución OID↔nombre, enums, índices
  snmp/        cliente async (pysnmp 7): get, getbulk, walk acotado, v2c/v3, timeouts, presupuesto
  discovery/   fingerprint, perfiles por vendor, walkers dirigidos, constructor de catálogo
  profiles/    perfiles declarativos YAML por vendor/familia (qué tablas consultar, cómo interpretar)
  poller/      scheduler, ejecución por lotes, cálculo de tasas, escritura por lotes (COPY)
               self-metrics (nodo virtual zt-nms)
  trapd/       receptor UDP, decodificación, deduplicación, eventos
  alerting/    reglas de umbral por tipo de métrica, máquina de estados, histéresis, notificaciones
  topology/    recolectores de vecindad, construcción del grafo, versionado temporal,
               correlación de ruta end-to-end, análisis de impacto
  transport/   cliente Neo4j (neo4j-driver), consultas Cypher, caché local, sync periódico
  api/         FastAPI: rutas REST + vistas HTMX
               endpoints de self-health, selección masiva, perfiles de monitoreo
               vista de sitio con overlay de transporte
  ai/          (opcional) embeddings, RAG, anomalías — se activa con ZTNMS_AI_ENABLED
  importers/   (futuro) zabbix, prtg
```

Regla de dependencias: `core` ← `mibdb`, `snmp` ← `discovery`, `poller`, `trapd` ← `alerting`,
`topology`, `transport` ← `api`, `ai`. Ningún módulo importa `api`. `ai` solo lee datos, nunca es
requisito. `transport` es opcional: si Neo4j no está configurado, la capa TX simplemente no aparece.

## 4. Flujo zero-template

### 4.1 Alta de nodo
Entrada: IP, versión SNMP + credenciales, POP/sitio (seleccionable o auto-asignado), rol
(PE, P, agregación, acceso, transporte-MW, transporte-óptico, DWDM).

### 4.2 Fingerprint (barato, 1–3 PDUs)
1. `GET sysObjectID.0, sysDescr.0, sysName.0, sysUpTime.0`.
2. `sysObjectID` → enterprise (`1.3.6.1.4.1.<n>`): 9 Cisco, 2011 Huawei, 193 Ericsson, 8886 Raisecom.
   Se busca el perfil más específico: OID exacto → prefijo de familia → enterprise → `generic`.
3. `sysDescr` refina SO/versión con regex del perfil (IOS, IOS-XE, IOS-XR, VRP, RTN, OptiX, MINI-LINK…).

### 4.3 Discovery completo por vendor profile
El perfil define **todas las tablas conocidas** para ese vendor, organizadas por categoría.
El discovery recorre CADA una con presupuesto adaptativo:

**Siempre (cualquier vendor):**
- `ifTable/ifXTable` completa (interfaces físicas, virtuales, subinterfaces, LAG, loopback)
- `ENTITY-MIB` (inventario físico: chasis, tarjetas, puertos, SFPs)
- `ENTITY-SENSOR-MIB` si existe

**Según perfil — Routers/Switches:**
- CPU/memoria/temperatura propietarias (todas las variantes conocidas del vendor)
- MPLS: LSR (in-label, out-label, next-hop), LDP sessions, TE tunnels
- L3VPN: VRF + route targets + stats
- L2VPN: pseudowires, VPLS instances
- BGP4-MIB + extensiones vendor (Huawei hwBgpPeer*, Cisco cbgp*)
- OSPF-MIB (áreas, vecinos, interface costs)
- BFD sessions
- LLDP/CDP neighbors
- QoS / traffic shaping (vendor-specific)
- ARP / MAC tables (para correlación L2-L3)
- Power supply / fans / environment sensors

> **Nota (2026-11-25):** el hito M11 (perfiles de transporte) está en pausa y **no aplica a la entrega actual**: la capa
> de transporte la entrega el grafo externo de solo lectura (M12, sección 7). Las listas siguientes describen el diseño original
> de los perfiles; solo el radio MINI-LINK TN y el DDM óptico existen hoy (ADR-044).

**Según perfil — Transporte (microondas):**
- Potencia Rx/Tx RF, SNR, BER
- Modulación adaptativa (ACM): modulación actual, modulación máxima, capacidad actual/máxima
- Estado del radioenlace, disponibilidad
- Alarmas de degradación de señal, cambio de modulación

**Según perfil — Transporte (óptico/DWDM):**
- Potencia por canal/lambda (Tx, Rx, OSNR)
- DOM/DDM por SFP/XFP/QSFP (vendor-specific + ENTITY-SENSOR-MIB)
- Amplificadores (EDFA: gain, input power, output power)
- Cross-connects, protecciones (SNCP, MSP)
- Coherent optics: pre-FEC BER, CD, PMD
- Alarmas: LOS, LOF, degradación de señal

**Según perfil — Alarmas vendor-specific:**
- Huawei: hwAlarmActive*, hwNmNorthboundEvent*
- Cisco: ciscoAlarm*, ceAlarmTable
- Ericsson: alarmas MINI-LINK
- Raisecom: alarmas específicas

**Mecanismo:**
- Sondeo de existencia: un `GETNEXT` sobre la raíz de cada tabla antes de recorrerla.
  Si no existe, se salta (no gasta presupuesto).
- Walks con `GetBulk` (max-repetitions adaptativo), una consulta concurrente por nodo.
- Presupuesto adaptativo: más PDUs para un core router (que tiene más tablas) que para un
  switch de acceso. El presupuesto se calibra por el rol del nodo.

### 4.4 Catálogo completo
El resultado se normaliza en ítems de catálogo agrupados por categoría con contadores:
`base (4)` · `interfaces (48)` · `optics (24)` · `mpls (12)` · `routing (6)` ·
`transport_radio (8)` · `transport_optical (16)` · `transport_protection (3)` ·
`inventory (32)` · `qos (8)` · `alarms (15)`.

Cada ítem trae: métrica, instancia (ej. `Gi0/0/1`), OID, tipo (gauge/counter32/counter64/enum),
unidad, intervalo sugerido y si viene **recomendado** (según el perfil y, a futuro, según el uso real
en la flota).

Filtros por defecto: interfaces `adminStatus=up`, interfaces físicas/subinterfaces relevantes,
ópticas con valores presentes.

### 4.5 Activación (individual y masiva)
**Individual:** el operador marca ítems e intervalo en el catálogo de un nodo.
**Masiva — por política:**
- Por vendor/familia: "Todos los Huawei VRP → interfaces UP + CPU + memoria + ópticas + MPLS".
- Por POP/sitio: "Todos los nodos del POP ZM982 → CPU + RAM + interfaces + ópticas".
- Por rol: "Todos los PE → MPLS completo + BGP + ópticas". "Todos los acceso → interfaces + CPU".
- Perfil de monitoreo reutilizable: guardar una selección como "estándar PE" y aplicarlo con un clic.
Las políticas se almacenan en BD y se re-aplican en cada re-discovery.

### 4.6 Re-discovery
Periódico (configurable, defecto 24h) y bajo demanda (botón en UI y API).
Detecta: interfaces nuevas, desaparecidas o renumeradas (por `ifName` + `ifAlias`), módulos ópticos
insertados/extraídos, VRFs nuevas, peers BGP nuevos.
Aplica automáticamente las políticas masivas a lo recién descubierto.
Genera evento `discovery_change` con diff detallado.

## 5. Perfiles de vendor (reemplazan a los templates)
Un perfil **no** es un template: no dice qué monitorear, dice **cómo entender** al equipo.
Archivo YAML declarativo por familia, versionado en git, sin código:

```yaml
id: huawei-vrp
match:
  enterprise: 2011
  sysdescr_regex: "VRP"
discover:
  # --- Base ---
  - table: HUAWEI-ENTITY-EXTENT-MIB::hwEntityStateTable
    category: base
    metrics: [hwEntityCpuUsage, hwEntityMemUsage, hwEntityTemperature]
    instance_from: ENTITY-MIB::entPhysicalName
  # --- Ópticas ---
  - table: HUAWEI-ENTITY-EXTENT-MIB::hwOpticalModuleInfoTable
    category: optics
    metrics: [hwEntityOpticalRxPower, hwEntityOpticalTxPower]
  # --- MPLS ---
  - table: MPLS-LSR-STD-MIB::mplsInSegmentTable
    category: mpls
    metrics: [mplsInSegmentNPop, mplsInSegmentRowStatus]
  - table: HUAWEI-MPLS-EXTEND-MIB::hwMplsLspTable
    category: mpls
    metrics: [hwMplsLspName, hwMplsLspStatus, hwMplsLspInLabel, hwMplsLspOutLabel]
  # --- BGP ---
  - table: HUAWEI-BGP-VPN-MIB::hwBgpPeerTable
    category: routing
    metrics: [hwBgpPeerState, hwBgpPeerFsmEstablishedTime]
  # --- Alarmas ---
  - table: HUAWEI-ALARM-MIB::hwAlarmActiveTable
    category: alarms
    metrics: [hwAlarmActiveSeverity, hwAlarmActiveInfo]
recommend: [hwEntityCpuUsage, hwEntityMemUsage, hwEntityOpticalRxPower, hwEntityOpticalTxPower]
```

Perfiles de transporte siguen la misma estructura:
```yaml
id: ericsson-minilink
match:
  enterprise: 193
  sysdescr_regex: "MINI-LINK"
discover:
  - table: ERICSSON-MINILINK-MIB::radioLinkTable
    category: transport_radio
    metrics: [radioTxPower, radioRxLevel, radioModulation, radioBER, radioCapacity]
  - table: ERICSSON-MINILINK-MIB::radioACMTable
    category: transport_radio
    metrics: [acmCurrentModulation, acmMaxModulation, acmCurrentCapacity]
recommend: [radioRxLevel, radioTxPower, radioBER]
```

Los nombres de tablas y objetos del ejemplo son ilustrativos: cada perfil real se valida contra la MIB
compilada y contra un walk (real o de laboratorio) antes de marcarlo como estable.

## 6. Modelo de datos (PostgreSQL)

Principios para que la IA/ML pueda alimentarse del histórico:
- **Eventos append-only**: nunca se actualizan ni se borran (salvo retención).
- **Topología y configuración versionadas** con `valid_from/valid_to`.
- **IDs estables** entre métricas, eventos y nodos.
- **Etiquetas humanas** (ack, causa raíz, falso positivo) como datos de primera clase.

### 6.1 Inventario y catálogo
| Tabla | Campos clave |
|---|---|
| `site` | id, name, nemonico, tipo, direccion, comuna, region, lat, lon, attrs JSONB |
| `node` | id, site_id, mgmt_ip, sys_name, sys_object_id, vendor, model, os, os_version, role, profile_id, credential_id, status, created_at, last_discovery_at, attrs JSONB |
| `snmp_credential` | id, name, version, secret_enc (bytea, Fernet), created_at |
| `node_component` | id, node_id, kind (interface/optic/cpu/sensor/lsp/pw/bgp_peer/radio_link/optical_channel…), key (ej. ifName), index (OID index actual), name, attrs JSONB, valid_from, valid_to |
| `catalog_item` | id, node_id, component_id, metric_key, oid, value_type, unit, category, recommended, suggested_interval_s, discovered_at, attrs JSONB |
| `monitored_item` | id, catalog_item_id, interval_s, enabled, created_by, created_at, thresholds_override JSONB |
| `monitoring_policy` | id, name, scope_type (vendor/profile/site/role/all), scope_value, categories JSONB, metrics JSONB, interval_s, created_by, created_at |
| `monitoring_profile` | id, name, description, selections JSONB, created_by, created_at |

### 6.2 MIBs
| Tabla | Campos clave |
|---|---|
| `mib_module` | id, name, source_file, vendor, compiled_at, revision |
| `mib_object` | oid (PK, texto), module_id, name, syntax, value_type, access, units, description, enum_values JSONB, index_cols JSONB, parent_table |
| `mib_notification` | oid, module_id, name, objects JSONB, description |

Búsqueda de OID con índice `text_pattern_ops` y resolución por **prefijo más largo** (para instancias).

### 6.3 Series de tiempo (TimescaleDB)
| Tabla | Campos clave |
|---|---|
| `sample` (hypertable) | time, item_id, value DOUBLE — compresión a partir de 7 días |
| `sample_status` (hypertable) | time, item_id, value_text — para enums/estados que cambian poco (solo se escribe al cambiar) |
| `sample_1h` (continuous aggregate) | bucket, item_id, avg, min, max, p95 |

Contadores: el poller guarda la **tasa** (por segundo) con manejo de wrap 32/64 bits y reinicio
(`sysUpTime` menor al anterior = descartar muestra). Retención configurable (por defecto: crudo 30 días,
1 h por 1 año).

### 6.4 Eventos, alertas y etiquetas
| Tabla | Campos clave |
|---|---|
| `event` (hypertable, append-only) | time, id, node_id, component_id, source (trap/poll/threshold/discovery/system), severity, type, oid, message, payload JSONB, dedup_key |
| `alert` | id, rule_id, item_id/node_id, state (ok/warning/critical/unknown), opened_at, closed_at, last_event_id |
| `alert_rule` | id, metric_key/category, condition, warning, critical, hysteresis, for_s, scope JSONB |
| `label` | id, target_type (event/alert), target_id, kind (ack/root_cause/false_positive/note), value, author, created_at |

Las reglas de alerta se definen **por tipo de métrica**, no por equipo (ej. "CPU > 85% por 5 min"),
con excepciones por nodo en `thresholds_override`.

### 6.5 Topología IP/MPLS (local)
| Tabla | Campos clave |
|---|---|
| `link` | id, a_node_id, a_component_id, b_node_id, b_component_id, kind (physical/lldp/cdp/ospf/bgp/ldp/pw/transport_mw/transport_optical), source, confidence, attrs JSONB, valid_from, valid_to |

El grafo IP/MPLS se arma en memoria (networkx) desde los `link` vigentes.

### 6.6 NMS Self-Health
| Tabla | Campos clave |
|---|---|
| `system_metric` | time (hypertable), component (poller/trapd/db/worker), metric_key, value DOUBLE |

El poller, trapd y worker publican sus métricas internas cada ciclo. Se expone en:
- UI: pestaña «Sistema» con semáforos y sparklines.
- API: `GET /api/v1/system/health` (JSON, consumible por monitoreo externo).
- Alertas: reglas internas (poller_lag > 2 ciclos, db_connections > 80%, etc.).

### 6.7 IA (opcional)
| Tabla | Campos clave |
|---|---|
| `doc_chunk` | id, source (mib/runbook/event_summary), ref, text, embedding VECTOR(n), created_at |

## 7. Integración Neo4j — Capa de transporte externa

> **Actualizado por M12 (ADR-045, 2026-11-14):** este diseño original se reemplazó. La integración vive en el módulo `datasources` (no `transport`): la
> fuente se configura desde la web (tabla `data_source`, secreto Fernet) y **no** con `ZTNMS_NEO4J_*`; el esquema del grafo es un mapa configurable
> (etiquetas `Lugar`/`Host`/`Port`…, no `Site`/`TxEquipment`); la caché es la tabla `data_source_cache` (no `tx_route_cache` ni Redis); la API es
> `/api/v1/pops/{nemonico}/transport`, `/api/v1/nodes/{id}/graph` y `/api/v1/datasources/health`. Lo de abajo se conserva como contexto histórico.


### 7.1 Contexto y modelo
Neo4j contiene el grafo de la **red de transporte** (equipos TX), que viene de otra red o base de datos.
Este grafo tiene sus propios sitios, equipos (MINI-LINK, OptiX, DWDM), enlaces (MW, FO) y rutas.
zt-nms **no escribe** en Neo4j — solo lo consulta.

**Modelo esperado en Neo4j:**
```
(:Site {nemonico: "FS792", name: "...", lat, lon})
  -[:HAS_EQUIPMENT]->
(:TxEquipment {type: "MINI-LINK-6351", vendor: "Ericsson", ip: "10.x.x.x"})
  -[:TX_LINK {type: "MW", capacity_mbps: 400, frequency_ghz: 18}]->
(:TxEquipment {type: "OptiX-OSN-3500", vendor: "Huawei"})
  -[:INSTALLED_AT]->
(:Site {nemonico: "ZM431"})
```

La **clave de unión** entre zt-nms y Neo4j es el **nemónico del sitio/POP**.
Cuando ambos sistemas comparten el mismo nemónico para un sitio, zt-nms puede superponer
la capa de transporte sobre la vista IP/datos de ese sitio.

### 7.2 Flujo de consulta

Cuando el operador consulta el sitio **FS792** en zt-nms:

```
1. PostgreSQL (local):
   SELECT nodos, métricas, alertas, topología IP
   WHERE site.nemonico = 'FS792'
   → Router PE 10.1.1.1 (Huawei NE8000), Switch 10.1.1.2 (Raisecom)
   → Interfaces, CPU, MPLS, ópticas DDM, alertas activas

2. Neo4j (externo, si está configurado):
   MATCH (s:Site {nemonico: 'FS792'})-[:HAS_EQUIPMENT]->(eq)
   OPTIONAL MATCH (eq)-[link:TX_LINK]-(eq2)-[:INSTALLED_AT]->(s2:Site)
   RETURN eq, link, eq2, s2
   → MINI-LINK-6351 ──[MW 18GHz, 400Mbps]──> OptiX-OSN ──[FO λ1]──> NOC
   → Estado de cada hop: potencia, modulación, alarmas TX

3. Vista unificada en UI:
   ┌─────────────────────────────────────────────────────────┐
   │ POP: FS792                                              │
   │ ─────────────────────────────────────────────────────── │
   │ 📡 Capa IP/Datos (zt-nms):                             │
   │   PE: NE8000 (10.1.1.1) — CPU 45%, 3 alertas          │
   │   SW: Raisecom (10.1.1.2) — OK                         │
   │   MPLS: 12 LSPs activos, 2 VRFs                        │
   │ ─────────────────────────────────────────────────────── │
   │ 🔗 Capa Transporte (Neo4j):                            │
   │   FS792 ──[MW: MINI-LINK-6351]──> ZM431                │
   │     └─ Rx: -42 dBm, mod: 256QAM, BER: 1e-9           │
   │   ZM431 ──[FO: OptiX-OSN]──> TA226                    │
   │     └─ λ1: -8.2 dBm, λ2: -7.9 dBm                    │
   │   TA226 ──[FO]──> NOC-CENTRAL                          │
   └─────────────────────────────────────────────────────────┘
```

### 7.3 Arquitectura técnica

```
src/ztnms/transport/
  __init__.py
  client.py        # Neo4jClient: conexión, reconexión, pool de sesiones (neo4j-driver async)
  queries.py       # Consultas Cypher parametrizadas (solo lectura)
  cache.py         # Caché local en Redis o memoria con TTL (evitar query por cada request)
  models.py        # Dataclasses: TxEquipment, TxLink, TxRoute (no SQLAlchemy, son datos externos)
  sync.py          # Worker periódico: sincroniza snapshot de rutas TX → tabla local tx_route_cache
```

**Conexión:**
- Variable de entorno: `ZTNMS_NEO4J_URI=bolt://neo4j-host:7687`
- Credenciales cifradas igual que SNMP (Fernet): `ZTNMS_NEO4J_SECRET_ENC`
- Si `ZTNMS_NEO4J_URI` no está configurado, el módulo `transport` no se carga y la UI no muestra
  la capa TX. Todo lo demás funciona igual (graceful degradation).

**Caché y rendimiento:**
- Las rutas TX cambian poco (la topología de transporte es estable). Se cachean con TTL configurable
  (defecto: 5 min para queries online, 1h para el snapshot completo).
- El worker `sync` hace un snapshot periódico (configurable, defecto 6h) de todas las rutas y lo
  guarda en una tabla local `tx_route_cache` para consultas offline o si Neo4j no está disponible.
- La UI consulta primero la caché; si miss, va a Neo4j en tiempo real.

**Tabla local de caché:**
| Tabla | Campos clave |
|---|---|
| `tx_route_cache` | id, site_nemonico, route_json JSONB (equipos, enlaces, hops), fetched_at, ttl_s |

### 7.4 API

```
GET /api/v1/sites/{nemonico}/transport
→ {
    "nemonico": "FS792",
    "source": "neo4j",          // o "cache" si viene del snapshot
    "fetched_at": "2026-11-13T15:00:00Z",
    "routes": [
      {
        "hops": [
          {"site": "FS792", "equipment": "MINI-LINK-6351", "vendor": "Ericsson", "type": "MW"},
          {"link": {"type": "MW", "capacity_mbps": 400, "frequency_ghz": 18}},
          {"site": "ZM431", "equipment": "OptiX-OSN-3500", "vendor": "Huawei", "type": "FO"},
          {"link": {"type": "FO", "lambdas": 2}},
          {"site": "TA226"},
          {"link": {"type": "FO"}},
          {"site": "NOC-CENTRAL"}
        ],
        "status": "ok"   // o "degraded" si algún hop tiene alarma
      }
    ]
  }

GET /api/v1/sites/{nemonico}
→ incluye sección "transport" automáticamente si Neo4j está configurado
```

### 7.5 Análisis de impacto combinado
Con ambas fuentes (PostgreSQL para IP/MPLS + Neo4j para TX), el análisis de impacto responde:
- "Si cae el enlace MW entre FS792 y ZM431, ¿qué PEs quedan sin conectividad?"
  → Neo4j da la ruta TX, zt-nms da los PEs en esos sitios → calcula aislamiento.
- "¿Tiene FS792 ruta de backup de transporte?"
  → Neo4j: `MATCH paths = allShortestPaths((a:Site)-[*]-(b:Site)) WHERE a.nemonico='FS792' AND b.nemonico='NOC-CENTRAL'`
  → Si hay >1 path, hay redundancia TX.

### 7.6 Neo4j es opcional
Si no hay Neo4j en el entorno:
- Toda la funcionalidad de zt-nms funciona igual (IP, MPLS, alertas, topología LLDP).
- La sección "Capa Transporte" no aparece en la UI.
- Las rutas TX se pueden registrar manualmente en el futuro (tabla `link` con kind `transport_*`)
  si se descubren equipos TX directamente por SNMP (M11).

## 8. Poller

- Scheduler async: agrupa `monitored_item` por (nodo, intervalo) → un "job" por nodo e intervalo.
- Un job hace **un GetBulk/GET por lote de OIDs** (máx. 20–40 varbinds por PDU, configurable).
- Límites: `ZTNMS_POLLER_MAX_INFLIGHT` (global, defecto 500), 1–2 consultas simultáneas por nodo,
  timeout + reintentos con backoff, nodo marcado `unreachable` tras N fallos (deja de saturar).
- Distribución en el tiempo (jitter) para no disparar todo al segundo 0.
- Escritura por lotes con `COPY` cada 1–2 s.
- Escalado horizontal: varios contenedores `poller` con particionado por `node_id % N` (`ZTNMS_POLLER_SHARD`).
- **Self-metrics:** el poller publica a `system_metric` cada ciclo:
  ciclos/min, tiempo promedio por nodo, nodos en cola, nodos con timeout, nodos unreachable.

## 9. Receptor de traps

- UDP 162 (en el laboratorio 1162). v2c y v3 (usuarios v3 configurados en BD).
- Decodifica `snmpTrapOID` y varbinds con `mibdb` → nombre legible + valores con enums.
- Vincula al nodo por IP origen o por `snmpTrapAddress`. Trap de nodo desconocido → evento `unknown_source`.
- Deduplicación por `dedup_key` en ventana corta (tormentas de traps).
- Traps conocidos (`linkDown/linkUp`, BGP `backwardTransition`, alarmas Huawei/Cisco) actualizan estado
  del componente además de generar evento.
- **Self-metrics:** traps/min, traps sin correlacionar, traps deduplicados, buffer UDP.

## 10. API y UI
- FastAPI, rutas REST bajo `/api/v1` (todo lo que hace la UI es consumible por API).
- UI server-side (Jinja2 + HTMX + Alpine.js):
  * Alta de nodo, catálogo completo con checkboxes por categoría, intervalos.
  * **Selección masiva:** políticas por vendor/POP/rol, perfiles de monitoreo reutilizables.
  * Estado de nodos, eventos, alertas.
  * **Pestaña POPs:** gestión de sitios con nemónico, tipo, dirección, comuna.
  * **Vista de sitio unificada:** capa IP/datos (PostgreSQL) + capa transporte (Neo4j) en una misma página.
  * Topología (Cytoscape.js) con enlaces de transporte diferenciados.
  * **Pestaña Sistema (NMS Health):** semáforos + sparklines de poller, DB, trapd, queues.
  * Validador de nodos con introspección SNMP visual.
  * Importación masiva Excel con mapeo de columnas y progreso.
  * Paginación para listas grandes.
  * Sin build de frontend.
- Autenticación local (usuarios + roles admin/operador/lectura). LDAP como mejora futura.

## 11. Correlación de ruta end-to-end (futuro, M12)
Combina dos fuentes:
- **MPLS-LSR-MIB (local):** trazar LSP hop-by-hop (in-label → out-label → next-hop) para la ruta IP.
- **Neo4j (externo):** ruta de transporte entre los sitios que participan del LSP.
- Vista de servicio: dado un VRF o pseudowire, mostrar todos los nodos IP Y los hops de transporte.
- Análisis de impacto combinado: corte de grafo IP (networkx) + corte de grafo TX (Cypher) para
  determinar sitios aislados considerando redundancia en ambas capas.

## 12. Importadores Zabbix/PRTG (futuro)
Módulo `importers/` que lee hosts, ítems SNMP, umbrales e intervalos desde la API de Zabbix
(`host.get`, `item.get`, `trigger.get`) o PRTG (API v1 `sensortree` + v2), los normaliza en tablas
`legacy_*` y alimenta las recomendaciones del catálogo. No es necesario para el MVP.

## 13. Despliegue

### 13.1 Contenedores (docker-compose)
| Servicio | Imagen | Notas |
|---|---|---|
| `zt-db` | `timescale/timescaledb-ha:pg16` (incluye pgvector) | volumen `zt-nms_pgdata` |
| `zt-migrate` | `zt-nms:<ver>` rol `migrate` | corre Alembic y termina |
| `zt-api` | `zt-nms:<ver>` rol `api` | puerto web (defecto 8480) |
| `zt-poller` | `zt-nms:<ver>` rol `poller` | escalable, self-metrics |
| `zt-trapd` | `zt-nms:<ver>` rol `trapd` | UDP 162, self-metrics |
| `zt-worker` | `zt-nms:<ver>` rol `worker` | alertas, topología, discovery, sync Neo4j, IA |

Neo4j **no** es parte del docker-compose de zt-nms — es un servicio externo preexistente.
Se configura con `ZTNMS_NEO4J_URI`. Si no está, zt-nms funciona sin la capa TX.

### 13.2 Portabilidad Docker
El proyecto es 100% Docker Compose. Para mover a otra máquina:
```bash
git clone <repo> zt-nms && cd zt-nms
cp .env.example .env   # ajustar IPs, credenciales, opcionalmente NEO4J_URI
make up                 # levanta todo
```
Sin dependencias del host más allá de Docker y docker-compose. Para producción:
separar BD en host/volumen rápido (SSD/NVMe), escalar pollers si >500 nodos.

### 13.3 Instalación offline
`make bundle` genera `zt-nms-<ver>-offline.tar.gz` con: imágenes (`docker save`), `docker-compose.yml`,
`.env.example`, `install.sh`, perfiles y MIBs compiladas. En el servidor destino: `install.sh` hace
`docker load` + `docker compose up -d`. Actualizar = nuevo bundle; las migraciones corren solas.

### 13.4 Dimensionamiento orientativo
| Nodos | vCPU | RAM | Disco (30 d crudo) | Pollers |
|---|---|---|---|---|
| ≤ 100 | 2–4 | 4–8 GB | 50 GB | 1 |
| ≤ 500 | 4 | 8 GB | 100 GB | 1 |
| ≤ 2.000 | 8 | 16 GB | 300 GB | 2 |
| ≤ 10.000 | 16 | 32 GB | 1 TB | 2–4 |

## 14. Seguridad
- zt-nms es **solo lectura**: no implementa `SET` ni comandos de configuración.
  Neo4j también es solo lectura (no se escribe desde zt-nms).
- Credenciales cifradas (Fernet), clave solo en entorno. Logs sin secretos.
- Postgres sin puerto expuesto fuera del host salvo configuración explícita.

## 15. Decisiones abiertas
- Modelo de embeddings para RAG y dónde corre (GPU local / Ollama externo / API).
- Formato de exportación de topología (GraphML, GeoJSON) para integración con herramientas externas.
- Esquema exacto de Neo4j (depende de cómo esté cargado el grafo de transporte actualmente).
