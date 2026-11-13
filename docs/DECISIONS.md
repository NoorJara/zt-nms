# Registro de decisiones (ADR) — zt-nms

Formato: número · fecha · estado (propuesta/aceptada/reemplazada) · contexto · decisión · consecuencias.

## ADR-001 · 2026-11-11 · aceptada · Stack base
**Contexto:** desarrollo por una persona con apoyo de Claude Code; destino: servidor modesto, posiblemente sin internet.
**Decisión:** Python 3.12 + asyncio, FastAPI, Jinja2/HTMX, pysnmp 7 (sujeto a benchmark en M1), pysmi para MIBs.
**Consecuencias:** un solo lenguaje; si el poller no rinde, se reescribe solo ese módulo (ej. Go) sin cambiar el resto.

## ADR-002 · 2026-11-11 · aceptada · Una sola base: PostgreSQL + TimescaleDB + pgvector + JSONB
**Contexto:** se necesita relacional (inventario), flexible (datos por vendor), series de tiempo, grafo
(topología), vectores (RAG) y que IA/ML/agentes consulten el histórico.
**Decisión:** PostgreSQL 16 con TimescaleDB y pgvector; JSONB para lo heterogéneo; topología en tablas
`link` versionadas + networkx en memoria. Sin NoSQL ni base de grafos separada.
**Consecuencias:** una base que respaldar y operar; los agentes consultan con SQL; si el grafo crece mucho,
se evalúa Apache AGE (dentro de Postgres) o exportar a Neo4j.

## ADR-003 · 2026-11-11 · aceptada · Monolito modular, una imagen con roles
**Decisión:** un repositorio y una imagen Docker; roles `api`, `poller`, `trapd`, `worker`, `migrate`
por `ZTNMS_ROLE`; despliegue con docker compose; bundle offline para servidores sin internet.
**Consecuencias:** despliegue simple; el poller escala por shards.

## ADR-004 · 2026-11-11 · aceptada · Perfiles de vendor en lugar de templates
**Decisión:** YAML declarativo que describe cómo entender un equipo (qué tablas, cómo interpretarlas),
no qué monitorear. El operador elige desde el catálogo.

## ADR-005 · 2026-11-11 · aceptada · Desarrollo contra laboratorio simulado
**Decisión:** snmpsim + containerlab/FRR + generador de traps. Walks reales anonimizados se suman como regresión.

## ADR-006 · 2026-11-13 · aceptada · Visión expandida: transporte, self-health, selección masiva
**Contexto:** el proyecto aspira a combinar lo mejor de LibreNMS (auto-discovery exhaustivo),
Zabbix (potencia y flexibilidad) y PRTG (simplicidad de reconocimiento de nodos). Producción
inicial con ~100 nodos, diseño para escalar a 10.000.
**Decisión:**
- Equipos de transporte (microondas, óptico, DWDM) como ciudadanos de primera clase con profiles
  propios y categorías de catálogo específicas (`transport_radio`, `transport_optical`, `transport_protection`).
- Discovery completo por vendor profile: el sistema descubre TODO lo que tiene un equipo según su
  perfil, no solo las métricas básicas. El operador elige qué monitorear.
- Selección masiva: políticas por vendor/POP/rol, perfiles de monitoreo reutilizables que se
  re-aplican automáticamente en cada re-discovery.
- NMS Self-Health: el sistema se monitorea a sí mismo (poller, DB, trapd, queues) con métricas
  en `system_metric` y pestaña «Sistema» en la UI.
- Correlación de ruta end-to-end: PE origen → transporte → PE destino, con análisis de impacto.
- Roadmap extendido a M15 con hitos claros para cada capacidad.
**Consecuencias:** el roadmap se extiende de M8 original a M15; los perfiles YAML crecen significativamente
por vendor; se necesita un laboratorio con simulación de equipos de transporte; la tabla `monitoring_policy`
y `monitoring_profile` se agregan al modelo de datos.

## ADR-007 · 2026-11-13 · aceptada · Neo4j externo para grafo de transporte, integración por POP/nemónico
**Contexto:** la red de transporte (equipos TX: microondas, fibra óptica, DWDM) vive en otra red y/o
base de datos, ya modelada como grafo en Neo4j. Esa base tiene sus propios sitios con nemónicos.
zt-nms maneja la capa IP/datos (routers, switches, MPLS). Ambas redes comparten los sitios físicos.
**Decisión:**
- Neo4j es una fuente **externa y de solo lectura**. zt-nms nunca escribe en Neo4j.
- La **clave de unión** es el nemónico del POP/sitio: `site.nemonico` en PostgreSQL = `Site.nemonico` en Neo4j.
- Nuevo módulo `src/ztnms/transport/`: cliente Neo4j async (`neo4j-driver`), consultas Cypher parametrizadas,
  caché local con TTL (5 min online, snapshot cada 6h en tabla `tx_route_cache`).
- Cuando el operador consulta un sitio, zt-nms muestra la **vista unificada**:
  capa IP/datos (PostgreSQL) + capa transporte (Neo4j) en la misma página.
- API: `GET /api/v1/sites/{nemonico}/transport` retorna la ruta TX con hops, equipos, estado.
- Neo4j es **opcional**: si `ZTNMS_NEO4J_URI` no está configurado, la capa TX no aparece y todo lo demás
  funciona igual (graceful degradation). Las credenciales se cifran con Fernet igual que las SNMP.
- Neo4j no es parte del docker-compose de zt-nms — es un servicio preexistente.
- El análisis de impacto combina ambos grafos: IP (networkx) + TX (Cypher) para evaluar aislamiento
  de sitios considerando redundancia en ambas capas.
**Consecuencias:** se agrega `neo4j-driver` como dependencia opcional; módulo `transport/` con
client, queries, cache, models, sync; tabla `tx_route_cache` en PostgreSQL; el esquema exacto
de Neo4j depende de cómo esté cargado el grafo de transporte actualmente (decisión abierta a
documentar cuando se tenga acceso al Neo4j de producción).
