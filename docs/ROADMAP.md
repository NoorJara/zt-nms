# Roadmap — zt-nms

Regla: un hito a la vez. Un hito se cierra solo cuando cumple **todos** sus criterios y `make test` pasa.
Estado: ⬜ pendiente · 🟨 en curso · ✅ terminado

> **Nota de numeración:** Claude Code mantiene su propia secuencia interna de milestones (con sub-commits).
> Este roadmap es la referencia canónica del alcance; la implementación puede agrupar o dividir hitos.

| Hito | Nombre | Estado |
|---|---|---|
| M0 | Esqueleto del repo y laboratorio mínimo | ✅ |
| M1 | Cliente SNMP + fingerprint | ✅ |
| M2 | Base de MIBs compilada | ✅ |
| M3 | Discovery dirigido + catálogo | ✅ |
| M4 | Poller + series de tiempo | ✅ |
| M5 | Alertas + receptor de traps | ✅ |
| M6 | UI de operación | ✅ |
| M7 | Topología + laboratorio completo + empaquetado offline | ✅ |
| M8 | Modelo POP/Sitio + importación masiva Excel | ✅ 2026-11-13 |
| M9 | NMS Self-Health + métricas internas del sistema | ✅ 2026-11-14 (v0.10.0, ADR-042) |
| M10 | Discovery completo por vendor profile + selección masiva | ✅ 2026-11-14 (ADR-043; sin bundle/instalación/actualización, diferidos) |
| M11 | Perfiles de transporte (óptico, microondas, DWDM) | 🟨 Radio MINI-LINK TN, DDM y enlace de transporte, ADR-044 |
| M12 | Fuentes de datos externas + integración Neo4j (solo lectura) | ✅ Implementación verificada en laboratorio, ADR-045; validación real pendiente |
| M13 | Correlación de ruta end-to-end + impacto (IP + TX combinado) | ⬜ |
| M14 | Importadores Zabbix/PRTG + migración | ⬜ |
| M15 | IA/ML (anomalías, RAG, agente) | ⬜ |
| M16 | Optimización de escala (1.000+ nodos) | ⬜ |
| — | **Cierre de V1** (`docs/CIERRE-V1.md`): matriz de estado, datos reales necesarios y piezas previas al bundle final | 🟨 preparado 2026-11-18 |
| M17 | Detección continua de loops L2 (correlación de traps y SNMP) | ⬜ (posterior; fuera del alcance de la interfaz «Elegir qué monitorear») |

### Entrega instalable y evolución funcional

- **Entrega instalable de la base:** alcance de V1 y puertas operativas en
  [CIERRE-V1.md](CIERRE-V1.md). El bundle se genera para un candidato definido,
  junto con sus pruebas de instalación, actualización y recuperación.
- **Evolución:** M11 sigue parcial. M12 cumple el criterio original con el
  grafo de laboratorio. La siguiente validación de M12 requiere permisos de
  solo lectura, esquema real y tamaño, para comprobar el mapeo y medir los
  caminos. M13 tiene componentes reutilizables (estado e impacto LLDP local,
  caminos del grafo externo por separado), falta la correlación IP/MPLS+TX.
  M14 carece de importadores Zabbix/PRTG. La importación de inventario general
  no cubre conversión de ítems ni umbrales. M15 tiene módulos reservados e
  infraestructura de datos, faltan inferencia, anomalías y RAG operativo.
  M16 ya tiene pool, escritura agrupada, retención/compresión y sharding
  configurable; faltan las mediciones de 1.000 nodos durante 24 h y la guía
  basada en ellas.
- **M7b** es una adenda de alcance, no un cambio de numeración. ADR-036
  separó alertas, eventos y traps v2c del antiguo M9 funcional. En este
  roadmap esas capacidades se registran en M5 y el empaquetado queda en M7.
  El auto-monitoreo pasó a M9 (ADR-042). Canales adicionales, ventanas,
  disponibilidad y traps v1/v3 quedan como decisiones de V1 en CIERRE-V1.
  Se conservan las referencias históricas de ADR-036 y ADR-040.
