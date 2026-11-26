# Estado de los hitos de zt-nms (M0–M18)

> **Actualización 2026-11-25 (ronda de cierre):** el detalle de lo resuelto en esta ronda, con sus decisiones, está en
> ADR-042/043/081/082 (adendas) y lo que depende de datos tuyos en [BLOQUEOS.md](BLOQUEOS.md). Los apartados de abajo
> conservan la fotografía previa; donde difieran, mandan esos documentos.

Fotografía previa del 2026-11-25, tomada de `ROADMAP.md`, `HANDOFF.md`, `DECISIONS.md` y `CIERRE-V1.md`. Si algo difiere, mandan esos documentos.

## Resumen general

- **Versión vigente:** tag `v0.14.0` (M15 + M16) sobre `730c19e`. `main` está en `5575ced`, con commits posteriores al tag. Sin push.
- **Certificado en `v0.14.0`:** bundle offline (1,1 GB) con instalación limpia sin internet y actualización desde `0.13.0-rc.2`, sin pérdida de datos ni de secretos.
- **No certificado:** actualización desde 0.12.0 (falta el entorno histórico y su clave), rollback de versión e interrupción abrupta durante la restauración.
- **Fuera del bundle certificado:** el motor del asistente configurable (migración 0036) y la versión `dev (0.14.0)`. Cualquier re-certificación debe hacerse después.
- **Entornos:** dev (:8480) y demo (:8496) con lo más reciente, sanos y verificados en Chromium.

| Hito | Estado |
|---|---|
| M0 Esqueleto y laboratorio | Terminado |
| M1 SNMP e identificación | Terminado (lab) |
| M2 Base de MIB | Terminado |
| M3 Discovery y catálogo | Terminado (lab) |
| M4 Poller y series | Terminado |
| M5 Alertas y traps | Terminado (traps v2c, solo simulados) |
| M6 UI de operación | Terminado |
| M7 Topología, lab y empaquetado | Terminado |
| M7b Alcance V1 operativa | Sin construir (adenda, no hito) |
| M8 Sitios e importación masiva | Terminado (`v0.9.0`) |
| M9 Salud del NMS | Parcial (excepciones aceptadas) |
| M10 Discovery por perfil y selección masiva | Parcial |
| M11 Perfiles de transporte | En pausa por decisión de alcance |
| M12 Fuentes externas / Neo4j | Parcial (lab ficticio) |
| M13 Ruta IP/MPLS y TX con impacto | Parcial |
| M14 Migración Zabbix/PRTG | Parcial (solo inventario) |
| M15 Anomalías, RAG y agente | Parcial (local, desplegado) |
| M16 Escala 1.000 nodos | Cerrado a 50 destinos; 1.000 y 24 h abiertos |
| M17 Loops L2 por traps | Parcial (simulado) |
| M18 Afectación por tecnología | Sin empezar |

No existen M19 ni sufijos como M0b–M4b, M6b o M7a. Solo hay M5b (topología web, absorbido por M7) y M7b.

---

## M0 · Esqueleto y laboratorio mínimo — Terminado
Paquete `ztnms` (Python 3.12, `uv`, `mypy --strict`, `ruff`), configuración solo por `ZTNMS_*`, Docker Compose con una imagen y roles `api`, `poller`, `trapd`, `worker`, `migrate`, PostgreSQL 16 con TimescaleDB y pgvector, migraciones Alembic por módulo, `snmpsim` y herramientas de laboratorio. **Falta:** nada para el hito.

## M1 · SNMP e identificación — Terminado
Cliente async (`pysnmp` 7.x), credenciales v2c/v3 cifradas con Fernet (primaria y respaldo), identificación por `sysObjectID`/`sysDescr` con perfiles, validador. **Falta:** muestras reales de cada familia; las reglas `PE \bNE40E` y `acsr` son supuestas; R6K sin modelos confirmados.

