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