- **Decisiones abiertas:** candidato instalable de la base frente a
  V1 operativa, alcance de M7b para esa V1, versiones de traps de la red,
  alcance óptico/protección y origen de actualización. El benchmark M6 y
  la validación de código de M11/M12 pueden avanzar de forma independiente.

---

## Consolidación de recorridos de operación

- ✅ Credenciales centralizadas y asignación masiva con alcance, vista previa y reintento por nodo (ADR-071 y ADR-072).
- ✅ En «Actualizar nodos existentes», guardar inventario deja el redescubrimiento como acción explícita. El resultado distingue si se encoló (ADR-073).
- ✅ Mostrar el paso actual y la siguiente acción en **Importar → Descubrir → Elegir qué monitorear → Verificar muestras** (ADR-074).
- ✅ Distinguir «Cómo recolectar» y «Qué monitorear» en el menú Monitoreo. Usar «Sitio» para el alcance en esas pantallas (ADR-075).
- ✅ Usar «Sitio» para el sitio asociado al nodo en el alta, la ficha, importación, credenciales y textos de herencia. Se conservan los formatos y valores de compatibilidad.
- ⬜ Revisar pantallas pequeñas e indicadores por nodo en esos recorridos.
- ⬜ Medir importación y asignación en lotes del orden de 500 nodos y verificar el retorno a operaciones largas.
- ⬜ Definir el alcance de M7b y la versión de entrega. La matriz de datos reales, instalación y respaldos está en [CIERRE-V1.md](CIERRE-V1.md).

## M0 — Esqueleto del repo y laboratorio mínimo ✅
- Estructura `src/ztnms/` según ARCHITECTURE §3, `pyproject.toml` (uv), `ruff`, `mypy`, `pytest`, `Makefile`.
- `docker-compose.yml` con `zt-db` (TimescaleDB + pgvector) y Alembic inicializado.
- `.env.example` completo. `docs/DECISIONS.md` con ADR-001 (stack) y ADR-002 (BD única Postgres).
- Laboratorio mínimo: contenedor snmpsim con nodos simulados (Huawei VRP, Cisco, genérico).

## M1 — Cliente SNMP + fingerprint ✅
- `snmp/`: get, getbulk, walk acotado, v2c y v3, timeouts y reintentos.
- `discovery/fingerprint.py`: sysObjectID/sysDescr → vendor, familia, SO, versión, perfil.
- Benchmark de librería SNMP → pysnmp 7 seleccionada.

## M2 — Base de MIBs compilada ✅
- Pipeline pysmi → JSON → tablas `mib_module/mib_object/mib_notification`.
- Set inicial: MIB-II, IF-MIB, ENTITY-MIB, ENTITY-SENSOR-MIB, IP-MIB, BGP4-MIB, OSPF-MIB, MPLS-*-STD-MIB,
  LLDP-MIB, SNMPv2-MIB + vendor-specific.
- Resolución OID↔nombre por prefijo más largo, enums, índices de tabla.

## M3 — Discovery dirigido + catálogo ✅
- Perfiles YAML: `generic`, `cisco-ios`, `cisco-iosxr`, `huawei-vrp`, `raisecom`, `ericsson`.
- Walks dirigidos con sondeo de existencia y presupuesto.
- API: `POST /api/v1/nodes` (alta + discovery), `GET /api/v1/nodes/{id}/catalog`.

## M4 — Poller + series de tiempo ✅
- Scheduler async, lotes, tasas de contadores con wrap/reinicio, escritura por COPY, hypertables.
- `POST /api/v1/monitored-items` (activar ítems del catálogo).

## M5 — Alertas + receptor de traps ✅
- Reglas por tipo de métrica, estados con histéresis, eventos append-only, etiquetas.
- `trapd` v2c/v3, decodificación con mibdb, deduplicación, vínculo a nodo.

## M6 — UI de operación ✅
- Alta de nodo, catálogo con checkboxes e intervalos, estado de nodos, eventos y alertas, autenticación.
- Validador de nodos con introspección SNMP visual.

## M7 — Topología + laboratorio completo + empaquetado ✅
- snmpsim (11 nodos: Huawei NE8000/ATN, Cisco ASR920/NCS, Raisecom, Ericsson, genéricos) +
  zt-lab-cli (LLDP/CLI por SSH/Telnet).
