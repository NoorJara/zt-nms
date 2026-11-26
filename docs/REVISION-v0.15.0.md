# Paquete de revisión para Antigravity — ronda de cierre y `v0.15.0`

Preparado el 2026-11-26 por Claude (desarrollador principal desde el relevo; ver «Política permanente de colaboración» en
[HANDOFF.md](HANDOFF.md)). **Ninguno de estos puntos ha sido revisado por un tercero.** Según la política, las puertas de
seguridad quedan **pendientes** hasta que Antigravity responda. Está escrito para leerse sin el contexto de la conversación.

**Cómo revisar:** solo lectura. Rango de commits de la ronda: desde `730c19e` (`v0.14.0`) hasta `a886ef7` (`v0.15.0`)
(`git log --oneline 730c19e..a886ef7`); `b44c545` y posteriores son solo documentación. Evidencia de ejecución: `docs/capturas/ai-motor/`,
`docs/capturas/ai-briefing/` (Chromium, 1440 y 390 px) y el resultado de `make test-install` / `make test-upgrade` en
`HANDOFF.md`. Sin remoto en el repo: Antigravity necesitará el árbol local o un bundle de parches (`git format-patch 730c19e..a886ef7`).

Para cada puerta: **qué**, **dónde**, **invariantes que deben cumplirse**, **qué probamos** y **qué NO está probado**.

## 1. Clave de la API del asistente, cifrada en BD (migración 0036) — credenciales
- **Dónde:** `src/ztnms/migrations/versions/0036_ai_backend_config.py`; `src/ztnms/modules/ai/backend_config.py` (`save`, `build`,
  `resolve`, `snapshot`); `core/models.py` (`AiBackendConfig`, fila única `id=1`); `core/secrets_check.py` (`_KINDS` incluye `ai`).
- **Invariantes:** la clave se guarda solo cifrada (Fernet, `ZTNMS_SECRET_KEY`); nunca se muestra, registra ni audita (solo
  `has_secret`); editar con el campo vacío conserva la guardada; **no se reenvía a otro host** si cambia la URL; se borra al
  cambiar de motor; guardar no contacta a nadie («Probar» es una acción aparte); elegir el servicio externo exige
  consentimiento explícito (quién y cuándo) de salida de la evidencia; Ollama nunca usa el proxy corporativo y el externo sí.
- **Probado:** `tests/unit/test_ai_backends.py`, `tests/integration/test_ai_backend_config.py`, `test_audit`, `check-secrets`
  contando `ai`, instalación y actualización reales del bundle.
- **No probado:** ninguna llamada a la API real de Anthropic (transporte simulado); `tool_choice` forzado con historial de
  herramientas, sampling y proxy corporativo sin verificar contra el servicio.
- **Preguntas para el revisor:** ¿el reenvío a otro host se evalúa sobre el host normalizado (puertos, mayúsculas, redirecciones)?
  ¿Algún camino registra el cuerpo de la petición o la cabecera `x-api-key` en caso de error?

## 2. Lectura por API de Zabbix/PRTG desde el servidor (M14, migración 0037) — SSRF y secretos
- **Dónde:** `src/ztnms/modules/discovery/legacy_api.py` (`base_url`, `_urllib`, `fetch_zabbix`, `fetch_prtg`),
  `legacy_routes.py` (permiso `discovery.legacy_fetch`), `legacy_sync.py`; migración `0037_legacy_import.py` (`legacy_import`,
  `legacy_host`, `legacy_item`).
- **Invariantes:** es una petición de red a una dirección que teclea el operador, así que solo **administradores**; solo
  `http`/`https`; sin usuario ni consulta en la URL; se rechazan direcciones link-local, no especificadas y multicast (línea 45);
  el token se usa en la petición y **no se guarda, registra ni audita**; la activación (`legacy.apply`) es explícita, auditada,
  idempotente y crea ítems con origen `manual`.
- **Decisión consciente a revisar:** **no** se bloquean loopback ni rangos privados, porque el origen legítimo (un Zabbix/PRTG
  interno) vive justo ahí. ¿Es aceptable para un endpoint solo admin, o debe haber lista de destinos permitidos?