## M2 · Base de MIB compilada — Terminado
`pysmi` → JSON → tablas `mib_*`, conjunto estándar inicial, resolución OID↔nombre. **Falta:** MIB privadas autorizadas. `OPTIX-RTN-ODU-MGR-MIB` y `OPTIX-BOARD-MANAGE-MIB` no compilan; `HUAWEI-ENTITY-EXTENT-MIB` solo con parche.

## M3 · Discovery dirigido y catálogo — Terminado
Perfiles YAML, walks con sondeo y presupuesto, catálogo persistente, `POST /api/v1/nodes` y `GET /api/v1/nodes/{id}/catalog`. **Falta:** grabaciones reales (NE40E, ACSR, R6K, Raisecom); parser LLDP Raisecom con fixtures sintéticos y Ericsson sin parser.

## M4 · Poller y series de tiempo — Terminado
Planificador async, contadores con wrap/reinicio, COPY, hypertables, carril CLI propio. Resiliencia 20/20. **Falta:** cadencia y escala (ver M16); ventanas de recolección y presupuesto de dimensionamiento (datos tuyos).

## M5 · Alertas y receptor de traps — Terminado
Reglas con histéresis, eventos append-only, `trapd` v2c, deduplicación y vínculo al nodo; ntfy opcional. **Falta:** un trap UDP real; ntfy contra un servidor real; traps v1/v3 y canales (ver M7b).

## M6 · UI de operación — Terminado
Alta de nodo, catálogo con selección, estado, alertas, eventos, login y roles, validador SNMP. **Falta:** mejoras de legibilidad y lotes; tamaño de lotes y criterio de capacidad de V1.

## M7 · Topología, laboratorio y empaquetado — Terminado
`snmpsim` (11 nodos), `zt-lab-cli`, laboratorio interconectado `zt-lab-topo` (8 nodos), LLDP por CLI, tabla `link` versionada, vista de topología, `make bundle`. Candidato `0.13.0-rc.2` y `v0.14.0` certificados. **Falta:** actualización desde 0.12.0, rollback, interrupción abrupta en restauración, identidad binaria entre builds.

## M7b · Alcance de la V1 operativa — Sin construir
Cuatro piezas por decidir (`CIERRE-V1.md`): canales de notificación (correo, Telegram, Teams, webhook), ventanas de mantenimiento, reportes de disponibilidad, traps v1/v3. Más: si el transporte óptico y de protección entra en V1. Dos opciones de alcance sin aprobar (alcance seleccionado o M7b completo). **Necesito de ti:** elegir opción, versiones de traps, canales.

## M8 · Sitios e importación masiva — Terminado (`v0.9.0`)
POP = nemónico = sitio, importación Excel/CSV con mapeo y discovery escalonado, actualización masiva de nodos (ADR-067), asignación masiva de credenciales. Verificado hasta 500 nodos. **Falta:** muestra representativa y reglas reales de nombres y sitios.

## M9 · Salud del NMS — Parcial
Nodo interno `zt-nms-self`, pestaña «Sistema», `/api/v1/system/health`, alerta `system.poller.lag`. Excepciones (ADR-042): recursos por contenedor y cola NOTIFY. **Necesito de ti:** confirmar si las excepciones siguen aceptadas.

## M10 · Discovery por perfil y selección masiva — Parcial
Tablas ampliadas, catálogo por categorías, políticas reutilizables con ventanas semanales, redescubrimiento con diff. **Falta:** QoS, ARP/MAC y LSDB de OSPF; recomendación por flota; tablas Huawei sin verificar. **Necesito de ti:** MIB y walks de Huawei; confirmar alcance original o reducido.

## M11 · Perfiles de transporte — En pausa
Pausado el 2026-11-23: Neo4j entrega la capa de transporte. Existe MINI-LINK TN (`transport_radio`), DDM de Raisecom/Ericsson y enlace tipo `transport`, probado solo con un nodo ficticio. **Falta:** óptico, protección, Huawei RTN/OptiX, Cisco coherente, BER/SNR/MSE. Se retoma solo por decisión tuya.