- Recolectores LLDP, tabla `link` versionada, vista topología con panel lateral.
- `make bundle` (instalación offline) + guía de dimensionamiento.
- Cache-busting con hash de contenido en CSS/JS.

## M8 — Modelo POP/Sitio + importación masiva Excel ✅
> **v0.9.0** · Cerrado 2026-11-13 (ADR-037, ADR-040, ADR-041 en `docs/DECISIONS.md`)
- ADR de POP: POP = nemónico = sitio físico. 1 POP → N nodos. Servicios MPLS no pertenecen a un POP.
- Migración aditiva: campos `nemonico`, `tipo`, `direccion`, `comuna` en tabla `site`.
- API/UI: `/api/v1/pops` (con `/sites` como alias), pestaña «POPs», selector de POP en alta de nodo.
- Reglas de extracción de nemónico editables (por hostname para R6K/ATN, por columna para PE-RAN).
- Lector de Excel + mapeo de columnas dinámico + importación en background con discovery escalonado.
- Paginación para listas de nodos grandes.
- Lab: comunidades SNMP unificadas por vendor family, credenciales auto-asignadas, datos ópticos ficticios.
- `make check-env` para validación de entorno.
**Terminado cuando:** un operador sube un Excel de 200 nodos, el sistema los importa con discovery
escalonado, asigna POP por nemónico y muestra progreso. Tests pasan, bundle generado, tag v0.9.0.

## M9 — NMS Self-Health + métricas internas del sistema ✅
> **v0.10.0** · Cerrado 2026-11-14 (ADR-042). Cerrado a petición del usuario **sin** bundle, instalación limpia ni actualización probados
> (diferidos): antes de entregar M9 a un servidor hay que correr `make bundle`, `make test-install` y `make test-upgrade`.
> Diferencias con el diseño de abajo: el nodo interno se llama `zt-nms-self`; los recursos por contenedor (Docker stats/cAdvisor) y la profundidad
> de la cola NOTIFY quedaron fuera (los recursos del host ya se ven en el inicio); «pool» = conexiones frente a `max_connections`.
> **Objetivo:** "Monitor del monitor" — el operador ve de un vistazo si el propio NMS está sano.
- **Poller health:** ciclos/min, tiempo promedio por nodo, nodos en cola, nodos con timeout,
  nodos marcados `unreachable`, workers activos.
- **DB health:** inserts/s en `sample`, tamaño de hypertables, lag de compression policies,
  conexiones activas al pool, queries lentas.
- **Trap receiver:** traps/min recibidos, traps sin correlacionar (nodo desconocido),
  traps deduplicados, buffer UDP.
- **Queue/Bus:** profundidad de cola NOTIFY, latencia de procesamiento de eventos.
- **Recursos del stack:** CPU/RAM de cada contenedor (vía Docker stats API o cAdvisor).
- **Discovery:** nodos pendientes de discovery, discovery en curso, último discovery por nodo.
- UI: pestaña «Sistema» o «NMS Health» con indicadores tipo semáforo + sparklines de tendencia.
- API: `/api/v1/system/health` con JSON estructurado (consumible por monitoreo externo).
- El poller se registra a sí mismo como nodo interno `zt-nms` con métricas propias.
**Terminado cuando:** la pestaña Sistema muestra métricas en vivo del poller, DB y trapd;
una alerta se genera si el poller lleva >2 ciclos de atraso; los datos se escriben en las mismas
hypertables (el NMS se monitorea a sí mismo con su propia infraestructura).

## M10 — Discovery completo por vendor profile + selección masiva ✅
> **Cerrado 2026-11-14 (ADR-043)**, sin versión nueva ni bundle, instalación limpia o actualización probados (diferidos, como M9). Pendiente a propósito
> (ver ADR-043): QoS, ARP/MAC y el LSDB de OSPF no se descubren; «recomendado por la flota» no existe (solo el del perfil); las tablas Huawei nuevas
> no se pudieron verificar de nombre (sus MIBs no compilan: `make profiles-check` las muestra como SKIP).
> **Objetivo:** que al agregar un nodo, el sistema descubra TODO lo que tiene según su vendor
> profile y el operador elija qué monitorear — individualmente, por grupo o masivamente.
> Filosofía: nivel LibreNMS en auto-discovery, PRTG en presentación al usuario.