- **Probado:** `tests/integration/test_legacy_api.py`, `test_legacy_sync.py` con transporte simulado.
- **HALLAZGO CONFIRMADO Y CORREGIDO en `v0.15.1` (2026-11-26):** `_urllib` usaba `urlopen`, que sigue redirecciones: un 301/302
  del origen saltaba la validación de `base_url` y `urllib` reenviaba las cabeceras (token incluido) al nuevo destino. Ahora un
  `HTTPRedirectHandler` rechaza toda redirección y la lectura falla con «el servidor respondió con una redirección; no se
  sigue». Test: `tests/unit/test_legacy_api.py::test_redirects_are_refused_and_the_token_never_reaches_the_target` (servidor
  local real que redirige a otro; comprueba que el destino no recibe nada). **`v0.15.0` conserva el defecto**; su bundle no
  debe usarse para esta función. El mismo patrón estaba en `modules/ai/inference.py` (`_urllib_http`: el opener seguía redirecciones y reenviaba `x-api-key`);
  se corrigió igual y se probó (`test_ai_backends.py::test_model_http_does_not_follow_redirects_nor_forward_the_key`). `alerting/notify.py` (ntfy, `_post`) tenía
  el mismo patrón (reenviaba `Authorization: Bearer` del token ntfy): corregido en `v0.15.2` con
  `tests/unit/test_notify_redirect.py`. Consecuencia operativa: la URL de ntfy debe ser la final (si el servidor redirige
  http→https, hay que configurar la URL https); un 3xx se registra como envío fallido.
- **No probado:** contra un Zabbix o PRTG reales; resolución DNS que apunte a
  link-local tras validar el nombre (la comprobación es sobre IP literal).

## 3. Migraciones 0036 y 0037 — persistencia y actualización
- Cadena del núcleo: 0033 → 0034 (`poller_deadline`) → 0035 (`loop_evidence_indexes`) → 0036 → 0037. 0036 había sido 0034 y se
  renumeró antes de commitear (choque con la existente); `down_revision` verificado.
- **Invariantes:** solo crean tablas/índices nuevos, sin tocar datos existentes; `test_migration_0031` ahora fija la cabeza de Alembic.
- **Probado:** `make test-upgrade` desde `0.13.0-rc.2` y desde `0.14.0` conserva datos y credenciales. **No probado:** desde 0.12.0,
  rollback (no hay `downgrade` probado en bundle).

## 4. Instalador, `ZTNMS_MODULES` de fábrica y `check-secrets` — empaquetado/actualización
- **Dónde:** `packaging/install.sh` (patrón de «valores por defecto anteriores», línea ~25; reescritura en ~138-148),
  `.env.example`, `scripts/test_install.sh`, `scripts/test_upgrade.sh`, `tests/e2e/test_installed.py`.
- **Invariantes:** si el `ZTNMS_MODULES` del servidor es exactamente un valor por defecto de una versión anterior, pasa al nuevo
  (con `ai`); si fue personalizado, **se conserva** y se avisa. Cada versión que cambie el valor de fábrica debe ampliar el patrón.
- **Cambio de contrato:** `ztnms check-secrets` añade el tipo `ai` a su salida JSON; los scripts de prueba ya toleran tipos nuevos
  (el primer intento de `make test-install` falló justo por una comparación exacta).
- **Pregunta:** ¿hay consumidores externos del JSON de `check-secrets` que se rompan con una clave nueva?

## 5. Redirección tras el login — autenticación
- **Dónde:** `src/ztnms/web/routes/auth_pages.py`. Si el destino es `/` y `ZTNMS_AI_BRIEFING_ON_LOGIN` está activo, redirige a
  `/m/ai/briefing?login=1`.
- **Invariantes:** solo se aplica cuando `next == "/"` (no sustituye un `next` pedido por el usuario) y no abre redirección a
  hosts externos. **Probado:** `test_web_auth`, e2e instalado. **Revisar:** que `next` sigue validándose como ruta local.

## 6. Resumen de inicio y MCP (6 herramientas) — filtrado por permisos
- **Dónde:** `modules/ai/briefing.py`, `mcp_tools.py` (`node_status`, `topology_neighbors`, `sql_query`, `docs_search`,
  `mib_lookup`, `event_search`), `grounding.py`.
- **Invariantes:** todas de solo lectura; `sql_query` solo consultas con nombre; el resumen se filtra por rol/permiso y no incluye
  series internas (`origin != "internal"`); cada punto cita evidencia. **No probado:** fuga entre sitios/roles con datos reales.

## 7. Hallazgos de la propia ronda (para que el revisor no los redescubra)
- Una primera construcción de 0.15.0 se **descartó antes de entregarse**: el resumen de inicio marcaba como anómalas las series
  internas `system.db.*` y el isolation forest no aislaba el punto evaluado. Se corrigió y se re-etiquetó `v0.15.0` (nunca se
  había publicado). Se repitió toda la certificación.
