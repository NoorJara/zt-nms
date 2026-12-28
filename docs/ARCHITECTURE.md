# Arquitectura — zt-nms

Versión 0.5 · 2026-12-24 · Estado: v0.20.0 (laboratorio aprobado; lo que depende de datos de una red real sigue pendiente, ver `ROADMAP.md`). El documento se redactó en M0–M15 y se actualizó por secciones; las funciones posteriores (consola SAFE, interfaz bilingüe, importación desde otros sistemas, asistente operacional) están descritas en `DECISIONS.md` y en el manual.

## 1. Objetivo y alcance

zt-nms es una plataforma de monitoreo de red multi-vendor **sin templates**: cubre nodos, sitios, enlaces de datos y MPLS. El
operador agrega un nodo, el sistema lo identifica (fingerprint), descubre **todo** lo que expone según su vendor profile y presenta
un catálogo completo de métricas para elegir qué recolectar — individualmente, por grupo o con políticas masivas. De lo recolectado
genera la topología. IA, RAG y ML son módulos opcionales que se suman al núcleo, no parte de él.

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
  modules/datasources/  fuentes externas configurables desde la web; cliente Neo4j de solo lectura, caché, sync (ADR-045)
  api/         FastAPI: rutas REST + vistas HTMX
               endpoints de self-health, selección masiva, perfiles de monitoreo
               vista de sitio con overlay de transporte
  ai/          (opcional) embeddings, RAG, anomalías — se activa con ZTNMS_AI_ENABLED
  modules/discovery/legacy_*  importadores Zabbix/PRTG por API → tablas `legacy_*` (M14, ADR-082)