### 10.1 Discovery exhaustivo por profile
- El vendor profile define TODAS las tablas conocidas para ese vendor/familia (no solo las básicas).
- Al detectar el vendor, se carga el profile completo y se hace walk/sondeo de CADA tabla:
  * IF-MIB completa (interfaces físicas, virtuales, subinterfaces, LAG, loopback)
  * CPU/Memory/Temperature vendor-specific (todas las variantes conocidas)
  * MPLS: LSR, LDP, TE tunnels, L3VPN (VRF + route targets), L2VPN/pseudowires, BFD
  * BGP4-MIB + vendor extensions (Huawei hwBgpPeer*, Cisco cbgp*)
  * OSPF-MIB (áreas, vecinos, LSAs)
  * DOM/DDM óptico: ENTITY-SENSOR-MIB + vendor-specific (hwEntityOpticalRx/TxPower, cOpticalMonitor*)
  * ENTITY-MIB completa (inventario físico: chasis, tarjetas, puertos, SFPs, firmware)
  * QoS / traffic shaping (vendor-specific)
  * Power supply / fans / environment sensors
  * ARP / MAC tables (para correlación L2-L3)
  * Alarmas vendor-specific (Huawei hwAlarmActive*, Cisco ciscoAlarm*)
- Sondeo inteligente: `GETNEXT` en la raíz de cada tabla antes de walk completo.
- Presupuesto adaptativo: más PDUs para un core router que para un switch de acceso.

### 10.2 Presentación al usuario (catálogo mejorado)
- Catálogo organizado por categorías con contadores: `Base (4)`, `Interfaces (48)`, `MPLS (12)`,
  `Ópticas (24)`, `Routing (6)`, `Inventario (32)`, `QoS (8)`, `Alarmas (15)`.
- Cada categoría expandible con checkboxes individuales.
- Filtros rápidos: "Solo interfaces UP", "Solo con tráfico", "Solo ópticas con valores".
- Indicador de "recomendado" basado en el perfil y en lo que monitorean otros nodos similares de la flota.

### 10.3 Selección masiva
- **Por nodo individual:** checkboxes como ahora, pero sobre el catálogo completo.
- **Por vendor/familia (política):** "Para TODOS los Huawei VRP → monitorear: interfaces UP + CPU +
  memoria + ópticas DDM + MPLS LSP + BGP peers". Se aplica a nodos existentes y futuros del mismo perfil.
- **Por POP/sitio:** "Todos los nodos del POP ZM982 → activar CPU + RAM + interfaces + ópticas".
- **Por rol:** "Todos los PE → MPLS completo + BGP + ópticas". "Todos los acceso → interfaces + CPU".
- **Perfil de monitoreo reutilizable:** guardar una selección como "perfil estándar PE" y aplicarlo
  con un clic a nuevos nodos o a un grupo.
- Las políticas masivas se almacenan y se re-aplican en cada re-discovery (interfaz nueva → se activa
  automáticamente si la política dice "todas las interfaces UP").

### 10.4 Re-discovery mejorado
- Periódico (configurable, defecto 24h) y bajo demanda (botón en UI y API).
- Detecta: interfaces nuevas, desaparecidas, renumeradas (por ifName + ifAlias), módulos ópticos
  insertados/extraídos, VRFs nuevas, peers BGP nuevos.
- Aplica automáticamente las políticas masivas a lo recién descubierto.
- Genera evento `discovery_change` con diff detallado (qué apareció, qué desapareció).

**Terminado cuando:** un Huawei NE8000 muestra 100+ ítems descubiertos organizados en 8 categorías;
una política "todos los Huawei → interfaces + CPU + ópticas" se aplica a 10 nodos en un clic;
un re-discovery detecta una interfaz nueva y la activa automáticamente según la política.

## M11 — Perfiles de transporte (óptico, microondas, DWDM) ◐ parcial (ADR-044)
> **Objetivo:** que equipos de transporte sean ciudadanos de primera clase, no solo nodos genéricos.