## M12 · Fuentes externas y Neo4j de solo lectura — Parcial
Módulo `datasources`, cliente de solo lectura, caché tolerante a caídas, vistas de POP y nodo, API. Verificado contra un grafo ficticio. **Falta:** grafo real (esquema, cardinalidades, coste de `shortestPath`). **Necesito de ti:** versión, mapa de esquema, cuenta de solo lectura, pares de sitios con caminos conocidos.

## M13 · Ruta IP/MPLS y TX con impacto — Parcial
Impacto de nodo y camino alternativo por LLDP local; comparación OSPF de área única con ECMP e impacto por adyacencia; dependencias Neo4j por tramo (fixtures). **Falta:** contraste OSPF real, interárea, LDP/MPLS, BGP, VRF, impacto combinado IP+TX. **Necesito de ti:** par OSPF de referencia, incidente, datos MPLS.

## M14 · Migración Zabbix/PRTG — Parcial
Vista previa y creación offline de nodos desde exportaciones JSON, con conflictos y resultado por fila. **Falta:** activación equivalente de monitoreo, importadores por API, tablas `legacy_*`, prueba con 100 hosts. **Necesito de ti:** elegir origen y aportar una exportación anonimizada.

## M15 · Anomalías, RAG y agente — Parcial (local, desplegado)
Anomalías explicables, citas, asistente de solo lectura, agente con `llama3.1:8b` (8 hilos) sobre servidor MCP de solo lectura, guard de afirmaciones y **motor elegido desde la web** (Ollama o API de Anthropic, clave cifrada, reglas si falla; migración 0036). Tag `v0.14.0` certificado. **Falta:** validación externa con corpus y eventos reales; API de Anthropic sin probar en vivo; `ai` no está en el `ZTNMS_MODULES` de fábrica; herramienta de documentos en MCP; MPLS sin datos. **Necesito de ti:** si el Ollama local basta, presupuesto si es otra API, corpus autorizado, y si `ai` entra de fábrica.

## M16 · Escala de 1.000 nodos — Cerrado a 50 destinos
Pool, COPY, compresión/retención, sharding, caché v2c, backoff ante silencio SNMP (ADR-080). A 50 destinos / 1 h: cobertura 100 % y cadencia p50/p95/máx 60,86/61,06/61,18 s. **Falta:** 1.000 nodos, prueba de 24 h, sesiones v3 a escala, causa del p50 ≈ +1 s, sonda independiente de disponibilidad; `make test` completo no termina por un cuelgue de `test_discovery_catalog`.

## M17 · Loops L2 por traps — Parcial
Correlación de traps con vecindad LLDP, mapeos de OID explícitos, alerta y línea de tiempo; validado con fixtures y emisor UDP en loopback. **Falta:** validación en red real (incidente, recuperación, control normal) y mapeos propietarios por modelo y versión. Introdujo `loop_trap_profiles`, que rompe `test_zero_template`.

## M18 · Afectación por sitio y tecnología (3G/4G/5G) — Sin empezar
Vista por sitio que diga qué tecnología queda afectada y declare «sitio caído» solo sin equipos en servicio ni cobertura vecina. Reutiliza `site_status`, `impact` y el grafo externo. **Falta:** el modelo de cobertura, que hoy no existe. **Necesito de ti:** asociaciones nodo/sector/tecnología, geometría o referencia de cobertura, casos de solapamiento.

---

## Decisiones que quedan para ti

1. Si el tag `v0.14.0` se queda en `730c19e` o se mueve.
2. Si `ai` entra en el `ZTNMS_MODULES` de fábrica, y cuándo re-certificar el bundle.
3. Alcance de M7b y de M10; si se retoma M11.
4. Origen a migrar en M14 (Zabbix o PRTG).
5. Si el Ollama local basta como backend de M15.
6. Si las excepciones de M9 siguen aceptadas.

## Salud de las pruebas

- Pasan los 48 tests de IA de integración.
- `make test` completo no termina (cuelgue de `test_discovery_catalog`).
- Fallos previos documentados: `test_zero_template` (M17), `test_web_static` (panel de topología), `test_audit`, `test_db`.
