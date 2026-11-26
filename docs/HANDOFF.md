# Traspaso de zt-nms (reescrito 2026-11-26)

Estado vigente para continuar sin rehacer trabajo. **No contiene contraseñas, tokens ni el contenido de `.env`** (las claves
del laboratorio son fixtures que viven en archivos del repo; `ZTNMS_SECRET_KEY` solo existe en el `.env`, no versionado).

> **Historia:** el HANDOFF anterior (1.947 líneas de notas apiladas por fecha, con estados que se contradicen) se conserva
> íntegro en [`history/HANDOFF-hasta-2026-11-26.md`](history/HANDOFF-hasta-2026-11-26.md). Si algo de aquí contradice a esa
> copia, manda este archivo; si contradice al código, manda el código.

Dónde mirar, por orden: [ESTADO-HITOS.md](ESTADO-HITOS.md) (estado por hito) · [BLOQUEOS.md](BLOQUEOS.md) (lo que espera datos del
usuario) · [DECISIONS.md](DECISIONS.md) (ADR) · [ROADMAP.md](ROADMAP.md) · [REVISION-v0.15.0.md](REVISION-v0.15.0.md) (puertas de
revisión pendientes para Antigravity).

## Política permanente de colaboración (vigente desde 2026-11-26)

- **Claude (Claude Code) es el desarrollador principal:** coordina, implementa, integra, prueba, verifica en Chromium,
  despliega y documenta. Antes lo hacía Codex; el repo no distingue autores en git (todos los commits salen como `macjara`),
  solo los trailers `Co-Authored-By`.
- **Antigravity revisa en lectura** los cambios de seguridad, credenciales, secretos, migraciones, persistencia, concurrencia,
  poller, empaquetado, actualización, arquitectura y diffs transversales de alto riesgo. Para CSS, textos y disposición basta
  la aceptación en Chromium con capturas reales.
- **Rastro para el revisor:** al cerrar cada bloque relevante, un commit descriptivo (qué, por qué, qué se probó) y, si cambia
  el estado de un hito, una nota en `ESTADO-HITOS.md`. Lo que requiera revisión se añade a `REVISION-*.md` con archivos,
  invariantes y evidencia mínima, para que Antigravity no necesite contexto de la conversación.
- **Decisiones ya tomadas (ADR) no se reinterpretan** por cambiar quién las ejecuta. Lo que quedó ambiguo o a medias se
  escribe como tal (aquí o en `BLOQUEOS.md`), no se resuelve en silencio.
- **Un hito a la vez, con plan y aprobación** (CLAUDE.md). Una ronda amplia y autónoma solo existe si el usuario la
  autoriza explícitamente para esa sesión (así fue la «ronda de cierre» del 2026-11-25/26).
- Si la revisión de Antigravity expira o no responde, se registra y la puerta de seguridad queda **pendiente**; no se reintenta
  automáticamente. Sin push no hay revisión externa: ver «Repositorio» abajo.

## Repositorio

- Rama `main`, **sin remoto configurado** (el usuario lo agregará). Cuando exista: `git remote add origin <url>`,
  `git push -u origin main` y `git push origin --tags`. Nunca `git push` sin que el usuario lo pida.
- Versión vigente: tag **`v0.15.2`** sobre `1405fc1` (ninguna llamada saliente con credencial sigue redirecciones HTTP: Zabbix/PRTG,
  motor del asistente y ntfy; ADR-082, adendas finales). `v0.15.0` (`a886ef7`) y `v0.15.1` (`8ad5e67`) conservan el defecto en lo que no
  corrigieron y `v0.14.0` (`730c19e`) no se mueve; ningún tag se re-etiqueta.
- Bundle certificado: `dist/zt-nms-0.15.2-offline.tar.gz` (1 101 922 379 bytes, SHA-256
  `24c21b9f42c42438e3d659551bf376b33efdfe73deb26acb9e16046e1cb9ca80`), construido desde el commit del tag. `make test-install`
  PASS y `make test-upgrade` PASS desde `0.15.1` y desde `0.14.0` (sin migraciones ni instalador nuevos respecto de 0.15.0/0.15.1).
  **Sin certificar:** actualización desde 0.12.0, rollback de versión, interrupción abrupta durante la restauración.
- `ZTNMS_MODULES` de fábrica: `about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting,ai`
  (`make check-env` compara con el `.env`). Cadena Alembic del núcleo hasta `0037`.

## Entornos (2026-11-26)