- Sin causa raíz: `test_cli_collect[ssh]` y el cuelgue no reproducible de `test_discovery_catalog`. No relacionados con las
  puertas de arriba, pero conviene una segunda mirada a ambos.

## 8. Resultado de la revisión de Antigravity (2026-11-26)

- **Trabajo:** `job-1795668737334-508752720`, estado `succeeded`, rol `tester`, solo lectura, sobre la copia
  `reviews/current.KkNuAk0i` (commit `81cfc80`, código idéntico al tag `v0.15.2`). 31 llamadas a herramientas, 0 comandos,
  0 errores, 0 denegaciones, 0 archivos modificados. Un intento previo (`job-1795668586400-678243493`) **falló** porque el
  revisor quiso listar un directorio con shell y el puente lo denegó; no produjo informe.
- **Archivos leídos:** los 28 de la copia (los de las seis áreas, `legacy_api.py`, `inference.py`, `notify.py` y sus pruebas).
  Revisión **estática**: no probó resolución ni conexión reales a link-local, ni Zabbix/PRTG/Anthropic reales, ni proxies, ni
  consumidores externos de `check-secrets`. `test_cli_collect[ssh]` y `test_discovery_catalog` no estaban en la copia.
- **Redirecciones y credenciales:** los tres transportes rechazan redirecciones; las pruebas (302/307) demuestran que el destino
  no recibe nada; no encontró filtración de token ni de `x-api-key` en errores, registros ni auditoría. Críticos: ninguno.

| Severidad | Hallazgo | Archivo:línea (copia) | Estado |
|---|---|---|---|
| Alta | `base_url` solo restringe IP **literales**; un nombre DNS que resuelva a link-local pasa | `legacy_api.py:42` | **Corregido en `v0.15.3`** (se valida la IP resuelta y la conexión se fija a ella) |
| Media | PRTG envía el token en la query de la URL (puede quedar en registros de proxies o del servidor) | `legacy_api.py:174` | **Pendiente, fuera del alcance de la POC** (decisión del usuario, 2026-11-26). El código y los datos de PRTG no se tocaron en `v0.15.4`. Lo averiguado: el manual de Paessler documenta `Authorization: Bearer <clave>` además de `apitoken=` (no dice desde qué versión). El trabajo ya hecho (cabecera primero, retroceso a `apitoken` solo ante 401/403, redacción del token en errores, con sus pruebas) **quedó preservado y sin integrar** en la rama `wip/prtg-cabecera-fuera-de-alcance` (commit `cab3bdf`) por si PRTG vuelve al alcance. Mientras tanto, usar HTTPS hacia PRTG: la clave viaja en la URL y puede quedar en el registro de un proxy o del servidor |
| Media | La clave guardada se compara con el destino como texto (mayúsculas, puerto 443 explícito) y obliga a reingresarla | `inference.py:385`, `backend_config.py:97` | **Confirmado y corregido en `v0.15.4`**: `valid_external_url` normaliza (host en minúsculas, sin `:443`) y se normaliza también la fila guardada por versiones anteriores. Otro host o puerto efectivo sigue exigiendo la clave |
| Baja | `notify._post` propaga `HTTPError` (`Notifier.tick()` ya lo captura) | `notify.py:86` | **Cerrado con evidencia** (contrato ya cumplido): `HTTPError` es `URLError`, `tick()` lo captura, no marca el envío como hecho (reintenta) y registra `ntfy_failed` sin URL, tema ni token. Único ajuste en `v0.15.4`: el log incluye el código HTTP (un 3xx indica que la URL redirige). `_post` no se encapsuló, para no ocultar el error al único llamador |

### Evidencia de los hallazgos de `v0.15.4`
- **Clave del asistente:** `tests/unit/test_ai_backends.py` (4 grafías del mismo destino conservan la clave, incluida una fila antigua sin
  normalizar; 5 destinos distintos o puertos inválidos la exigen; normalización de `valid_external_url`). Se comprobó antes de corregir que
  las grafías fallaban.
- **ntfy:** `tests/integration/test_ntfy.py::test_a_redirecting_ntfy_url_fails_visibly…` (307 a través de `Notifier.tick()`: el destino de
  la redirección recibe 0 solicitudes, el estado no se marca como enviado, el log trae `HTTPError` y 307 pero ni el token ni la URL de destino).
- **Historia de `v0.15.4`:** una primera versión incluía PRTG; al excluirlo del alcance se rehízo desde `3e1c5f1` (el tag local, nunca
  publicado, se recreó). La rama `wip/prtg-cabecera-fuera-de-alcance` conserva esa primera línea.