```

Regla de dependencias: `core` ← `mibdb`, `snmp` ← `discovery`, `poller`, `trapd` ← `alerting`,
`topology`, `datasources` ← `api`, `ai`. Ningún módulo importa `api`. `ai` solo lee datos, nunca es
requisito. `datasources` es opcional: si no hay fuente configurada, la capa TX simplemente no aparece.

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
- Por POP/sitio: "Todos los nodos del POP ZZ901 → CPU + RAM + interfaces + ópticas".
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
- Alertas: una sola, la de recolección vencida o detenida, decidida igual que la pantalla y la API (ADR-093); lo demás son eventos.

### 6.7 IA (opcional)
| Tabla | Campos clave |
|---|---|
| `doc_chunk` | id, source (mib/runbook/event_summary), ref, text, embedding VECTOR(n), created_at |

## 7. Fuentes de datos externas — capa de transporte (Neo4j, solo lectura)

> **Reescrito el 2026-11-26 según ADR-045 (M12) y ADR-047.** El diseño original de esta sección (módulo `transport`, variables
> `ZTNMS_NEO4J_*`, etiquetas `Site`/`TxEquipment`, tabla `tx_route_cache`, Redis) **ya no existe**. La decisión vigente y sus
> detalles están en `DECISIONS.md` (ADR-045); aquí solo el contrato resumido.

### 7.1 Contexto
La red de transporte (microondas, fibra, DWDM) vive en un grafo Neo4j externo con sus propios lugares, hosts, puertos, radios,
enlaces y servicios. zt-nms **no escribe** en él: solo lo consulta, y lo importado nunca pisa lo descubierto (ADR-017).
Es opcional: sin fuentes, o con la fuente caída, todo lo demás funciona igual y las secciones de transporte muestran un aviso.

### 7.2 Módulo y configuración
- Módulo `datasources` (`src/ztnms/modules/datasources/`, kind `source_adapter`, solo admin; migración 0023).
- La fuente **se configura desde la web** (pestaña «Fuentes de datos») y vive en la tabla `data_source`: tipo, URI, usuario,
  secreto cifrado con Fernet, mapa de esquema (JSON), TTL de caché, intervalo de sincronización, estado. **No hay variables
  `ZTNMS_NEO4J_*`.** El secreto no se muestra, no se registra y solo se audita como `has_secret`.
- `registry.py` define el tipo de fuente (hoy `neo4j`); la capa de transporte va detrás del contrato
  `registry.TransportAdapter`, que no asume Neo4j (ADR-047).

### 7.3 Solo lectura y esquema
- Tres capas: sesiones `READ` con `execute_read`; `assert_read_only` rechaza antes de la red toda sentencia de escritura y todo
  `CALL` salvo `dbms.components`; el código de la aplicación no contiene escrituras. La única escritura del repo es
  `lab/scripts/seed_neo4j.py`, que solo acepta destinos del laboratorio.
- Las consultas se arman desde un **mapa de esquema** (etiquetas `Lugar`/`Host`/`Port`…, relaciones, propiedades, tipos de
  enlace físico/lógico); cada nombre se valida como identificador y se cita; los valores viajan como parámetros.
- Cruce: POP ↔ Lugar por **nemónico**; nodo ↔ Host por IP de gestión y, si no, por nombre.

### 7.4 Caché y degradación
Tabla `data_source_cache` (PostgreSQL): TTL por fuente para consultas en vivo y un snapshot que escribe el worker cada
`sync_interval_s`. Si la fuente no responde se sirve lo último guardado indicando su antigüedad; una fuente que acaba de fallar
no se reconsulta durante 30 s.

Cada fuente tiene una **generación** (`data_source.generation`, migración 0045) que sube al cambiar dirección, usuario o contraseña.
Toda respuesta remota se acepta solo si la generación no cambió desde que se pidió (volver a la dirección anterior no la restaura).
La fila se bloquea en exclusiva **después** de tener las respuestas remotas y solo para las escrituras locales.

### 7.5 API y vistas
```
GET /api/v1/pops/{nemonico}/transport    # equipos, enlaces y camino hacia otro sitio
GET /api/v1/nodes/{id}/graph             # Host cruzado, vecinos, radios, servicios con su ruta
GET /api/v1/datasources/health           # 503 solo si una fuente activa no responde
```
Vistas: «Transporte (grafo externo)» en la ficha del POP y «En el grafo externo» en el detalle del nodo (cargan por HTMX).

### 7.6 Estado
Verificado **solo contra el grafo ficticio** `zt-lab-neo4j`. El grafo real está bloqueado por datos del usuario. El impacto combinado IP + transporte (M13) sigue pendiente de datos reales; hoy el impacto de un nodo
usa los enlaces LLDP activos (`core/impact.py`).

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

> **Reglas del operador (ADR-084):** tras registrar un trap vigilado, `alerting/trap_engine` aplica las reglas activas
> (`trap_rule`/`trap_rule_hit`) y abre o actualiza alarmas en `alert`. La lógica pura (`trap_rules`) es la misma de la vista previa.

- UDP 162 (en el laboratorio 1162). v2c y v3 (usuarios v3 configurados en BD).
- Decodifica `snmpTrapOID` y varbinds con `mibdb` → nombre legible + valores con enums.
- Vincula al nodo por IP origen o por `snmpTrapAddress`. Trap de nodo desconocido → evento `unknown_source`.
- Autorización por nodo (ADR-112): la community debe ser la del perfil que aplica a ese nodo (nodo → rol → sitio → por
  defecto) y el perfil estar marcado «para traps»; se lee en cada trap, sin caché.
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

## 11. Correlación de ruta end-to-end (M13, parcial)
> Hecho contra fixtures: OSPF de área única e interárea y trazado de LSP desde una captura de LFIB (`topology/ospf.py`, `topology/lsp.py`, ADR-082). BGP/VRF y el cruce con transporte real **no están construidos** (bloqueados por datos; la lista de pendientes de datos reales). Lo de abajo es el objetivo.
Combina dos fuentes:
- **MPLS-LSR-MIB (local):** trazar LSP hop-by-hop (in-label → out-label → next-hop) para la ruta IP.
- **Neo4j (externo):** ruta de transporte entre los sitios que participan del LSP.
- Vista de servicio: dado un VRF o pseudowire, mostrar todos los nodos IP Y los hops de transporte.
- Análisis de impacto combinado: corte de grafo IP (networkx) + corte de grafo TX (Cypher) para
  determinar sitios aislados considerando redundancia en ambas capas.

## 12. Importadores Zabbix/PRTG (M14, implementado sin prueba real)
No existe un módulo `importers/`: vive en `modules/discovery/legacy_*` (ADR-082). Lee por API en vivo Zabbix (`host.get`, `item.get`, token Bearer) y PRTG (`table.json`, `apitoken`), normaliza en tablas `legacy_*` (migración 0037), propone equivalencia por OID y activa con auditoría («modo migración», `/m/discovery/legacy`, solo admin). El token no se guarda. Los triggers de Zabbix se muestran como referencia, no se traducen. Falta la prueba con ~100 hosts reales (la lista de pendientes de datos reales).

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

**Un solo worker por instalación (decisión aceptada, 0.22.0; hallazgo A4-02).** Las etapas activas de discovery y de las
tareas de fondo no tienen propietario ni generación por etapa: si dos workers corrieran a la vez podrían repetir una etapa. La
topología soportada tiene un único `zt-worker`, y Compose detiene el anterior antes de crear el nuevo. **No se admiten varios
workers** hasta que se agregue propietario o generación por etapa; reabrir esta decisión si algún día se necesitan.

Neo4j **no** es parte del docker-compose de zt-nms — es un servicio externo preexistente.
Se configura desde la web (pestaña «Fuentes de datos», §7). Si no hay fuente, zt-nms funciona sin la capa TX.

### 13.2 Portabilidad Docker
El proyecto es 100% Docker Compose. Para mover a otra máquina:
```bash
git clone <repo> zt-nms && cd zt-nms
cp .env.example .env   # ajustar IPs, credenciales, la fuente Neo4j se configura después desde la web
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
- Ninguna contraseña de equipo se envía sin identidad verificada (SSH: clave aceptada) o, donde no se puede verificar
  antes (Telnet y consola SAFE), sin autorización explícita y auditada para ese nodo y destino (ADR-111).
- Postgres sin puerto expuesto fuera del host salvo configuración explícita.

## 15. Decisiones abiertas
- Modelo de embeddings para RAG y dónde corre (GPU local / Ollama externo / API).
- Formato de exportación de topología (GraphML, GeoJSON) para integración con herramientas externas.
- Esquema exacto de Neo4j (depende de cómo esté cargado el grafo de transporte actualmente).