- **Dev** (`zt-api` :8480, `zt-worker`, `zt-poller`, `zt-trapd`) y **demo** (:8496, proyecto `zt-operator-demo`: `demo-api`, `demo-poller`,
  `demo-worker`) desplegados el 2026-11-26 con `zt-nms:dev` construida desde el tag `v0.15.2` (imagen `sha256:103afc09928f…`; `/health/ready`
  informa «dev (0.15.2)»). Bases, volúmenes, credenciales y módulos (incluido `ai`) intactos; Alembic 0037. Dev y demo **no** ejecutan el
  bundle byte a byte: es la imagen de desarrollo del mismo commit. Laboratorio: `zt-lab-snmpsim`, `zt-lab-cli`, `zt-lab-snmpd-v3`,
  `zt-lab-neo4j`, `zt-lab-topo` (+ `zt-lab-bulk`). Los módulos de la demo no incluyen `datasources` (así estaba antes).
- La BD de desarrollo es `ztnms`; **los tests usan `ztnms_test`**. Algunas pruebas fallidas dejan filas (p. ej. credenciales `tfu-*`).
- Asistente: dev y demo usan `ollama-general` (`llama3.1:8b`, `ZTNMS_AI_NUM_THREAD=8`, red `ia-general_default`; **no se toca el
  contenedor**). No hay nada guardado en `ai_backend_config` en ninguno de los dos: rigen las variables `ZTNMS_AI_*`.
- Levantar y verificar:
```bash
git status && git log --oneline -5
make up                                   # construye y levanta el stack, espera sanos
curl -s -o /dev/null -w "%{http_code}\n" localhost:8480/health/ready   # 200
docker ps --format '{{.Names}} {{.Status}}' | grep -E '^(zt-|demo-)'
.venv/bin/ruff check . && .venv/bin/mypy
.venv/bin/pytest tests/unit -q -p no:cacheprovider    # rápido; la suite completa es larga y se corre por archivo
```
- Chromium: `scripts/test_browser_*.sh` usan `mcr.microsoft.com/playwright/python:v1.49.0-noble` con `--network host`; la CSP
  (`script-src 'self'`) bloquea `wait_for_function` con cadenas (usar bucles en Python). Para la demo se crean usuarios
  temporales y se borran al terminar.
- Laboratorio interconectado (`zt-lab-topo`, ADR-069): `docs/LAB.md`; topología esperada en `lab/topo/generated/TOPOLOGY.md`;
  importación en `lab/import/lab-topologia.{xlsx,csv}`; credenciales previas con `lab/scripts/seed_lab_topo.py`.

## Decisiones vigentes que reemplazan acuerdos anteriores

| Nuevo | Reemplaza | Qué cambia |
|---|---|---|
| ADR-070 | ADR-050 (huella tecleada) | Identidad SSH por confianza en la primera conexión; clave que cambia bloquea y se revisa nodo por nodo. |
| ADR-067 | «actualizar solo coordenadas» | «Importar nodos» = nuevos + actualizar existentes con campos elegibles y vista previa. |
| ADR-068 | nombre de archivo en `sys_name` | `display_name` del operador; el discovery no lo pisa. |
| ADR-063 | administración independiente de POPs | El sitio es un dato del nodo. |
| ADR-069 | enlaces inferidos junto a LLDP | El LLDP borra los inferidos del nodo al guardar vecinos. |
| ADR-045 | ARCHITECTURE §7 original | Fuentes externas configuradas desde la web; no hay `ZTNMS_NEO4J_*` (ARCHITECTURE §7 reescrita 2026-11-26). |
| ADR-081 adendas | — | Motor del asistente configurable desde la web (Anthropic/Ollama/ninguno), MCP de 6 herramientas, `ai` de fábrica. |

## Pendientes y puntos ambiguos

- **Datos del usuario:** M12 (grafo real), M13 (OSPF/MPLS reales), M14 (origen y ~100 hosts), M17 (incidentes reales), M18
  (cobertura), M15 (corpus real y API de Anthropic en vivo), M7b (alcance), Huawei real, ubicación del «Manual de zt-nms».
  Detalle y formato de entrega: [BLOQUEOS.md](BLOQUEOS.md).
- **Sin causa raíz:** `test_cli_collect[ssh]` («the device closed the connection»; Telnet pasa) y el cuelgue no reproducible de
  `test_discovery_catalog` (pasa solo, 6/6). El mensaje de `ztnms check-ready` «database unreachable (ResolutionError)» cuando
  Alembic no reconoce la revisión es engañoso y sigue sin corregirse.
- **Sin revisar por Antigravity:** la ronda de cierre completa; ver [REVISION-v0.15.0.md](REVISION-v0.15.0.md).
- **Límites conocidos del asistente:** la cita se verifica, la redacción no (el guard de afirmaciones rechaza pero no reescribe);
  ninguna llamada a la API real de Anthropic se ha hecho (transporte simulado en los tests).
- Otros pendientes históricos (benchmark de 1 h, trap UDP real, ntfy real, M16 a 1.000 nodos y 24 h) siguen en `ROADMAP.md`.
