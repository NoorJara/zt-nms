# Roadmap — zt-nms

Regla: un hito a la vez. Un hito se cierra solo cuando cumple **todos** sus criterios y `make test` pasa.

**Regla de instalabilidad (desde M1, ADR-008).** Además de sus criterios propios, ningún hito se cierra si:
- **(a) Instalación limpia:** el bundle offline (`make bundle`) no se instala y funciona en un entorno limpio,
  sin el repositorio y sin internet.
- **(b) Actualización:** instalar el bundle del hito sobre la versión anterior no conserva los datos
  (migraciones automáticas, sin pérdida de nodos, usuarios, documentos ni historial).

Ambas pruebas se automatizan (`make test-install`, `make test-upgrade`) y su resultado se anota al cerrar el hito.
Estado: ⬜ pendiente · 🟨 en curso · ✅ terminado

| Hito | Nombre | Estado |
|---|---|---|
| M0 | Esqueleto del repo y laboratorio mínimo | ✅ 2026-11-11 |
| M1 | Cliente SNMP + fingerprint | ⬜ |
| M2 | Base de MIBs compilada | ⬜ |
| M3 | Discovery dirigido + catálogo | ⬜ |
| M4 | Poller + series de tiempo | ⬜ |
| M5 | Alertas + receptor de traps | ⬜ |
| M6 | UI de operación | ⬜ |
| M7 | Topología + laboratorio completo + empaquetado offline | ⬜ |
| M8 | Módulos de IA/ML (opcional) | ⬜ |

## M0 — Esqueleto del repo y laboratorio mínimo
- Estructura `src/ztnms/` según ARCHITECTURE §3, `pyproject.toml` (uv), `ruff`, `mypy`, `pytest`, `Makefile`.
- `docker-compose.yml` con `zt-db` (TimescaleDB + pgvector) y Alembic inicializado (migración vacía).
- `.env.example` completo. `docs/DECISIONS.md` con ADR-001 (stack) y ADR-002 (BD única Postgres).
- Laboratorio mínimo: contenedor snmpsim con 3 nodos (1 Huawei VRP, 1 Cisco, 1 genérico).
**Terminado cuando:** `make up` levanta la BD sana; `snmpwalk` responde desde los 3 nodos simulados;
`make test` y `make lint` pasan; no se tocó ningún recurso Docker ajeno.

**Cierre M0 (2026-11-11):**
- `make up` → `zt-db` healthy (PG 16.15 + TimescaleDB 2.31.0 + pgvector 0.8.7); `make migrate` aplica 0001.
- `snmpwalk` responde en 172.31.10.11 (Huawei VRP), .12 (Cisco IOS-XE) y .13 (genérico); ver `docs/LAB.md`.
- `make lint` y `make test` pasan (unit + integración BD y laboratorio).
- `scripts/check_foreign_docker.sh compare`: recursos Docker ajenos (incl. `ollama-general`) sin cambios.
- Decisiones de implementación: ADR-006.

## M1 — Cliente SNMP + fingerprint
- `snmp/`: get, getbulk, walk acotado (máx. PDUs y segundos), v2c, timeouts y reintentos.
- `discovery/fingerprint.py`: sysObjectID/sysDescr → vendor, familia, SO, versión, perfil.
- Benchmark: 50 nodos simulados, consulta de 20 OIDs cada uno → informe de tiempo y CPU (decide librería SNMP).
**Terminado cuando:** fingerprint correcto en todos los nodos del laboratorio; tests con snmpsim;
ADR con el resultado del benchmark.

## M2 — Base de MIBs compilada
- Pipeline pysmi → JSON → tablas `mib_module/mib_object/mib_notification`.
- Set inicial: MIB-II, IF-MIB, ENTITY-MIB, ENTITY-SENSOR-MIB, IP-MIB, BGP4-MIB, OSPF-MIB, MPLS-*-STD-MIB,
  LLDP-MIB, SNMPv2-MIB + Cisco/Huawei/Raisecom/Ericsson que se consigan.
- Resolución OID↔nombre por prefijo más largo, enums, índices de tabla.
**Terminado cuando:** traduce ida y vuelta los OIDs de todas las grabaciones del lab; reporte de MIBs
que fallan al compilar (dependencias faltantes) sin detener el pipeline.

## M3 — Discovery dirigido + catálogo
- Formato de perfiles YAML + perfiles `generic`, `cisco-ios`, `cisco-iosxr`, `huawei-vrp`, `raisecom`, `ericsson`.
- Walks dirigidos con sondeo de existencia y presupuesto. Catálogo por categorías, recomendados.
- API: `POST /api/v1/nodes` (alta + discovery), `GET /api/v1/nodes/{id}/catalog`.
**Terminado cuando:** cada nodo del lab produce su catálogo JSON; ningún discovery supera su presupuesto;
re-discovery detecta interfaz nueva/eliminada.

## M4 — Poller + series de tiempo
- Scheduler, lotes, tasas de contadores con wrap/reinicio, escritura por COPY, hypertables y agregados.
- `POST /api/v1/monitored-items` (activar ítems del catálogo).
**Terminado cuando:** 50 nodos a 60 s sin atraso durante 1 h; prueba puntual de 500 nodos simulados
documentada (CPU, RAM, lag); tasas verificadas contra valores conocidos.

## M5 — Alertas + receptor de traps
- Reglas por tipo de métrica, estados con histéresis, eventos append-only, etiquetas (ack/causa raíz).
- `trapd` v1/v2c, decodificación con mibdb, deduplicación, vínculo a nodo, `unknown_source`.
**Terminado cuando:** escenarios del lab (enlace caído, BGP caído, CPU alta) generan la alerta correcta
y la cierran al recuperarse; ráfaga de 1.000 traps sin pérdida significativa.

## M6 — UI de operación
- Alta de nodo, catálogo con checkboxes e intervalos, estado de nodos, eventos y alertas, autenticación.
**Terminado cuando:** un operador da de alta un nodo y activa métricas sin usar la API ni la terminal.

## M7 — Topología + laboratorio completo + empaquetado
- containerlab con imagen `zt-lab/frr-snmp`, recolectores LLDP/OSPF/BGP/LDP, tabla `link` versionada,
  vista Cytoscape, consulta de impacto.
- `make bundle` (instalación offline) + `install.sh` + guía de dimensionamiento validada.
**Terminado cuando:** la topología del lab se descubre sola y refleja un enlace caído; el bundle se
instala en una VM limpia sin internet y funciona.

## M8 — IA/ML (opcional, activable)
- Baselines por métrica y detección de anomalías; RAG sobre MIBs, eventos y runbooks (pgvector);
  agente con herramientas de solo lectura (consultas SQL acotadas, estado de nodo, topología).
- Backend de inferencia configurable: GPU local / Ollama externo / API.
**Terminado cuando:** con IA desactivada todo funciona igual; con IA activa, responde preguntas sobre
eventos del lab citando los datos usados.