### 11.1 Vendor profiles de transporte
- **Ericsson MINI-LINK (microondas):**
  * Potencia Rx/Tx, SNR, modulación adaptativa (ACM), capacidad actual vs máxima.
  * Estado de radioenlace, BER, disponibilidad del enlace.
  * Alarmas de degradación de señal y cambio de modulación.
- **Huawei OptiX OSN/RTN:**
  * Tarjetas ópticas, potencias DDM por lambda, OSNR.
  * Cross-connects, protecciones (SNCP, MSP), alarmas de cruce de umbral.
  * Para RTN (microondas): potencia, modulación, throughput.
- **Cisco NCS / ASR9K con line cards ópticas:**
  * CISCO-ENTITY-SENSOR-MIB para DOM en cada SFP/XFP/QSFP.
  * Coherent optics: pre-FEC BER, CD, PMD, OSNR.
- **DWDM genérico (basado en estándares):**
  * Potencia por canal/lambda, amplificadores (EDFA gain), VOA, multiplexores.
  * Alarmas de pérdida de señal (LOS), degradación de señal (LOF).
- **Raisecom:**
  * SFP monitoring, puertos ópticos, protección de anillo.

### 11.2 Categorías nuevas en catálogo
- `transport_radio` (microondas: potencia, modulación, BER, ACM)
- `transport_optical` (DWDM/CWDM: potencia por lambda, OSNR, amplificadores)
- `transport_protection` (SNCP, MSP, anillos, switchover count)

### 11.3 Topología de transporte
- Los equipos de transporte se integran en la topología como nodos con enlaces tipo `transport`.
- Distinción visual: enlace de transporte (óptico/MW) vs enlace L2/L3 (ethernet/MPLS).

**Terminado cuando:** un Ericsson MINI-LINK del lab muestra potencia, modulación y BER en el catálogo;
un enlace de transporte aparece en la topología diferenciado de un enlace ethernet.

**Estado (2026-11-14, ADR-044):** hecho = radio del MINI-LINK TN (potencia Tx/Rx, estado, ES/SES/UAS/BBE, capacidad; modulación adaptativa y capacidad
actual **solo en el nodo FICTICIO `.23`**), DDM de Raisecom ROS y Ericsson SSR dentro de `optics`, categoría `transport_radio` en el catálogo y las
políticas, reglas de alerta de Rx/transmisor/portadora y de modulación (solo si el equipo informa su techo), tipo de enlace `transport` (migración 0022)
con estilo punteado y filtro. **Pendiente** (sin MIB, MIB que no compila o sin datos): `transport_optical` (lambdas, OSNR, EDFA; falta OPT-IF-MIB),
`transport_protection` y su regla de conmutación (solo documentada), Huawei RTN/OptiX (las MIB de radio no compilan), Cisco óptica coherente (sin datos),
Raisecom protección de anillo, **BER/SNR/MSE de radio** (la MIB no lo expone como magnitud medida). El criterio de «terminado» se cumple a medias.

**Evidencia necesaria para ampliar cobertura:** por modelo y versión de
software, sysDescr/sysObjectID, MIB revisada con descripción de unidades e
índices, y walk anonimizado de las tablas correspondientes. Para BER/SNR/MSE,
una lectura documentada de esa magnitud y el puerto asociado. Para ACM del
MINI-LINK, filas reales de `xfCarrierTerminationTable` que permitan comprobar
perfil actual, máximo seleccionado y capacidades. Para óptica coherente,
OptiX/RTN y protección de anillo, muestras del equipo con sus tablas de
sensores, inventario y estado. La protección requiere además una transición
identificada para verificar el evento y su recuperación.

## M12 — Fuentes de datos externas + integración Neo4j (solo lectura) ✅
> **Hecho en M12 (ADR-045), contra un Neo4j de laboratorio con datos ficticios.** Reemplaza el diseño original (módulo `transport`,
> variables `ZTNMS_NEO4J_*`, tabla `tx_route_cache`): la fuente se configura **desde la web** y vive en la base.
- **12.1 Marco de fuentes:** tabla `data_source` (migración 0023, secreto Fernet, mapa de esquema, TTL, intervalo, estado), módulo `datasources` con la
  pestaña «Fuentes de datos» (alta/edición, *Probar conexión*, *Sincronizar ahora*), extensible por tipo (hoy `neo4j`; Zabbix y PRTG en M14), rutas de
  escritura auditadas.
- **12.2 Neo4j de laboratorio:** `zt-lab-neo4j` (`neo4j:2026.07-community`, solo 127.0.0.1) y `lab/scripts/seed_neo4j.py` (idempotente, único escritor,
  grafo **ficticio** de 15 lugares y 43 hosts con tres cadenas de microondas, doble banda, ATN/R6K/PE-RAN, 5 servicios, nulos y mayúsculas mezcladas).
- **12.3 Cliente, consultas y caché:** cliente async de solo lectura con reconexión y *health check*; consultas desde el **mapa de esquema** (nombres
  validados y citados); lugar/hosts, vecinos (`TOPOLOGY_LINK` + `RadioLink`), camino más corto físico por defecto con tope de saltos, radios, servicios por
  *hop*; cruce POP↔Lugar y nodo↔Host; caché PostgreSQL con TTL, *snapshot* del worker y «último dato con su antigüedad» si la fuente no responde.
- **12.4 Vistas y API:** «Transporte (grafo externo)» en el POP, «En el grafo externo» en el nodo, `GET /api/v1/pops/{nemonico}/transport`,
  `GET /api/v1/nodes/{id}/graph`, `GET /api/v1/datasources/health`. Sin fuentes o con Neo4j caído, avisos en vez de fallos.

**Terminado cuando (cumplido con el lab ficticio):** el POP muestra sus equipos, enlaces (físico/lógico) y el camino hacia otro sitio; el resultado se
cachea y sobrevive a Neo4j caído con su antigüedad; sin fuentes todo funciona igual; tests con Neo4j simulado y contra `zt-lab-neo4j`.
**Sin verificar:** el grafo real (propiedades atípicas, tamaño, coste de `shortestPath` con miles de nodos). **Fuera → M13:** impacto y correlación con MPLS,
rutas alternativas, estado de los equipos TX por salto.
Para validar el grafo real se necesita su versión de Neo4j, mapa de etiquetas,
propiedades y relaciones, cardinalidades e índices, una cuenta de solo lectura
y pares de sitios con enlaces y caminos conocidos que permitan medir y
contrastar resultados. Las pruebas de aislamiento y vida útil de la caché
pueden usar el mapa y los datos del laboratorio.

## M13 — Correlación de ruta end-to-end + impacto (IP + TX combinado) ⬜
> **Objetivo:** ver la ruta completa de un servicio combinando IP/MPLS (local) + transporte (Neo4j).

- Correlación de caminos MPLS: MPLS-LSR-MIB (in-label → out-label → next-hop) para trazar LSP hop-by-hop.
- Overlay de transporte: entre cada par de routers, consultar Neo4j por el camino TX.
- Vista de servicio completa: VRF o pseudowire → todos los nodos IP + todos los hops TX.
- Análisis de impacto combinado:
  * Corte de grafo IP (networkx) + corte de grafo TX (Cypher).
  * "Si cae el enlace MW entre FS792 y ZM431, ¿qué PEs quedan sin conectividad?"
  * "¿Tiene FS792 ruta de backup de transporte?" (paths alternativos en Neo4j).
- Mapa de redundancia: mostrar caminos de backup en ambas capas.
**Terminado cuando:** se puede consultar la ruta de un LSP y ver cada hop IP + TX;
el análisis de impacto de un enlace MW lista los PEs y sitios afectados.

## M14 — Importadores Zabbix/PRTG + migración ⬜
- Módulo `importers/`: lee hosts, ítems SNMP, umbrales e intervalos desde API de Zabbix
  (`host.get`, `item.get`, `trigger.get`) o PRTG (API v1 `sensortree` + v2).
- Normaliza en tablas `legacy_*` y alimenta recomendaciones del catálogo.
- Modo migración: importar y activar automáticamente los mismos ítems que ya se monitoreaban.
**Terminado cuando:** un Zabbix con 100 hosts se importa y los mismos ítems quedan activos en zt-nms.

## M15 — IA/ML (anomalías, RAG, agente) ⬜
- Baselines por métrica y detección de anomalías (Z-score, isolation forest, prophet).
- RAG sobre MIBs, eventos y runbooks (pgvector + embeddings).
- Agente con herramientas de solo lectura (SQL acotado, estado de nodo, topología).
- Backend de inferencia configurable: GPU local / Ollama externo / API.
**Terminado cuando:** con IA desactivada todo funciona igual; con IA activa, responde preguntas sobre
eventos del lab citando los datos usados; detecta anomalía en una métrica sin regla estática.

## M16 — Optimización de escala (1.000+ nodos) ⬜
- Connection pooling avanzado, bulk inserts optimizados, compression policies agresivas.
- Sharding del poller por partición de nodos.
- Caché de resultados de discovery y catálogo.
- Benchmark documentado: 1.000 nodos a 60s durante 24h — CPU, RAM, disco, lag.
- Guía de dimensionamiento actualizada con datos reales.
**Terminado cuando:** benchmark de 1.000 nodos sostenido 24h sin degradación; guía publicada.

## M17 — Detección continua de loops L2 (correlación de traps y SNMP) ⬜
> **Hito posterior.** Se registra aquí al final del roadmap; **no forma parte** de la ampliación de «Elegir qué monitorear» ni de ningún cambio de interfaz actual.

- Detectar de forma continua un loop de capa 2 correlacionando lo que ya recibe zt-nms: traps (cambios de topología/STP, flapping de MAC, tormenta de broadcast/multicast) con lecturas SNMP (contadores de broadcast/multicast y errores por interfaz, cambios de estado STP, tasa de aprendizaje de MAC).
- Reutilizar el catálogo descubierto y las capacidades del nodo (zero-template): la correlación solo usa lo que el equipo realmente expone; si un equipo no lo expone, lo dice (brecha) en vez de inventar una señal.
- Una alerta de loop agrupa los equipos y los puertos implicados (vecindades LLDP y POP) y se evalúa con el motor de reglas existente (umbrales por lote/nodo/ítem), sin acciones automáticas sobre la red (zt-nms es de solo lectura).
**Terminado cuando:** ante un loop provocado en el laboratorio, zt-nms abre una sola alerta con los equipos y puertos implicados, y no abre alertas con tráfico normal de broadcast.

## M18 — Vista de afectación por sitio y por tecnología (3G, 4G, 5G) ⬜
> **Hito posterior.** Se registra al final del roadmap; no forma parte del cambio de «Sitio como dato del nodo» (ADR-063).

- Una vista por **sitio** que muestre qué servicio queda afectado cuando caen uno o varios de sus nodos, **por tecnología (3G, 4G, 5G)**: qué nodos/equipos sirven cada tecnología en ese sitio (según su tipo de nodo, familia y las interfaces/portadoras que el equipo expone; zero-template: solo lo que el catálogo descubrió, sin listas por modelo).
- **Declarar una caída completa del sitio exige considerar la cobertura disponible:** el sitio solo está «caído» si **ninguna** de sus tecnologías tiene un equipo medido en servicio **y** ningún otro sitio cercano cubre la zona con esa tecnología (cobertura por sectores/solapamiento, a partir de las coordenadas del sitio y de la fuente de datos externa de transporte cuando exista). Si un sitio pierde una tecnología pero otra sigue en servicio, o su zona queda cubierta por un sitio vecino, la vista dice «afectado parcialmente» / «cubierto por…», no «caído».
- Reutilizar lo que ya existe: estado de sitio por nodos medidos (`core/site_status.py`, ADR-048: un sitio está «caído» solo si todos sus nodos medidos lo están), impacto de un nodo vía LLDP (`core/impact.py`) y las asociaciones de transporte del grafo externo (M12/M13). La cobertura es un dato **nuevo** que hoy no existe en el modelo: se define y valida con datos reales antes de implementarla (no se supone).
**Terminado cuando:** con nodos de laboratorio de distintas tecnologías en un sitio, la vista muestra la afectación por tecnología al caer cada uno, y solo declara «sitio caído» cuando ninguna tecnología tiene equipo en servicio y la cobertura vecina no lo cubre; los casos intermedios se dicen como tales.
