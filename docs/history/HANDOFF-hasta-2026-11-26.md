> **Archivo histórico.** Copia íntegra de `docs/HANDOFF.md` al 2026-11-26, antes de recortarlo. Las notas están apiladas por fecha y algunas se contradicen (p. ej. «demo no conectada»); manda la más reciente y, sobre todo, el repo. El estado vigente está en `docs/HANDOFF.md` y `docs/ESTADO-HITOS.md`.

# Traspaso de zt-nms (actualizado 2026-11-26)

Resumen operativo para continuar sin rehacer trabajo. **No contiene contraseñas, tokens ni el contenido de `.env`**: las credenciales y claves del laboratorio son fixtures que viven en archivos del repo (se nombran, no se copian) y `ZTNMS_SECRET_KEY` solo existe en el `.env` (no versionado).

> **Reloj de la cabecera desplegado (2026-11-23):** imagen `zt-nms:dev` reconstruida y recreados solo `zt-api` (dev :8480) y `demo-api` (demo :8496); poller, worker, BD y volúmenes intactos. Dev comprobado en Chromium (1440 y 390 px, `docs/capturas/reloj-deploy/`). Demo comprobada también con un viewer temporal (creado y borrado), 1440 y 390 px, sin desbordamiento ni errores de JavaScript.
> **Demo, poller y worker (2026-11-24):** estaban `unhealthy` porque corrían una imagen anterior (migraciones hasta 0034) con la BD en 0035; `ztnms check-ready` muestra «database unreachable (ResolutionError)» cuando Alembic no reconoce la revisión (mensaje engañoso, pendiente de corregir). Se recrearon solo `demo-poller` y `demo-worker` con `zt-nms:dev` (incluye el backoff de M16); quedaron `healthy`, datos y volumen intactos (4 nodos, 235 ítems, 21 usuarios, esquema 0035).
> **Mensaje de `check-ready` desplegado (2026-11-24, `73748bb`):** imagen `zt-nms:dev` reconstruida y recreados `zt-api`, `zt-poller`, `zt-worker` y `zt-trapd` (dev) y `demo-api`, `demo-poller` y `demo-worker` (demo); las 7 `healthy`, base, backup y volúmenes intactos. Los de dev corrían imágenes anteriores, así que dev también recibió el backoff de M16.
> **Chromium contra las instancias desplegadas (2026-11-24):** reloj y asistente operacional en dev :8480 y demo :8496, a 1440 y 390 px: 4 comprobaciones de reloj y 42+42 del asistente, 0 fallos (capturas en `docs/capturas/verif-final/`). Usuarios temporales borrados.
> **M15 agente + MCP (2026-11-24, ADR-081; desplegado, ver la nota «M15 estado actual» más abajo):** cliente de inferencia (Ollama), servidor MCP de solo lectura (`node_status`, `topology_neighbors`, `sql_query` con consultas con nombre) y agente que cita evidencia. El Ollama real de la VM (`ollama-general`, `llama3.1:8b`, solo en la red `ia-general_default`, `172.18.0.2:11434`) *(al escribir esta nota no era alcanzable desde los contenedores de zt-nms; ya lo es, ver «M15 estado actual»)*. Ajustes: `ZTNMS_AI_ENABLED`, `_BACKEND=ollama`, `_OLLAMA_URL`, `_MODEL`, `_TIMEOUT_S`. Prueba: `scripts/ask_agent.py`.
> **zt-api de dev conectado al Ollama (2026-11-24):** `zt-api` unido a `ia-general_default` con `docker-compose.ollama.yml`; opt-in `make up OLLAMA=1` (*desde 2026-11-25 ya no hace falta: `make up` lo une solo*). Verificado con el modelo real desde el contenedor: `llm:llama3.1:8b`, 3 herramientas MCP, «Datos insuficientes» para un nodo inexistente. *(La demo se conectó después.)* Hubo una regresión de unos minutos (zt-api reiniciándose por `httpx` ausente en la imagen), ya corregida.
> **Selector «Motor» en la vista del asistente (2026-11-24, `98efc33`):** reglas o modelo local; la opción del modelo sale deshabilitada y explicada si no está configurado; el botón avisa mientras espera. Desplegado en dev (:8480); *(la demo se actualizó y conectó después)*. Chromium a 1440 y 390 px: con el modelo real 14/14 (`tests/browser/ai_model_flow.py`), sin modelo configurado 5/5 y con modelo inalcanzable 9/9 (`scripts/test_browser_ai_nomodel.sh`); capturas en `docs/capturas/ai-modelo/`. **Límite visto:** la cita se verifica, la redacción no (una afirmación del modelo dijo «El nodo 860» sin que ese número esté en la evidencia).
> **v0.14.0 certificada para instalación limpia y actualización desde 0.13.0-rc.2 (2026-11-25).** Bundle `dist/zt-nms-0.14.0-offline.tar.gz` (1 101 832 120 bytes, SHA-256 `94edae72e2ef55d2e38c4bebe16597c7bcb63e484b8bc711eb01d8f63b29f9c1`), construido con `scripts/build_bundle.sh` **desde el commit del tag** (`730c19e`, en un worktree desechable; el manifiesto lo registra), no desde `main` (que tiene encima `a8a9b23`, la versión `dev (0.14.0)` de las imágenes de desarrollo, que no cambia el comportamiento de un release). `make test-install VERSION=0.14.0`: **PASS** (instalación sin internet, respaldo programado, borrado del servidor y restauración con la misma clave; 4 servicios descifran lo restaurado; `/health/ready` `0.14.0`). `make test-upgrade OLD=dist/zt-nms-0.13.0-rc.2-offline.tar.gz VERSION=0.14.0`: **PASS** (datos sembrados en rc.2 conservados, credenciales SNMP/CLI descifradas por api/worker/poller/trapd, el token ntfy solo llega al worker, respaldo previo a la migración). Entornos aislados `zt-test-*` eliminados al terminar. **Elegí rc.2 y no recuperar 0.12.0** porque rc.2 es la única línea con bundle, instalación limpia y restauración verificadas, y el entorno histórico de 0.12.0 con su clave sigue sin existir. **Sin certificar:** actualización desde 0.12.0, rollback de versión, ensayo de interrupción abrupta durante la restauración. **Límite importante:** el `ZTNMS_MODULES` de fábrica (`.env.example`) **no incluye `ai`**, así que la instalación certificada no ejercita ni activa el asistente de M15; hay que añadir `ai` a mano. Ese módulo no se probó dentro del bundle.
> **v0.15.0 certificada (2026-11-26).** Tag `v0.15.0` sobre `a886ef7`; bundle `dist/zt-nms-0.15.0-offline.tar.gz` (1 101 922 849 bytes, SHA-256 `38adf21760189f46ed764a9dc36e9e14ba82229e08247e68ccec575111747495`), construido con `scripts/build_bundle.sh` desde `HEAD` = el tag. `make test-install VERSION=0.15.0`: **PASS** (sin internet, respaldo programado, restauración sobre servidor borrado con la misma clave, 4 servicios descifran, `/health/ready` `0.15.0` con `ai` en los módulos, y el asistente con reglas, el resumen de inicio, el MCP de 6 herramientas y la pantalla del motor ejercitados dentro del producto instalado). `make test-upgrade` desde `0.13.0-rc.2`: **PASS** (el instalador movió el valor por defecto de `ZTNMS_MODULES` a la lista con `ai`) y desde `0.14.0`: **PASS**; datos y credenciales conservados, migraciones 0036 y 0037 aplicadas. Una primera construcción de 0.15.0 se **descartó antes de entregarla** (el resumen de inicio marcaba como anómalas las series internas `system.db.*` y el isolation forest no aislaba el punto evaluado); se corrigió, se re-etiquetó `v0.15.0` (nunca se publicó ni se entregó) y se repitió toda la certificación. El primer intento de `make test-install` también falló por la propia prueba: comparaba el JSON de `check-secrets` con claves exactas y la clave nueva `ai` lo rompía; los scripts ahora toleran tipos nuevos. `v0.14.0` no se movió. **Sin certificar:** actualización desde 0.12.0, rollback de versión, interrupción abrupta durante la restauración. Lo que falta de tu parte: [BLOQUEOS.md](BLOQUEOS.md).
> **Ronda de cierre (2026-11-25/26):** M9 cola NOTIFY; M10 flota y tablas Huawei por texto; M13 interárea y LSP; M14 API Zabbix/PRTG y modo migración; M15 MCP de documentos/MIB/eventos, detectores, resumen de inicio; `ai` de fábrica; deuda de pruebas (detalle en `ESTADO-HITOS.md` y los ADR-042/043/081/082). Causas raíz de lo que no se corrigió: `test_discovery_catalog` no se reproduce solo (pasa 6/6; sospecha de carrera con el worker de desarrollo sobre la misma base); `test_cli_collect[ssh]` falla con «the device closed the connection» usando el `ssh` del sistema bajo un pty (Telnet pasa; no se pudo depurar a mano porque el entorno no permitió ejecutar `ssh`); el demo unhealthy de 2026-11-24 era una imagen anterior con la base ya migrada (se resuelve recreando con `lab/scripts/operator_demo.sh up` después de `make up`).
> **Motor del asistente configurable desde la web (2026-11-25, ADR-081 adenda; `f249244`, `acc9970`, `8abd0fa`; desplegado en dev y demo, migración 0036: `make migrate`).** Pantalla «Motor del asistente» (`/m/ai/settings`, solo admin, enlace desde el asistente): sin modelo, Ollama o API de Anthropic (`AnthropicBackend`, solo biblioteca estándar, HTTPS). Una fila en `ai_backend_config`; sin fila rigen las variables `ZTNMS_AI_*` (dev y demo siguen así, **no hay nada guardado en ninguno**); con fila, la fila las sustituye, incluida «sin modelo». Un solo motor activo; si falla (sin respuesta, 401/403, 404, 429, 5xx, formato) el asistente responde con reglas y lo dice. La clave va cifrada con Fernet, no se muestra ni se audita, `ztnms check-secrets` la cuenta (`ai`), no se reenvía a otro servidor y se borra al cambiar de motor. Guardar no contacta a nadie; «Probar» es una acción aparte. Elegir el servicio externo exige consentimiento explícito de salida de la evidencia (quién y cuándo). Chromium contra la demo (1440 y 390 px, 29 comprobaciones, usuario temporal borrado; capturas en `docs/capturas/ai-motor/`): solo se ejercitaron los rechazos, sin guardar. Tests: `tests/unit/test_ai_backends.py`, `tests/integration/test_ai_backend_config.py`. **Sin probar en vivo:** ninguna llamada a la API real de Anthropic (transporte simulado en los tests); pendiente con una clave real: `tool_choice` forzado con historial de herramientas no declaradas en esa llamada, sampling del modelo elegido (no se envía `temperature`) y proxy corporativo. **El bundle certificado v0.14.0 no incluye esta migración ni pantalla:** cualquier re-certificación debe hacerse después de este cambio (versión nueva).
> **M15 estado actual (2026-11-25).** Agente con modelo + MCP de solo lectura, **desplegado en dev (:8480, `make up` une `zt-api` solo si existe la red `ia-general_default`; `make up OLLAMA=0` lo omite) y en la demo (:8496, `lab/docker-compose.demo.yml`: solo `demo-api` se une a `ia-general_default`)**, ambos con `llama3.1:8b` y `ZTNMS_AI_NUM_THREAD=8`. Con `OLLAMA=0` (o sin esa red) el asistente responde con reglas (el `.env` de dev lleva `ZTNMS_AI_NUM_THREAD=8`; es del usuario y no se versiona).
> - **Hilos (medido, ADR-081 adenda):** con los 32 hilos por defecto del servidor la generación iba a 5–10 tok/s y `llama-server` usaba ~2.600 % de CPU con la GPU (RTX 3050, 32/33 capas en VRAM) ociosa la mitad del tiempo; con `num_thread` 4/8: 25–27 tok/s, ~3–6 núcleos. La misma consulta del agente (PE-RAN-LAB1, demo): **72 s → 30 s**. Causa interna no aislada. Ajuste: `ZTNMS_AI_NUM_THREAD` (0 = que decida el servidor); se envía en cada petición, `ollama-general` no se tocó. Cambiarlo reinicia el runner en la primera petición.
> - **Guard de afirmaciones (`modules/ai/grounding.py`, `32dd658`):** antes de `verify`, descarta las afirmaciones del modelo con cifras que la evidencia citada no tiene, «nodo caído/activo» sin el chequeo de alcanzabilidad correspondiente o una severidad ausente de la evidencia. Rechaza, no reescribe. **Límites:** cifras en letras y paráfrasis fuera de su lista cerrada pasan; el error real («El nodo está caído» citando `up`) se reproduce con el modelo guionado, **no con el modelo real** (3 corridas posteriores respondieron bien). El resumen pone el punto antes de «Además» (`65ac7a6`).
> - **Chromium contra la demo** (viewer temporal, creado y borrado): 14/14 → 15/15 a 1440 y 390 px (`tests/browser/ai_model_flow.py <url> <user> <pass> <dir> <vista> PE-RAN-LAB1`; capturas en `docs/capturas/ai-demo/`, `ai-guard/`, `ai-resumen/`). La prueba no ejercita el rechazo del guard (el modelo no cometió el error).
> - **Pendiente / sin decidir:** herramienta de documentos en MCP, MPLS (sin datos), evaluación con corpus y eventos reales, `make test` completo (sigue sin terminar por causas previas documentadas). Dev y demo comparten un solo runner de Ollama: dos consultas simultáneas se encolan.
> **M16 cerrado a 50 destinos / 60 min (2026-11-24).** Cobertura 100 % (44.160/44.160); cadencia p50/p95/máx 60,86/61,06/61,18 s frente a 61,92/63,72 s (p95/máx) antes. Backoff solo para «sin respuesta SNMP persistente» (ADR-080), anclado a la rejilla nominal. **Abierto:** 1.000 nodos y la prueba de 24 h; causa del p50 ≈ +1 s sin identificar; `make test` completo no termina (cuelgue de `test_discovery_catalog` también en `1e127b8`) y 8 fallos previos documentados en ROADMAP «Pendientes transversales». Sin tag ni bundle.

Etiquetas: **[Verificado hoy]** = comprobado al preparar este documento (git, procesos, contenedores, `/health/ready`, Alembic; no se ejecutó ninguna suite). **[Probado en sesión]** = pruebas realmente ejecutadas antes, con el resultado que se vio. **[Recordado]** = viene de la conversación, no se volvió a comprobar. **[Pendiente]** = no hecho.

## Política permanente de colaboración

- Codex coordina, implementa, integra, prueba, verifica en Chromium,
  despliega y documenta. Antigravity revisa en lectura los cambios de
  seguridad, credenciales, secretos, migraciones, persistencia,
  concurrencia, poller, empaquetado, actualización, arquitectura y
  diffs transversales de alto riesgo.
- Para CSS, textos, iconos, disposición y correcciones visuales acotadas,
  la aceptación es en Chromium con capturas reales. Consultar al revisor
  si el cambio incluye lógica de datos, permisos o seguridad.
- Un trabajo como máximo por bloque, sobre el diff final ya probado.
  Enviar la pregunta, los archivos pertinentes, las invariantes y la
  evidencia mínima. Usar Gemini 3.8 Flash Medium. High se reserva para
  arquitectura o invariantes complejas con autorización explícita.
- Registrar los trabajos expirados y seguir con Codex, sin reintentar
  automáticamente. Si la revisión es una puerta de seguridad, mantener
  esa puerta pendiente. Conservar permisos y configuración del puente.
- Reutilizar las pruebas y capturas válidas. Cerrar un bloque a la vez y
  registrar commit y punto de recuperación. Con menos del 20 % de cuota,
  no encadenar hitos. Registrar uso de Antigravity, motivo, ID, resultado,
  tokens informados y verificaciones de Codex.

## Continuidad del roadmap desde 0df1fd0

- Menú lateral y pausa M11: `93a367d`. Chromium en escritorio,
  teclado y móvil. Se conserva el discovery y la cobertura anteriores.
  Transporte aporta la capa autoritativa mediante Neo4j de solo lectura.
- M12: `847ace2`. Verificado con Neo4j sintético independiente. El
  dueño del grafo debe aportar versión, esquema, índices, cardinalidad,
  cuenta de lectura y pares de sitios con rutas de referencia.
- M13: `41c9f12`. Comparación OSPF de área única y dependencias por
  tramo con fixtures. Operación IP debe proporcionar una captura antes
  y después de una falla conocida para contrastar el cálculo. La
  correlación interárea, MPLS/BGP y de servicios sigue pendiente.
- M14 y M15 tienen recorridos locales y aceptación operativa pendiente.
  El candidato instalable del piloto sigue siendo el de M7b. La
  validación local de estos cambios no actualiza ese artefacto.
- Desarrollo: build, actualización solo de `zt-api` y comprobación
  de Chromium, salida 0. `/health/ready` HTTP 200 en :8480 y :8496.
  La migración existente terminó con 0. `zt-worker` y `zt-poller`
  ya figuraban como `unhealthy` antes del despliegue. Se preservaron
  sus procesos, la demo, las bases y los volúmenes.

## Salud de desarrollo antes de comparar shards M16

`zt-worker` y `zt-poller` reproducían `ResolutionError` y código 1
en `ztnms check-ready` con una imagen anterior a la que usaba la API.
Actualizar únicamente esos dos servicios de desarrollo a
`sha256:baa33687c9e0fc60f45af8cbf36ec9ff99420d8bb7ba25cc4a3b2816cd25ec60`
devolvió ambas sondas a código 0. Los logs confirmaron inicio del
worker y `poller_ready`. No se modificó la demo.

## M16 · Ventana de medición anclada

El arnés fija el primer vencimiento de todos los ítems en el
inicio común. El preflight y el arranque se separan de la ventana
semiabierta. La cola que se completa al final conserva la ronda
en que se admitió. El rastro informa fase, ronda y estado, y
distingue trabajos e ítems programados, admitidos, iniciados,
completados y persistidos. Se comprobó el límite a 60 s con
todos los offsets y ocho pruebas focales, salida 0.

## M16 · Cuatro shards verificados en estrés corto

Dos corridas ancladas de 1.000 destinos completaron 8.000/8.000
muestras, con dos rondas por nodo, cero duplicados y salida 0.
Presupuesto de 16 lecturas y 20 conexiones. En la repetición se
observaron hasta 17 conexiones y p95 de cadencia de 61,40 s.
Se verificó el reinicio con propiedad única y dos muestras por ítem
en una base temporal. Build y despliegue de desarrollo en 0. API,
worker y poller quedaron healthy, con readiness en 200 y la migración
existente en 0. Se conservó la demo, cuyo worker y poller ya figuraban
unhealthy. La próxima prueba de capacidad es la ventana
sostenida, con series temporales de RSS y cola por shard. M16
permanece abierto. [Comparación reproducible](bench/poller-m6.md#confirmación-del-escenario-anclado-con-get-numérico).

## M16 · Preparación de GET SNMP

El perfil global con cProfile produjo tiempos inválidos al atravesar
la ejecución asíncrona. La reproducción síncrona de diez motores y
una resolución numérica por motor atribuyó 61,48 de 62,59 segundos
de CPU a crear el compilador ASN.1. Se mantuvo el flujo de SNMPv3,
las consultas simbólicas y el mecanismo de invalidación de credenciales.
Solo los GET v2c con todos los OID numéricos pasan directamente los
varbinds al generador de mensajes.

Con el arnés anclado y sin perfilador, cuatro shards recogieron
8.000/8.000 muestras con dos rondas por destino, p95 de cadencia
61,65 s, p95 de atraso 2,11 s y cero errores, timeouts o duplicados.
Se conservó el presupuesto de 16 lecturas y 20 conexiones.
El muestreo de CPU por proceso y trabajo queda disponible en el
arnés. La capacidad sostenida y los equipos reales siguen pendientes.

## M16 · Checkpoint de cuatro shards

Cuatro procesos de 250 destinos, cupo 4 cada uno, con el mismo
presupuesto de 20 conexiones. Salida 2 con 3.964/8.000 muestras,
417 destinos sin muestra y cero duplicados exactos o solapamientos
registrados. La cobertura mínima sigue pendiente. Se preservan demo
y volúmenes. Siguiente acción: alinear los primeros vencimientos con
el inicio de la ventana y medir CPU de plan, SNMP y persistencia con
la prueba corta. [Corrida reproducible y comparación](bench/poller-m6.md#comparación-de-cuatro-shards-con-cupo-total-fijo).

## M16 · Medición breve a 1.000 destinos

El preflight completo recibió respuesta de los 1.000 agentes
sintéticos. La medición a 60 s, cuatro ítems por nodo y dos rondas
saturó el pool con cupo 128, salida 1. Con cupo 16 terminó y produjo
1.180/8.000 muestras, p99 de atraso 51,29 s, CPU 99,77 % de un núcleo
y RSS 698,1 MiB. El lanzador terminó 143 y el arnés, que siguió activo,
escribió el resultado 2 tras limpiar sus recursos. Siete unitarias,
plan offline y pre-commit, salida 0. No se corrieron 24 h.

Codex debe comparar con shards en una corrida corta usando la misma
carga. La prueba sostenida requiere superar primero la cobertura del
ensayo corto. [Procedimiento y resultados](bench/poller-m6.md#ensayo-corto-aislado-de-1000-destinos).

## M15 · Asistente operacional (2026-11-23)

**Estado: M15 local implementado y desplegado** en desarrollo (:8480) y
demo (:8496). El módulo `ai` está en `ZTNMS_MODULES` de ambas:
dev `about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting,ai`;
demo `about,snmp,discovery,mibdb,cli,topology,selfhealth,validators,poller,alerting,ai`
(la demo no tiene `datasources`, por eso el asistente dice «transporte
sin confirmar: no se consultó»). Detalle de diseño en ADR-079.

**Despliegue (2026-11-23).** Respaldo privado (modo 600) en
`~/.zt-nms-config-backups/20261123-140150/` (`env.dev`, compose de la
demo, imágenes, volúmenes y conteos previos). Cambios: `.env` de
desarrollo (no versionado) con `,ai` al final; `lab/docker-compose.demo.yml`
con `,ai` (versionado). Se reconstruyó `zt-nms:dev` y se recreó **solo**
`zt-api` y `zt-operator-demo-demo-api-1` (`up -d --no-deps`). Sin
migraciones (ninguna nueva). PostgreSQL, volúmenes y datos intactos
(mismos volúmenes; sin pérdida de filas). **Sesgo conocido:** worker y
poller de dev y de la demo siguen con la imagen anterior (no se tocaron);
el próximo `make up` o `operator_demo.sh up` los recrea con la nueva. Los
`demo-worker`/`demo-poller` ya estaban *unhealthy* antes (43 h); no se
investigó por instrucción.

**Verificación en las instancias desplegadas** (`scripts/verify_ai_deploy.py`,
`scripts/test_browser_ai_live.sh`; capturas en `docs/capturas/ai-deploy/`):
salud 200, ruta, menú, `POST /api/v1/ai/ask` (sin CSRF 403, anónimo 303/401,
campo libre 422), auditoría `ai.ask` con secretos enmascarados, y Chromium a
1440 px y 390 px sin desborde ni errores. Demo con sus datos guardados
(PE-RAN-LAB1: caso con evidencia y caso insuficiente). Desarrollo con su
estado actual: **no tiene nodos de red**, solo el caso de datos
insuficientes; el caso con evidencia y el documento con instrucciones
inerte se hicieron en desarrollo con el fixture temporal de
`tests/browser/ai_seed.py` (retirado al terminar). La demo no tiene
documentos, y por instrucción no se le añadieron: el caso del documento no
se probó allí. El rechazo por permiso se probó en integración (permiso
elevado) y en vivo solo como anónimo/sin CSRF; todos los usuarios actuales
son «lectura» y tienen `ai.view`.

**Falla ajena:** `test_zero_template` (`loop_trap_profiles` no escalar)
falla igual en `1e127b8`; la introdujo `0df1fd0` (correlación de traps M17).
No se modificó.

**Pendiente:** proveedor de modelo local (hoy solo `rules`; el contrato
`engine.Provider` está listo), evaluación con corpus y eventos reales
(validación externa, sin resultados), pantalla para guardar la captura OSPF,
conciliación de documentos contradictorios. Código en
`src/ztnms/modules/ai/{model,safety,tools,engine,assistant}.py`;
pruebas `tests/unit/test_ai_model.py`, `tests/integration/test_ai_assistant.py`,
`scripts/test_browser_ai.sh` (API temporal :8497 con fixture).

## M15 · Anomalías y evidencia

El módulo `ai`, desactivado por defecto, publica una vista y una API
de lectura. Para una métrica gauge explica desviaciones sobre hasta
60 muestras previas de las últimas 24 h. La recuperación extractiva
enlaza páginas de documentos indexados por la búsqueda existente.
Unitarias 2 y PostgreSQL aislado 1, salida 0. Agente con herramientas,
inferencia externa y aceptación con corpus operativo siguen pendientes.

## M14 · Vista previa offline de Zabbix y PRTG

Importar nodos acepta exportaciones JSON locales con fixtures en
`lab/import/`. Mapea IP, nombre y sitio y distingue conflictos,
existentes e inválidos. Confirmar reutiliza el resultado por fila del
importador nativo. Quedan pendientes las equivalencias de monitoreo y
la paridad con 100 hosts representativos. El flujo conserva el
monitoreo existente y trabaja con los archivos guardados.

## M7b · Candidato instalable local 0.13.0-rc.2

Primera línea base instalable del piloto actual, aceptada para
instalación limpia y restauración aislada. El tag local `v0.13.0-rc.2`
se fija al commit del manifiesto. Entre ese commit y `6f4a37f` solo
cambiaron este HANDOFF y el roadmap. Se conserva el bundle existente.

- Artefacto `dist/zt-nms-0.13.0-rc.2-offline.tar.gz`, 1 101 641 567 bytes.
  SHA-256 `e47492a190feddee472a869520b7854f94334902cf0db5ac095e01d424e72610`.
  Manifiesto del commit `e6db9aefa4c79796ae3c728e22d793873e22ee9f` con
  las imágenes exactas. `0959185` incorpora procedencia, `4f0d3ba`
  aísla los recursos y `e6db9ae` conserva permisos de archivos del código.
  El paquete base sigue en 0.12.0. La imagen y el instalador reportan el RC.
  El tar normaliza su metadato desde Git. Falta demostrar identidad
  binaria entre builds con dependencias externas resueltas por separado.
- `rc.1` queda **rechazado como instalable** y se conserva como evidencia. `make test-install` salió
  2 porque un `umask 077` heredado quitó al UID 10001 acceso a
  `alerts/default.yaml`. La prueba de lectura de `rc.2` salió 0, con modo
  664. La verificación de colisión con la versión histórica salió 2 y no
  cambió su artefacto.
- El histórico 0.12.0 pasó SHA-256 (0). Su imagen se creó a las 19:18:35
  del 18-11-2026, con HEAD en `6abf61fa72ac64a6bfdbeb652d79c9df2ad61130`
  según el reflog. El tag `v0.12.0` apunta a `f92b1f8`. El tar carece de
  etiqueta de revisión, por lo que no certifica que ese árbol estuviera
  limpio. Faltan el entorno histórico y su `.env` con la clave original.
  Actualización desde 0.12.0 sin certificar y respaldo previo de esa
  instalación sin ejecutar.
- `make bundle VERSION=0.13.0-rc.2`, checksum externo y
  `make test-install VERSION=0.13.0-rc.2`: 0. El proyecto
  `zt-m7b-rc2` usó el motor Docker temporal `zt-m7b-rc2-engine`, red
  interna `zt-m7b-rc2-isolated`, volumen `zt-m7b-rc2_pgdata` y puertos
  18480 web, 15433 PostgreSQL en loopback y 21162 traps. El motor
  expuso solo su socket Unix. Se comprobó falta de acceso a Internet.
- Instalación limpia y restauración recibieron HTTP 200 de
  `/health/ready`, con migraciones `exited 0`. Una prueba E2E inicial y
  otra posterior pasaron. Se tomó respaldo, se recreó exclusivamente el
  volumen de ensayo y se restauraron usuarios, documento, búsqueda y
  auditoría. El `.env` conservó su contenido byte a byte. API, worker,
  poller y trapd descifraron la credencial SNMP de prueba con cero fallos.
  La actualización y el rollback de versión siguen sin ensayar.
- Se retiró el motor temporal con su volumen y su red. Se compararon IDs
  de API y PostgreSQL, imágenes en uso y nombres de volúmenes antes y
  después. Desarrollo :8480 y demo :8496 conservaron HTTP 200. Espacio
  disponible, 22 832 398 336 bytes en el preflight,
  23 693 103 104 antes del build final y 23 431 249 920 al terminar.
  El presupuesto previo para construir y ensayar fue 12 GiB.
- Antigravity hizo una sola revisión de recuperación con Gemini 3.8
  Flash Medium, `job-1795325001166-620152053`, resultado `succeeded`,
  27 244 tokens. Confirmó las comprobaciones de respaldo no vacío y
  el alcance de limpieza por IDs. Codex verificó que el aislamiento
  depende también del motor separado, porque Compose conserva nombres
  de contenedor fijos. El restaurador todavía descarta el código directo
  de `pg_restore` y evalúa sus diagnósticos. La prueba positiva valida
  la recuperación ensayada. Queda pendiente un ensayo de fallo abrupto
  antes de usar ese procedimiento en producción.

**Verificación posterior del árbol:** `scripts/test_restore_interrupt.sh`
con RC.2 original en motor desechable sin Internet, sustituyendo solo
el restaurador por el del checkout. Interrupción interna 143, servicios
detenidos, restauración completa y readiness en el reintento, ensayo 0.
Siete pruebas del script con doble de Docker pasaron, salida 0. Se
conserva el checksum y el tag del artefacto. El tar anterior conserva su
restaurador. Antigravity `job-1795391089636-753469337`, Gemini
3.8 Flash Medium, expiró sin revisión utilizable ni tokens informados.
La certificación de actualización y el rollback de versión requieren
el origen histórico y su clave. M12 continúa
después con el esquema y la cuenta de solo lectura del Neo4j real y con
pares de sitios de camino conocido para validar la fuente de transporte.

## Topología · Cierre del detalle contextual

El panel existente de nodo devuelve Resumen y hasta diez registros
guardados por pestaña. «Ver todos» abre la pantalla operativa ya
existente. Las pestañas comparten la carga y el error con Reintentar.
Cambiar de pestaña no vuelve a pedir el grafo ni consulta equipos.
El vecino externo muestra su evidencia LLDP y el límite de lo observado.

Pruebas directas: 6 aprobadas (0). Chromium de demo verifica las seis
pestañas de PE-RAN-LAB1, error controlado y reintento, vecino externo
y conservación de pestaña y selección al salir de pantalla completa
(0). Se repitió solo la vista compacta de interfaces a 390 px (0).
Construcción y despliegue (0). Readiness HTTP 200 en :8480 y :8496,
con bases y volúmenes conservados. Imagen
`sha256:262c1821b6931a27c1f1cdc3651d96fea2e2eb33b67baf97812326d1f69d30ad`.
Capturas en `dist/proofs/topology-context/`. Para repetir el alcance:
`ZTNMS_TOPO_CONTEXT=1 ZTNMS_TOPO_WIDTHS=1440,390 bash scripts/test_browser_topology_selection.sh dist/proofs/topology-context`.
Antigravity excluido, sin trabajo ni consumo.

El alcance ampliado queda como mejora futura: filtros, paginación dentro
del mapa y detalle agregado de sitios y enlaces. Topología queda cerrada;
las dependencias para el candidato instalable y para M11–M13 siguen
registradas en el roadmap.

## Topología · Función y ubicación de los equipos

El backend centraliza la clasificación en `topology/classification.py`
y entrega `functional_role`, `role_source`, `location_type` y
`location_name`. El tooltip y Resumen muestran la misma función y
evidencia. El lugar viene del sitio guardado. El nombre del equipo,
la vecindad LLDP y las capacidades genéricas no determinan su función
por sí solos.

En demo, PE-RAN-LAB1 y PE-RAN-LAB2 tienen rol PE guardado.
CSG-ATN-LAB-TXL03 tiene tipo ATN, familia `atn`, modelo Huawei
ATN 910C-B y rol `acceso`. Su catálogo visto incluye base, interfaces,
LLDP, MPLS, óptica y protocolos. Se visualiza como Extensión ATN de
acceso. CSG-ACSR-LAB-TXL04 solo está observado por LLDP y se
visualiza como vecino externo. Los sitios de la demo carecen de
tipo de ubicación registrado. Los casos CSG y ACSR administrados se
cubrieron en unitarias.

Las 24 pruebas afectadas pasaron (0). La prueba estática ahora verifica
que la única inserción HTML recibe fragmentos de las tres rutas fijas
del servidor, con la protección de versión de la selección. Se mantuvo
el renderizado y se conserva la comprobación de recursos locales.
El intento de integración dentro del sandbox falló por permiso de socket
(1); la repetición autorizada usó la base aislada `ztnms_test` (0).
La corrida anterior con salida 143 había registrado PASS a 1440 y
1040 px. El tramo de 390 px se comprobó aparte con salida 0. Chromium
focal de clasificación (0) y capturas en
`dist/proofs/topology-functional-roles/`. Antigravity excluido por
alcance, sin trabajo ni consumo.

Build y despliegue (0). Readiness HTTP 200 en :8480 y :8496, migraciones
y bases en `ok`, con contenedores y volúmenes PostgreSQL conservados.
Imagen `sha256:75a30bfc1d880982cb982368fbc8d8e33c5b8b248e51a17d45730f9363e6530a`.
El siguiente trabajo de M13 depende de evidencia de OSPF real. M12
también requiere el esquema y rutas de referencia del grafo real.

## Topología · Iconos y rutas visuales

La raíz, los sitios, los PE, el ATN y los vecinos externos se distinguen
por su silueta Tabler, tamaño y color. Un aro fino representa el estado
guardado o el horario de recolección. Cada marcador admite una sola
insignia de alertas. El sprite local sigue fijado en Tabler 3.34.1, MIT.

La leyenda diferencia pertenencia, LLDP, inferencia y enlaces resumidos.
Las curvas paralelas se separan simétricamente y los resúmenes muestran
`×N` a partir de los miembros existentes, con los puertos en el detalle.
El triángulo PE-RAN-LAB1, PE-RAN-LAB2 y CSG-ATN-LAB-TXL03 pertenece a la
demo. Las capturas de paralelos y `×2` usan un fixture rotulado que agrega
un enlace solo a la respuesta en Chromium, sin escribir en PostgreSQL.
Capturas en `dist/proofs/topology-markers-final/`. Reproducción:
`bash scripts/test_browser_topology_selection.sh dist/proofs/topology-markers-final`.

Antigravity excluido por alcance visual. Codex comparó las referencias
locales y las capturas. Chromium registró `PASS` a 1440 y 1040 px en
la demo. El lanzador de la corrida completa terminó con 143 al llegar
a móvil. La repetición focal `ZTNMS_TOPO_WIDTHS=390` confirmó la demo
y el estado vacío en desarrollo (salida 0). La prueba estática
`test_topology_frontend.py`
deja 3 aprobadas y 1 fallo (salida 1). Se reprodujo la misma aserción
sobre el JavaScript de `20cfe6f`: el panel inserta un fragmento HTML
servido por la aplicación. Esta comprobación está fuera del ajuste
visual; se conserva la prueba para revisar ese contrato por separado.
Construcción y despliegue (0) en :8480 y :8496 con readiness HTTP 200,
base y migraciones en `ok`. Contenedores y volúmenes de PostgreSQL
conservados. Imagen
`sha256:ccf1a1881c01aa5b5eacc43925efedf23d47f80e16777338a56d3b3050e34482`.

## Topología · Selección, detalle y pantalla completa

El mapa y el panel comparten la selección. Cerrar el detalle quita el
resaltado. Seleccionar un equipo o enlace activa Resumen de inmediato
y muestra carga o el error HTTP. Una respuesta tardía se descarta si
cambió la selección. Escape conserva el detalle. El selector accesible
incluye los enlaces agrupados visibles.

En Chromium, desarrollo (:8480) cubrió inventario vacío y demo (:8496)
cubrió sitio, PE-RAN-LAB1, enlace LLDP directo y agrupado y vecino
externo a 1440, 1040 y 390 px. Se comprobó el cambio de selección,
HTTP 503 controlado, pestañas, navegación global y pantalla completa
con el detalle. La prueba reproduce las respuestas reales de las rutas
con una sesión de operador en memoria y PostgreSQL en solo lectura y
carga los recursos de ambas instancias desplegadas. No crea inventario.
Reproducción del defecto anterior: 1. Focal de Chromium: 0. Integración
(`test_topology.py` y `test_topology_transport.py`): 14 aprobadas (0).
Ruff, mypy, sintaxis y diff: 0. Capturas en
`dist/proofs/topology-selection-2026-11-21/`. Para repetir el recorrido:
`bash scripts/test_browser_topology_selection.sh dist/proofs/topology-selection`.

Tabler Icons 3.34.1 se sirve localmente desde
`src/ztnms/web/static/vendor/tabler/icons.svg` (HTTP 200 verificado).
La versión y procedencia están en el `README.md` adyacente y la licencia
MIT en `LICENSE`. Los marcadores gráficos usan esos símbolos.

Antigravity revisó el diff final por el cambio en el estado asíncrono.
Trabajo `job-1795318370511-620152052`, Gemini 3.8 Flash Medium,
`succeeded`, 29 214 tokens informados, sin acciones denegadas, ediciones
ni comandos. El análisis del JS corroboró el descarte de respuestas
tardías y el uso exclusivo de relaciones existentes. Su cita de líneas
de la prueba no coincide con el archivo. La verificación del recorrido
se apoya en la ejecución de Chromium de Codex.

Construcción y despliegue: 0. Readiness HTTP 200 en las dos instancias,
con base y migraciones en `ok`; se conservaron las bases y volúmenes.
Imagen `sha256:654768f8c974dd265b1803dcb5122429c59d70f536e2367de8d7787833a4b20f`.

## Inicio · Resumen operativo separado de Topología

La vista operativa ya muestra las tarjetas directamente, sin la fila de
enlaces internos ni el bloque de módulos. La cabecera conserva las
acciones por rol. El filtro de interfaces abre su tabla dentro de la
tarjeta y la conserva al refrescar.
Tres pruebas de Inicio pasaron (0). Chromium 131 (0) verificó el
orden, los accesos, el refresco sin grafo y la tabla filtrada a
1440/1040/390 px con los datos de desarrollo y demo en solo lectura.
La primera captura detectó desborde de la tabla en móvil y el pase
final comprobó que el desplazamiento se limita a la tarjeta.
Capturas en `dist/proofs/home-single-view-2026-11-21/`.
Ambas API se actualizaron (0), con readiness HTTP 200 y las bases
intactas. Imagen
`sha256:9f5137c422c9c3ae8abb398820872aa52c25361dcf6f0deec015ab35d05425cf`.

`bfe3575` sustituye la composición histórica con minimapa en Inicio.
La cabecera reúne Importar nodos, Agregar nodo y Ver topología según
permisos y módulos. Inicio solo actualiza los indicadores del
fragmento `/ui/home/panels`. El mapa y su espacio de trabajo siguen en
Transporte → Topología.

- Integración focal: 17 aprobadas (0). El pase final de permisos y
  disponibilidad del módulo tuvo 7 aprobadas (0). Chromium de laboratorio
  (0) verificó el refresco, las solicitudes de Inicio y el recorrido
  conservado de Topología, incluida pantalla completa y detalle.
- Chromium 131 (0) reprodujo el HTML de las dos bases con una sesión en
  memoria y transacciones de solo lectura. Los recursos se sirvieron desde
  las instancias desplegadas. A 1440/1040/390 px, desarrollo (0 equipos)
  y demo (3) actualizaron indicadores sin cargar Cytoscape, el script de
  Topología ni solicitar el grafo. Capturas en
  `dist/proofs/home-operational-2026-11-21/`.
- Construcción, despliegue y migraciones: 0. Readiness HTTP 200 en :8480
  y :8496. Se conservaron contenedores y volúmenes de PostgreSQL.
  Imagen `sha256:543f4f9009380a1c45a5c6515d0cb7e1ce1848223c697163336039b9de0a48ab`.
- Se retomó M12. Esta imagen incorpora `73e7a43` y desarrollo tiene el
  módulo activo. La verificación independiente del grafo ficticio y la
  caché pasó 20 pruebas (0). El contraste en Neo4j real y M13/OSPF esperan
  evidencia de red.

## M13 · Cierre visual histórico de Inicio y Topología

Punto de recuperación de producto `9eb21ce`. Revisadas las seis
referencias locales. Se conserva la identidad de zt-nms y el sprite
Tabler local v3.34.1 con licencia MIT. Inicio organiza el minimapa
jerárquico y los indicadores existentes. «Sitios afectados» cuenta
sitios con al menos un nodo caído según el estado guardado.
Topología reúne búsqueda, filtros, capas, selección y cámara en la
barra superior. El contexto va debajo del mapa y solo muestra pestañas
con contenido. Pantalla completa incluye mapa y contexto; Escape sale
con la selección intacta. El inventario vacío ofrece alta o importación
según permisos y los filtros sin resultados ofrecen restablecerlos.
Pertenencia, enlaces resumidos y relaciones directas conservan
tratamientos distintos. El bloque no cambia qué evidencia recoge la red.

- Chromium focal (0) a 1440/1040/390 px: navegación, paneles, sitio,
  nodo y enlace en pantalla completa, Escape, vacío, filtros y fixture
  sintético de 24 equipos. También pasó el recorrido SSH/Telnet y SNMP
  con fallos parciales del laboratorio. Integración focal: 17 aprobadas
  (0). Ruff, mypy focal, sintaxis JS y diff check: 0.
- Antigravity `job-1795297417019-718346772`, Gemini 3.8 Flash Medium,
  revisó el diff una vez, sin denegaciones, comandos ni escrituras.
  Confirmó rutas de navegación. Codex contrastó tres observaciones:
  Inicio retorna antes de registrar controles del mapa completo, el
  contexto queda estable ante clics dentro del espacio de trabajo y
  Escape conserva detalle al salir de pantalla completa. Chromium
  probó esos recorridos. El reporte registra una llamada con error.
- Imagen desplegada en :8480 y :8496
  `sha256:bc036fdbbf849886b390dc680c56ebe04d21aa6a78ad41ec6a2e1539be11aa4f`.
  Construcción y despliegue 0, dos migraciones 0 y readiness HTTP 200.
  PostgreSQL y los volúmenes conservan sus identificadores.
- Capturas en `dist/proofs/topology-final-2026-11-21/`. El fixture
  sintético solo intercepta el grafo en su pestaña de prueba.
  Chromium 131 (0) a las tres anchuras también mostró las páginas
  y el grafo guardado de las bases desplegadas (desarrollo 0 equipos,
  demo 3). Para evitar cambiar cuentas o sesiones se reprodujeron las
  respuestas renderizadas con una sesión en memoria y transacciones
  de solo lectura. Los recursos estáticos se sirvieron en :8480/:8496.
- M13 OSPF sigue bloqueado por falta del mismo cambio observado en
  routers reales, incluidos área, coste, vecindades y siguiente salto.
  Queda pendiente validar la composición a densidades operacionales con
  datos reales. El trabajo funcional retomado por separado es M12.

### M12 · Fallos de persistencia de la caché

`73e7a43` aísla la escritura del snapshot con un savepoint. Un error
local conserva la última caché confirmada y permite guardar el resultado
de la conexión, sin cambiar el contrato de lectura de Neo4j. La regresión
provocó un error SQL después de escribir y falló con salida 1 antes de la
corrección. Después pasaron las 9 pruebas focales de caché y fuentes
de datos (0) con Neo4j de laboratorio. Commit de laboratorio pendiente
de despliegue, independiente de la imagen visual instalada. La validación
con el grafo real conserva sus requisitos.

## M13 · Composición de la topología tras comparar referencias

Punto de recuperación `183d011`, base previa `a81a85c`.
Se recuperó el diff visual del reinicio y se inspeccionaron las seis
referencias locales (PNG, JPEG y JPEG XL). Inicio mantiene el minimapa
gráfico y la navegación global queda fuera del canvas. En Topología, el
detalle y las pestañas aparecen debajo del mapa. Las pestañas de nodo
reflejan catálogo, interfaces, alertas, vecindades y muestras disponibles.
El encuadre jerárquico se ajusta a las filas visibles y al ancho del mapa.
Pertenencia y resúmenes entre grupos llevan trazos distintos de las
relaciones directas. La selección conserva sus extremos al cambiar de
pestaña y se descartan respuestas de selecciones anteriores.

Chromium focal (0) con base efímera y simuladores: minimapa, detalle,
ausencia de pestañas vacías, teclado, filtros, zoom, 1440/1040/390 px,
LLDP SSH/Telnet y lectura SNMP separadas. Capturas bajo
`dist/proofs/topology-2026-11-21/`, fuera de `/tmp`. Integración
`test_topology.py` y `test_topology_transport.py`: 14 aprobadas (0).
Ruff, mypy focal, sintaxis JavaScript y diff check: 0.
Antigravity Gemini 3.8 Flash Medium revisó `DELTA.diff`
(`job-1795295748704-718346771`): una lectura, cero denegaciones,
comandos o escrituras. Revisó pestañas, selección rápida y redimensionado,
sin señalar un fallo concreto. El primer intento
`job-1795295617159-718346770` expiró y no cuenta como revisión.
Construcción y despliegue: 0. Las dos API ejecutan la imagen
`sha256:a2000fcfa594c6efc5e7c81fe9325df1b9cec8d2c9183bd3a1f633c98efd5c0e`.
Ambas migraciones salieron 0 y `/health/ready` devolvió HTTP 200 en
:8480 y :8496, con base y migraciones en `ok`. Los contenedores de
PostgreSQL y sus montajes `zt-nms_pgdata` y
`zt-operator-demo_demo-data` conservaron sus identificadores.
El benchmark de una hora no se volvió a ejecutar. El diff de
`scripts/bench_poller.py` estaba vacío respecto de HEAD al recuperar
y el archivo quedó intacto, con el trabajo en el historial.

Siguiente pendiente funcional de M13: contraste OSPF. El catálogo ya
recoge vecinos y contadores de área. El contraste de caminos y eventos
requiere datos reales autorizados de routers antes y después del
mismo cambio, como se detalla en el roadmap.

Base `a0528ae`. Se inspeccionaron individualmente las cuatro imágenes
de `~/.local/share/zt-nms-references/topology/`: mapa y paneles, mapa
jerárquico, disposición general y Network Mapping. La demo de partida
se capturó en Chromium (0) a 1440/1040/390 px en
`/tmp/zt-topo-visual-deployed/proof.S4N35v`.

`51efde2` concentra selección, capas y cámara en una barra lateral
del canvas (filas agrupadas en móvil). La navegación global se conserva
fuera del mapa y se pliega al entrar directamente desde móvil. «Red»
es una agrupación visual, con trazos tenues distintos de los enlaces
guardados. Los iconos derivan del rol registrado, las insignias cuentan
miembros y alertas y el aro indica disponibilidad. Los nombres completos
se conservan en la información emergente, selector y detalle. El bloque
solo modifica las plantillas y recursos del mapa.

## M13 · Corrección visual del mapa (bloque B)

`150073e` separó el widget compacto y el drawer. Chromium como operador
en ambas instancias (0) verificó Inicio, transferencia de foco y Escape
a 1440/1040/390 px. Primero se preservó el avance funcional en `fd88430`
(agrupación, alertas, frescura y enfoque directo). Antigravity Flash
Medium revisó agrupación y enlaces paralelos por lectura
(`job-1795278736863-596278241`, 24.601 tokens, sin cambios ni pruebas).
Se corrigió después la agregación para que filtrar nunca convierta una
afectación parcial en total. La única revisión nueva se usó en ese diff.

`c7a3742` lleva Inicio arriba de Alertas/Cobertura y mantiene el mapa
completo jerárquico, ancho y delimitado aun sin nodos. Búsqueda dentro
del canvas, filtros/capas/leyenda a la izquierda y zoom/ajuste/centrado/
pantalla completa a la derecha. Selector accesible detrás del botón
«Seleccionar elemento», drawer superpuesto o debajo en móvil. La línea
tenue sitio–nodo solo indica pertenencia. Inicio diferencia telemetría
reciente con cero trabajos («ocioso») de falta de señal, sin modificar
el recolector. Los colores de disponibilidad, alertas y horario
mantienen significados separados.

Corrección final `01a8be5` y `0f6c3db`. El canvas recibe clics en
el espacio entre controles; el drawer se cierra por botón, Escape o clic
exterior. Los enlaces curvos preservan paralelos; en móvil se distribuyen
los niveles en dos columnas. La franja de Inicio mide 338 px a 1440 px
y muestra los nodos principales sin reducir las etiquetas del grafo.

Desarrollo y demo ejecutan la misma imagen
`sha256:78a5628b69bcd7cf71eeca1e9977a0e17c6fd51ee3a072e5d9b13885510d5ad5`.
`make up` 0, `operator_demo.sh up` 0, ambas migraciones 0 y
`/health/ready` HTTP 200. Chromium desplegado (0), operador en ambas
instancias y API sin interceptar: desarrollo vacío con acciones
Agregar/Importar y demo con tres equipos de inventario y dos vecinos
externos. Inicio y Topología a 1440/1040/390 px; navegación con foco,
táctil emulado, Escape y clic exterior, conservación del ancho del
canvas y cero peticiones extra al grafo al buscar, filtrar y ajustar.
Capturas en `/tmp/zt-topo-visual-deployed/proof.rceTfT` y ZIP en
`/tmp/zt-topo-visual-deployed/capturas-topologia.zip`.
19 pruebas focales (0) más caso de telemetría ociosa (1 prueba, 0).
La comparación visual se hizo con la descripción aportada de
Network Mapping.
Después de revisar las capturas, Chromium aislado (0) ejecutó
`ZTNMS_NOC_MAP_SCALE=1 ZTNMS_NOC_SCENARIOS=topology-live
scripts/test_browser_noc.sh /tmp/zt-topo-scale-final`. El caso vivo
repitió SSH/Telnet, SNMP y fallos parciales. Los escenarios sintéticos
interceptaron solo el endpoint del grafo: 100/1.000 nodos listos en
227/429 ms, expandir en 110/155 ms y heap JS de 6,0/9,7 MiB, una
petición de grafo cada uno. Se comprobó parcial vs total y paralelos
en el selector. Log `/tmp/zt-topo-scale-final.log`. La captura de
1.000 evidencia un límite de densidad en cadenas largas: la vista
global necesita zoom o filtros. Tampoco mide la consulta de PostgreSQL. Quedan validación operacional a escala y descarga
incremental de red. M16 no se tocó en este bloque.

## M13 · Evidencia histórica del mapa compartido (`ff70f5a`)

Base de recuperación anterior `cc56bdc` (M16 A cerrado). Inicio y
Transporte → Topología usan la misma plantilla, Cytoscape y API. En el
mapa hay búsqueda que resalta, filtros de alcance y capas de enlaces,
ajuste, centrado de selección, zoom, restauración, pantalla completa
y detalle expandible o redimensionable en escritorio. En móvil, el
detalle queda debajo del mapa. La navegación se puede contraer en la
vista operacional y recuperar con Escape. Buscar, filtrar y mover no
dispara peticiones de grafo. Las acciones LLDP por CLI y puertos SNMP
siguen siendo independientes.

19 pruebas focales (0), incluyendo el filtro y panel de transporte.
Capturas Chromium del laboratorio en `/tmp/zt-m13-map-checkpoint`.
El tour público devolvió la portada y los iframes en Chromium; el
capítulo “Network Mapping” no se pudo inspeccionar. La comparación
visual específica con ese capítulo queda por hacer.

Checkpoint `ff70f5a` instalado en ambas instancias con la misma
imagen `sha256:684cf553a2836e720f4f037f213ebda95eeecd6219af97cb9bcfc6b4a9c31163`.
`make up` y `operator_demo.sh up` devolvieron 0, ambas migraciones 0
y `/health/ready` HTTP 200 en :8480 y :8496. Chromium desde Inicio
como operador temporal (0), 1440/1040/390 px y táctil emulado a
390 px. API sin interceptar: desarrollo vacío y demo con 5 nodos
en el grafo guardado. Capturas y log en
`/tmp/zt-m13-map-deployed/proof.5EoQ6O`. Laboratorio vivo (0) aparte
validó LLDP SSH/Telnet, puertos SNMP y fallos parciales.
Antigravity tester no produjo revisión válida de B. El primer intento
`job-1795277384122-596278239` fue denegado al listar por terminal.
El segundo `job-1795277461198-596278240`, solo lectura, agotó su
plazo sin respuesta. Permisos del puente sin cambios.

Siguiente subbloque: agrupación inicial por sitio y evidencia agregada
sin contar nodos sin verificar como caídos. Luego impacto, frescura y
alertas por fuente, capas restantes, teclado/táctil y medición de
100–1.000 nodos. No hay colectores de enrutamiento nuevos. ROADMAP
registra OSPF primero y las etapas de LDP/MPLS, BGP/MP-BGP y servicios
con criterios y dependencia de fuentes reales.

## M16 · Primer GET y observabilidad (bloque A)

Base `a247d9f`. Reutilizar la hora de reparto ya cerrada (44.160/44.160
muestras, p95 61,92 s, cierre 0). No repetirla. Se añadió caché de
clientes v2c por shard, IP y perfil efectivo con revisión. El límite
inactivo es 128 y el TTL 180 s. Se descarta la sesión por rotación,
revocación, fallo o cancelación. SNMPv3 conserva su cliente fresco.
La ficha añade última comprobación y próxima recolección elegible,
y Sistema → Poller muestra contadores. No hay ICMP ni backoff operativo.
El modelo 1/2/4/8 de la etapa anterior no se trata como señal de
disponibilidad real ni se repite.

Hora nueva de 50, código 0 y limpieza registrada. 44.160/44.160
muestras, 3.000 trabajos sin solapamiento y 2.714 reutilizaciones.
Cadencia 59,92/61,13/61,94 s p50/p95/máx. CPU media del poller 8,54 %
de un núcleo y RSS pico 324,8 MiB. La preparación del GET de un agente
pasó de 907 ms medianos en la primera sesión a 4,09 ms al reutilizar.
Pruebas focales 55 (0), Chromium 0. Capturas en
`/tmp/zt-m16-cache/chromium`. Antigravity revisó el diseño y la caché
(`job-1795271464832-596278237`, `job-1795272734886-596278238`).
Bloque A cerrado en `988423c`. Desarrollo despliega esa versión
(`make up` 0, migración 0); todos los servicios saludables. `:8480`
y `:8496` devolvieron HTTP 200 en `/health/ready`. La demo conserva
su imagen y sus datos. Limpieza de la base, red y contenedor temporal
confirmada por consulta externa. M16 sigue parcial en escala, caché v3
y backoff condicionado a evidencia independiente.
[Resultado](bench/poller-m6.md#reutilización-segura-snmpv2c-y-observabilidad).

## M16 · Variación residual y reparto de arranques

`1e04c9b` aplica un offset estable por IP y carril desde el vencimiento
nominal. Mantiene ancla, prioridad y reservas. La hora de 50 terminó 0,
con 44.160/44.160 muestras y 960 por agente. Cadencia p50/p95/máx.
59,99/61,92/63,72 s, antes 60,14/73,27/85,63. Arranques en 5 s bajaron
de 44 a 9. Todos los intervalos estuvieron entre 55 y 65 s. 240
trabajos sin agente, 3.840 errores de ítem y cero solapamientos.

La traza del sondeo (0) separa resolución, apertura y entrada/salida
UDP sin guardar contenido. En ocho clientes concurrentes, el primer
GET tuvo 2.075 ms medianos de preparación y 1.548 ms del despacho
a UDP, frente a 37 ms de UDP hasta la respuesta. El segundo GET
reutiliza el cliente dentro de la sesión. La caché sigue en diseño
hasta cubrir rotación y SNMPv3. El backoff fue un modelo de 60 ciclos
con tope de 8. SNMP sysUpTime sigue siendo la disponibilidad efectiva
y hace falta una señal independiente antes de activar el backoff.
Silencio repetido y rechazo explícito se distinguen. El silencio
repetido conserva su alerta SNMP sin etiquetar caída física.

El 143 histórico carece de emisor identificado. El control corto y la
hora nueva escribieron `CLEANUP complete` y código 0, mediante tmux
independiente y `--exit-file` atómico después de la limpieza. No se
repitieron las etapas de 8/25. Evidencia en `/tmp/zt-m16-spread`.
Antigravity revisó en lectura el diseño
(`job-1795243169267-596278235`, 18.552 tokens) y el diff de fase y estado
(`job-1795243471527-596278236`, 19.402 tokens). Codex ejecutó las
mediciones y pruebas. Pruebas focales finales: 50 aprobadas, código 0.
Desarrollo ejecuta `90df578` en la imagen
`sha256:2334429d4fa7f328204399017c07eb98df2bc928004438160b673c88472a12a9`.
`make up` y migraciones salieron 0. :8480 y :8496 devolvieron HTTP 200
en `/health/ready`. La demo conservó la imagen previa. La consulta
posterior confirmó la retirada de la base, el contenedor y la red
del benchmark. M16 sigue parcial.
[Comparación y límites](bench/poller-m6.md#hora-comparable-con-arranques-repartidos).

## M16 · Cadencia por vencimientos

Continuación de `618cd84`, `5035c9e` y el sondeo `7760051`.
Resultados recuperados en `/tmp/zt-m16-staged`: 8/25/50 salieron 0/0/2;
sondeos breve y reutilizado 0; captura auxiliar cgroup 1 sin datos.
La hora anterior registró 2.280 trabajos terminados en destinos con
agente (36.480 muestras) y 196 en IPs sin agente (3.136 errores).
No había instrumentación separada de admisión y arranque. Frente a
60 intervalos teóricos faltaron 7.680 intentos en el grupo con agente y
704 en el grupo sin agente. La programación anterior añadía 60 s a la
hora de fin de lectura y esa demora se acumulaba.

La migración 0034 conserva un vencimiento de referencia independiente
de `last_polled_at`. Las filas previas usan la lectura previa como
ancla inicial. Se mantienen reservas y límites y se condensan slots
vencidos en una sola lectura, sin reproducir el historial. El nuevo
benchmark separa pronóstico nominal, admisión, inicio real,
finalización, errores, vencimientos condensados y muestras escritas.
La traza agrega los tiempos de preparación, despacho/respuesta SNMP
en el motor, checkout, SQL y commit en el mismo identificador de trabajo.

53 pruebas dirigidas salieron 0, incluido reloj controlado con una
lectura tardía, reinicio sin ráfaga y reservas frente a timeout.
Antigravity revisó hipótesis (`job-1795236358684-596278233`,
19.434 tokens) y el diff focal (`job-1795236751797-596278234`,
19.686 tokens). Confirmó compatibilidad, coalescencia y fases SQL.
Codex ejecutó las pruebas.

Corrida de 50 nodos durante una hora, sin otros benchmarks.
3.000 admitidos, iniciados y terminados. 44.160/44.160 muestras,
3.840 errores de ítem solo en IP sin agente. Cero vencimientos
condensados y solapamientos por IP. Cadencia p50/p95/máx.
60,14/73,27/85,63 s. El ejecutor devolvió 143 tras escribir el resultado
completo y el resumen. El wrapper no guardó su código. Confirmada la
retirada de la base, contenedor y red temporales.

Pendiente reducir preparación y despacho SNMP, y la variación de
cadencia. M16 sigue parcial. Trazas en `/tmp/zt-m16-deadline`,
[ensayo y fases](bench/poller-m6.md#repetición-de-50-a-60-s-con-vencimientos-persistidos).
Desarrollo ejecuta `e721fe7`. `make up` y la migración salieron 0.
`/health/ready` devolvió HTTP 200 en :8480 y :8496. La demo conserva
su imagen anterior y sus datos. Log en `/tmp/zt-m16-deadline/dev-up.log`.

## Topología · Actualización en vivo por fuente

Desde **Transporte → Topología → Detalle**, abrir un nodo o enlace muestra
evidencia guardada. «Actualizar vecinos LLDP» requiere rol operador y usa
el recolector LLDP de discovery por SSH/Telnet con la configuración
efectiva, lista permitida y revisión de identidad SSH. Devuelve fecha,
fuente y resultado por extremo. Una consulta que falla conserva la evidencia
guardada. El mapa vuelve a solicitar las observaciones después de una
colección correcta, manteniendo el detalle abierto.

«Leer estado de puertos en vivo» llama al validador SNMP sobre las
capacidades del catálogo. Informa el resultado parcial o fallido por
extremo y conserva los valores recibidos. La lectura por sí sola no
escribe vecindades ni altera su fecha. Las políticas de monitoreo y la
selección Zero-Template conservan sus reglas.

Chromium sobre base temporal y simulador interconectado, código 0.
L2 comprobó SSH/22 y Telnet/23 con confirmación LLDP recíproca y lectura
SNMP independiente. L1 comprobó identidad SSH pendiente y fallo SNMP
remoto mientras respondía el local. L4 comprobó rechazo de Telnet y
comparó las observaciones guardadas del extremo fallido antes y después.
Capturas y log en `/tmp/zt-topology-live-proof` y
`/tmp/zt-topology-live-proof.log`. Diseño revisado en lectura por
Antigravity (`job-1795235219694-596278230`, 26.041 tokens).
24 pruebas dirigidas (0). Revisión final focal en lectura
`job-1795235746521-596278232` verificó conservación en fallo CLI y
retención parcial en SNMP. El supuesto sobre `LldpRecord.remote_if` se
descartó al comprobar que la propiedad existe y con el caso recíproco
real. El primer intento de revisión final venció y queda excluido.
Despliegue de `f1c69c6`: `make up` y `operator_demo.sh up` salieron 0,
ambas migraciones salieron 0 y `/health/ready` devolvió HTTP 200 en :8480
y :8496. Ambas API usan la misma imagen
`sha256:b6d028490e12857cce3ae40b1f675d781813ebb657a929554258da89223723e9`.
Logs en `/tmp/zt-topology-live-deploy-{dev,demo}.log`.

## M16 · Ensayo escalonado de 8, 25 y 50 nodos

Benchmark instrumentado en `618cd84` sobre el producto `449829c`.
El bloque de políticas permanece cerrado. Corridas secuenciales de
15, 15 y 60 min, 16 ítems SNMP v2c por nodo a 60 s. La primera
consultó los ocho agentes del laboratorio y las otras repitieron sus
grabaciones con agentes en IP distintas y 2/4 destinos sin agente.
La demo quedó en su propia base y no se reconstruyeron servicios.

| Nodos | Muestras | Cadencia p95 | Errores de ítem | Salida |
| --- | ---: | ---: | ---: | ---: |
| 8 | 1.792/1.920 | 65,09 s | 0 | 0 |
| 25 | 5.008/5.520 | 74,02 s | 416 | 0 |
| 50 | 36.480/44.160 | 75,95 s | 3.136 | 2 |

La hora concluyó sin activar guardas. Código 2 por cobertura de
82,61 %, debajo del umbral del 90 %. Los errores fueron únicamente
de los destinos sin agente. Capacidad libre en la última etapa:
25,97 GiB de RAM y 21,48 GiB de disco como mínimos. La CPU
muestreada del simulador aislado no superó el 4,21 % de un núcleo y
el muestreo no descarta picos. Sondeo SNMP sin DB (0) reprodujo un
aumento de latencia con ocho clientes concurrentes. La consulta a
Docker y PostgreSQL después confirmó que no quedaron recursos del
benchmark. Evidencia en `/tmp/zt-m16-staged`, incluidos los códigos,
y [resumen JSON](bench/poller-m16-results.json).

Antigravity Gemini 3.8 Flash Medium revisó el diseño por lectura en
`job-1795227839543-596278228` (27.875 tokens reportados), sin ejecutar
comandos ni pruebas. Señaló la posible interferencia del PostgreSQL
compartido y el submuestreo de ráfagas de CPU. Revisión de resultados
`job-1795234864394-596278229` (25.055 tokens reportados) confirmó
denominadores y el límite de la cola admitida. No leyó los datos
crudos ni ejecutó pruebas. Codex ejecutó, resumió e integró las
mediciones. Después de retirar la carga, :8480 y :8496 devolvieron
HTTP 200 en `/health/ready`.

Sondeo añadido después de Topología: 96 PDUs a los ocho agentes, sin
DB, código 0. Con ocho clientes concurrentes, p95 del primer GET
4.058,54 ms y del segundo en el mismo cliente 121,86 ms. La captura
quedó en `/tmp/zt-m16-staged/client-reuse.jsonl` y en el resumen JSON.

M16 sigue parcial. Siguiente bloque: medir despacho y recepción UDP y
separar espera del pool y SQL dentro de persistencia, corregir la
cadencia acumulativa y repetir la carga de 50 con el mismo perfil.
[Protocolo y tabla completa](bench/poller-m6.md#ensayo-escalonado-m16).

## Políticas reutilizables · M10 (continuación de a79515d)

- Monitoreo → Qué monitorear (`/policies`) crea y edita políticas con nombre y descripción, selectores del catálogo, intervalos para activaciones nuevas y ventanas semanales de monitoreo y redescubrimiento. La edición muestra nodos vinculados y ventanas anteriores y propuestas.
- Inventario → Importar nodos (`/m/discovery/bulk`) y Agregar nodo (`/m/discovery/nodes/new`) comparten el selector y los diálogos. Crear una política se confirma con «Guardar política reutilizable». El lote y el alta individual exigen confirmación expresa para activar automáticamente después del discovery.
- Inventario → Nodos (`/inventory/nodes`) → seleccionar nodos → Aplicar política a los seleccionados → Revisar aplicación → Confirmar y activar. Vincular hereda las ventanas y deja la selección disponible para futuros descubrimientos. Sin vínculo se hace una sola activación. El catálogo central conserva las credenciales.
- Una excepción del nodo prevalece sobre las ventanas vinculadas. La ficha permite volver a heredar. Los intervalos ya guardados y los ítems desactivados a mano se conservan. Editar los selectores cambia las elegibilidades futuras. Para activar sobre el catálogo ya descubierto, use «Aplicar política» con su vista previa.
- Evidencia recuperada y nueva. La primera ejecución de Chromium salió 1 y no emitió la solicitud de vista previa al seleccionar. Con «Revisar aplicación», el recorrido de creación/cancelación desde CSV, alta manual, asignación a dos nodos, edición modal y conservación de la excepción semanal salió 0 en `/tmp/zt-named-policy-browser-exception`. La ejecución dirigida dio 44 aprobadas (0), y la comprobación focal posterior dio 9 aprobadas (0). Logs en `/tmp/zt-named-policy-final-tests.log` y `/tmp/zt-named-policy-postfix-tests.log`.
- Chromium final salió 0. Asignación a dos nodos con 9 activaciones, primera muestra, reintento con cero nuevas activaciones y edición con excepción semanal vigente. Capturas en `/tmp/zt-named-policy-browser-proof`, log y código en `/tmp/zt-named-policy-browser-proof.log` y `.exit`. La prueba focal del código final dio 3 aprobadas (0).
- Antigravity, revisión de lectura `job-1795221755381-596278227` sin comandos ni escrituras (Gemini 3.8 Flash Medium, 34.135 tokens reportados). Confirmó las inserciones idempotentes y las exclusiones. Su observación sobre activación automática omitía la llamada existente a `apply_bindings` en la etapa de discovery, antes de catálogo.
- Despliegue de `f38c784`. `make up` y `bash lab/scripts/operator_demo.sh up` terminaron con código 0. Ambas migraciones salieron 0. `/health/ready` devolvió HTTP 200 con base y migraciones en `ok` en :8480 y :8496. Las dos API usan la imagen `sha256:ecf0e61cad5e37200600eed83ab2be691a792e94de5cbdd4af6d5d77b02bb66c`. Logs `/tmp/zt-named-policy-deploy-dev.log` y `/tmp/zt-named-policy-deploy-demo.log`.
- Punto de continuación. Conservar el diff de `scripts/bench_poller.py` (SHA-256 `edb32e893da8fc31c60aed712690e61555d78b01089dbda07258101ca092fa46`). M10 continúa parcial por la validación de perfiles y tablas propietarias.

---
## 1. Objetivo del proyecto y criterios de operación y usabilidad
**zt-nms** es un NMS **zero-template** para redes de transporte multi-vendor (PE-RAN, ATN/ACSR, R6K, transporte microondas/óptico, MPLS): se agrega un nodo → se identifica solo → se descubre lo que expone → el operador elige qué monitorear. Esta VM (`ia-rag`) es **solo desarrollo y laboratorio**; el producto se instalará en otro servidor con Docker Compose (bundle offline). Reglas del repo (leer `CLAUDE.md`): sin templates (ADR-024), LLDP solo por CLI (ADR-033/034), CLI solo lectura por lista permitida, SNMP/SSH/Telnet solo contra el laboratorio, no tocar contenedores que no empiecen con `zt-`, sin `docker compose down -v`, sin `git push` sin pedirlo, datos de la empresa fuera del repo. [Recordado]

**Criterios de operación y usabilidad que pidió el usuario:** un NMS «rápido, accesible, preciso e intuitivo» donde la interfaz explique qué hacer y cómo comprobar el resultado.
1. Revisar el recorrido completo antes de modificarlo; buscar la función existente y mejorarla desde su entrada habitual (no sumar pantallas paralelas).
2. **Una función, un lugar principal:** las credenciales SNMP, SSH y Telnet se centralizan en **«Credenciales»**; desde nodos e importación se **eligen o se crean y se regresa al mismo paso conservando el trabajo**; unificar formularios y lógica.
3. Operación **masiva** (cientos de nodos): filtros, selección con alcance explícito, vista previa y resultados por equipo.
4. Flujo acordado: **Importar → Descubrir → Elegir qué monitorear → Verificar muestras**; para actualizar inventario, elegir los campos y ver actual → nuevo antes de confirmar.
5. Interfaz autoexplicativa: nombres claros, acción principal visible, estados comprensibles, ayudas breves junto al campo, opciones avanzadas cuando correspondan; cada error dice qué pasó y qué hacer.
6. Datos coherentes: nombre completo + IP; el **sitio** como dato asociado (ubicar, agrupar, filtrar); misma terminología en inventario, alertas, eventos, topología y exportaciones; legible en distintos tamaños.
7. Rendimiento: reutilizar el catálogo guardado, no repetir consultas a equipos, paginación y trabajos en segundo plano con progreso y resultados recuperables; **medir con lotes representativos**.
8. Cambios completos y acotados; si un ejemplo revela una necesidad general (las coordenadas eran un caso de actualización masiva de campos), atender el alcance; **explicar una contradicción con decisiones anteriores antes de aplicar un cambio incompatible**.
9. Verificar como operador en Chromium desde el menú hasta el resultado final (navegación, textos, selección masiva, cancelación, reintentos, conservación de datos, errores) y reportar resultados reales.
**Criterio de aceptación:** abrir el sistema, reconocer el siguiente paso, operar muchos nodos y verificar qué quedó funcionando con la mínima explicación.

---
## 2. Punto de partida recibido de Claude Code [Verificado al retomar]
- Rama **`main`**, HEAD **`097f0c5`**. Último tag **`v0.12.0`**; `pyproject.toml` sigue en 0.12.0. No se hizo `git push` en esta sesión.
- `git status --short`: solo `?? docs/HANDOFF.md` (el traspaso recibido). No hay cambios de producto sin commitear.
- Commits relevantes (más reciente primero): `097f0c5` identidad SSH por primera conexión (ADR-070) · `da7e521` laboratorio interconectado `zt-lab-topo` (ADR-069) · `7cdcbc0` identificación unificada y tablas sin barra horizontal (ADR-068, migración 0032) · `b2f7bcb`/`c470747` cierre de V1 (`docs/CIERRE-V1.md`) · `6abf61f` resiliencia en el stack vivo · `9996362` actualización masiva de nodos existentes (ADR-067) · `70706bb` nodos simulados de varias familias · `1ad9bf0` migración 0031 · `19ddfda` interfaces por UP/descripción (ADR-066) · `997be1f` OID masivo (ADR-065) · `7835fb7` eventos con detalle.

## 3. Consolidación implementada por Codex (ADR-071, commit `222ff36`)

- **Inventario → Credenciales** reúne las pestañas **SNMP**, **SSH/Telnet** y **Asignar a nodos**. Las URL de gestión y asignación siguen funcionando. El acceso a cada operación se rige por su permiso existente.
- **+ Nueva credencial** abre los formularios compartidos desde el alta y edición de nodos, sus ajustes CLI, importación de nodos nuevos y asignación. Guarda con las mismas rutas, CSRF, cifrado y auditoría. Agrega la opción a los selectores del mismo tipo y la selecciona solo en el que abrió el diálogo. El formulario principal conserva sus valores y archivos. El alta de nodo usa un perfil guardado o heredado. La asignación aplica credenciales ya guardadas y conserva la revisión de identidad SSH.
- Sin migración ni módulos nuevos. El CSV ignorado `lab/import/lab-topologia-huellas-ssh.csv` sigue siendo un artefacto del volumen del laboratorio.

| Comprobación de esta sesión | Resultado | Código |
|---|---|---|
| `.venv/bin/pytest tests/unit -q -p no:cacheprovider` | 491 pasadas | 0 |
| Integración (`test_ssh_trust_first_use.py`, `test_inventory_db.py`, `test_excel_import.py`, `test_import_batch.py`) | 19 pasadas en `ztnms_test` | 0 |
| Chromium vía Playwright 1.49 (`tests/browser/credential_flow.py`) | Menú y tres pestañas, validación SNMP y alta de nodo, cancelación y creación CLI en importación con archivo, texto, protocolo y selecciones conservados | 0 |
| `.venv/bin/ruff check .`, `.venv/bin/mypy`, `git diff --check` | Correctos | 0 cada uno |
| `make up` después de `222ff36` | Imagen de desarrollo reconstruida y los seis servicios saludables. `zt-migrate` salió con 0 | 0 |
| `curl -fsS` a `127.0.0.1:8480/health/ready` | HTTP 200 | 0 |

El recorrido de Chromium se ejecutó sobre una API temporal con el código local y `ztnms_test`. Para repetirlo, ejecutar `python3 tests/browser/credential_flow.py <url> <admin> <contraseña>` en un entorno Playwright con Chromium y una cuenta de prueba. El caso borra las dos credenciales de prueba al terminar.

### Asignación masiva de credenciales (ADR-072, commit `b427d21`)

- La pantalla de asignación conserva filtros y pagina de a 50 equipos. El alcance puede ser la selección de la página o el filtro completo.
- La vista previa muestra actual → nuevo por nodo para SNMP, la lista SSH/Telnet, el método y el puerto. Los campos sin elección se conservan. Cancelar restaura la selección y los valores del formulario.
- Al confirmar se revalidan los valores revisados. Los resultados identifican equipos aplicados, sin cambios y fallidos. El reintento prepara una vista previa solo para los fallidos. Desde los resultados se puede leer y revisar las claves SSH.

| Comprobación | Resultado | Código |
|---|---|---|
| Chromium (`tests/browser/access_flow.py`) | 52 nodos sintéticos en dos páginas. Filtros, selección parcial, cancelación, confirmación y un conflicto reintentado por separado | 0 |
| Chromium (`scripts/test_browser_ssh.sh`) | 24 comprobaciones antes de rotar PE-RAN-LAB2 y 8 después. Bloqueo, alerta, revisión individual y recuperación de LLDP | 0 |
| Integración (`test_ssh_trust_first_use.py`, `test_ssh_hostkeys_web.py`, `test_inventory_db.py`) | 18 pasaron | 0 |
| Integración de las pruebas corregidas (`test_web_cli.py`, `test_web_simplified_forms.py`, `test_web_v2c.py`) | 8 pasaron | 0 |
| Ruff, mypy y `git diff --check` | Pasaron | 0 cada uno |
| Regresión con las exclusiones de la sección 4 | 991 pasaron, 2 omitidas, 11 deseleccionadas, 1 aviso de SQLAlchemy sobre `regconfig`. 26 min 55 s | 0 (`/tmp/zt-access-regression-rerun.log`) |
| `make up` después de `b427d21` | Imagen reconstruida, seis servicios saludables y `zt-migrate` salió con 0 | 0 |
| `curl -fsS` a `127.0.0.1:8480/health/ready` | HTTP 200 | 0 |

El primer intento de integración falló con código 1 por una IP duplicada al preparar dos nodos. Se corrigió el fixture y la repetición pasó. La primera regresión completa salió con código 1 (988 pasaron, 3 fallaron, 2 saltadas, 11 deseleccionadas). Se corrigieron tres pruebas que buscaban el campo de comunidad en línea o confundían el enlace del diálogo con el enlace de edición CLI. Registro inicial en `/tmp/zt-access-regression.log`. Chromium de asignación usó una API temporal con `ztnms_test`. Para recrear el caso de `access_flow.py`, preparar el sitio de prueba `QABULK` con los nodos `Bulk lab 01` a `Bulk lab 52`, SSH y puerto 22, más un nodo de nombre fuera del filtro. El recorrido SSH usó la API local contra desarrollo y el simulador del laboratorio. Capturas en `/tmp/zt-ssh-bulk-shots`. La rotación actualizó la clave del simulador y puede dejar desfasado el CSV de huellas ignorado por Git.

### Actualizar inventario sin redescubrimiento por defecto (ADR-073, commit `406df23`)

Desde **Inventario → Nodos → Importar nodos → Actualizar nodos existentes**,
la confirmación guarda el inventario y mantiene el monitoreo por defecto.
Si cambia la IP de gestión o la credencial SNMP primaria, se puede marcar
«Solicitar redescubrimiento» para encolar `identify` y sus dependientes.
Los resultados distinguen ambos casos. Sin migración, módulo ni cambio de
versiones. El alcance de sitios compartidos, cancelación y reintento siguen
regidos por ADR-067.

- Chromium (`scripts/test_browser_update.sh` sobre una API local y una base
  temporal exclusiva): 29 + 10 comprobaciones y chequeo de base de datos
  correctos, código 0. La confirmación por defecto dejó cero etapas y el lote
  separado con la casilla marcada encoló `identify` y `discover`.
- Integración (`tests/integration/test_node_update.py` y `test_pipeline.py`):
  11 pasaron, código 0. Ruff, mypy y `git diff --check`: código 0.
- Regresión con las exclusiones de la sección 4: 992 pasaron, 2 omitidas,
  11 deseleccionadas y un aviso de SQLAlchemy sobre `regconfig`. Salida 0
  en 26 min 58 s. Registro en `/tmp/zt-update-opt-in-regression.log`.
- Revisión de diseño de Antigravity: `job-1795119872489-281780537` confirmó el
  alcance transitivo de `enqueue` e identificó la falta de cobertura del
  POST sin la opción. Un primer envío encontró una denegación de shell y un
  seguimiento agotó el plazo. La revisión válida usó lectura de archivos.
- Revisión final de Antigravity: `job-1795120858835-583083705`, sin bloqueo
  demostrado. Revisó el diff vigente y la cobertura informada, con cero
  comandos de shell y cero archivos modificados por el colaborador.
- `make up` sobre `406df23`: código 0. `zt-migrate` salió con 0.
  `zt-api`, `zt-db`, `zt-worker`, `zt-poller`, `zt-trapd` y `zt-backup`
  quedaron saludables. `/health/ready`: HTTP 200, código 0.
  `ztnms check-secrets`: código 0. Descifró 6 SNMP, 1 CLI y 1 fuente de
  datos, con cero fallos.
- Los resultados de esta sesión corresponden al código actual y a datos
  sintéticos. Instalación limpia, actualización desde 0.9.0 y restauración
  se probaron en la preparación anterior del bundle 0.12.0. Para V1 sigue
  pendiente definir M7b, reunir los datos reales y preparar un bundle de
  versión distinta, candidato 1.0.0 según `docs/CIERRE-V1.md`.
- El traspaso de la colaboración, los comandos y el historial del puente
  viven fuera del proyecto en `~/.local/share/codex-gemini-pilot/`.

### Indicador de incorporación de nodos (ADR-074, commit `c244e5e`)

Desde **Inventario → Nodos → Importar nodos**, la carga, el mapeo y la
vista previa muestran el paso **Importar**. El progreso pasa a **Descubrir**
cuando cambia la fase. Las pantallas **Elegir qué monitorear** y **Verificar
muestras** marcan su propio paso. Los trabajos de solo creación remiten a
Nodos. La actualización de existentes conserva su recorrido. Sin migración.

- Chromium: 54 comprobaciones, código 0, en una base temporal con API,
  worker y poller. Se verificaron el paso activo, 390 px y dos ítems con
  primera muestra válida. Registro recuperado en `/tmp/zt-onboarding-chromium.log`.
- Antigravity (Gemini 3.8 Flash Medium): el primer trabajo
  `job-1795123004728-603115311` falló. Buscó `review.diff` en minúsculas y
  metadatos Git ausentes. El evento de denegación carece de ruta. El probe
  `job-1795123312656-458561000` leyó `_bulk_progress.html` por ruta absoluta.
  La revisión reanudada `job-1795125106131-883011825` leyó el `REVIEW.diff`
  vigente y devolvió un dictamen útil sin denegaciones, comandos ni ediciones.
  Confirmó el avance según la fase, los enlaces condicionados al lote,
  la rama de solo creación y la cobertura Chromium. Sin bloqueo demostrado.
- La primera ejecución de integración falló con código 1 por interferencia
  en la base compartida. En una base exclusiva pasaron ocho casos y uno
  falló por esperar el texto anterior. Se conservó la comprobación con
  el nuevo texto. Ese caso pasó al repetirlo, código 0.
- Regresión en una base temporal exclusiva con las exclusiones de la
  sección 4: 992 aprobadas, 2 omitidas, 11 deseleccionadas y un aviso de
  SQLAlchemy sobre `regconfig`. Código 0 en 27 min 27 s. Omitidas:
  nodo interno ausente en la base de prueba y grabaciones reales ausentes.
  Registro en `/tmp/zt-onboarding-regression-isolated.log`.
- `make up` sobre `c244e5e` terminó con código 0. `zt-migrate` salió con 0.
  `zt-api`, `zt-db`, `zt-worker`, `zt-poller`, `zt-trapd` y `zt-backup`
  quedaron saludables. `/health/ready` devolvió HTTP 200, código 0.

### Navegación de políticas (ADR-075, commit `9d71e35`)

- **Monitoreo → Cómo recolectar** abre los ajustes de intervalos, espera,
  reintentos y límites del descubrimiento. **Monitoreo → Qué monitorear**
  abre las políticas de activación de capacidades. Los encabezados coinciden
  con el menú. Guardar una política desde un lote enlaza a «Qué monitorear».
  En estas pantallas se usa «Sitio» para ese alcance. Sin cambios de URL,
  permisos o esquema.
- Antigravity (Gemini 3.8 Flash Medium) leyó `policies.html` y
  `monpolicies.html` en `job-1795128602830-703807309`. Propuso un enlace
  directo entre las pantallas. Codex conservó la entrada común del menú y
  comprobó la visibilidad por rol. El primer despacho se rechazó antes de
  generar trabajo por omitir el límite de inactividad.
- Revisión final `job-1795128907020-479038827`: leyó `REVIEW.diff` y
  confirmó destinos, enlace desde el lote y clave interna `pop` intacta.
  Sin bloqueos demostrados, denegaciones, comandos ni escrituras.
- Chromium en una base temporal: tres escenarios pasaron, código 0.
  Administración en escritorio, navegación y cancelación en las dos
  pantallas, y perfil de lectura a 390 px con acceso directo 403 a los
  ajustes de recolección.
- Integración dirigida a políticas de recolección, selección y nodo y a
  revisión de lote: 16 aprobadas, código 0. Ruff, mypy y diff check: 0.
  La última regresión completa sigue siendo la de ADR-074. Para el cambio
  de nombres y enlaces se ejercitaron las rutas y permisos afectados.
- El log de `make up` muestra la reconstrucción y los seis servicios
  saludables. El código de salida de esa ejecución no se pudo recuperar.
  La inspección posterior confirmó `zt-migrate` con salida 0 y los seis
  servicios saludables. `/health/ready` devolvió HTTP 200, con base y
  migraciones en `ok`. La verificación posterior salió con código 0.

---
### Terminología «Sitio» y preparación de la entrega

- `d46f01f`: alta y ficha de nodo, importación y actualización, formularios
  de credenciales y textos de herencia usan «Sitio». Los alias históricos,
  valores del tipo POP, claves de formulario, rutas y exportación se conservan.
  Se siguen reconociendo los prefijos antiguos y nuevos al corregir candidatos.
- Antigravity, Gemini 3.8 Flash Medium, revisó `REVIEW.diff` en
  `job-1795129743131-839626138`. Confirmó claves, alias, tipos y rutas.
  El trabajo previo `job-1795129589677-944694118` no leyó archivos por
  rutas incompletas y no cuenta como revisión.
- Chromium: importación Excel (54 PASS), actualización (60 PASS y
  comprobación de BD) y credenciales (3 PASS, base temporal), todas salida 0.
  Integración dirigida: 20 aprobadas, salida 0 tras adaptar la aserción al
  mensaje de validación nuevo. Ruff, formato, mypy y diff check: salida 0.
  La regresión completa de ADR-074 sigue siendo la última.
- `make up` salió 0. Readiness respondió HTTP 200, base y migraciones en `ok`.
- Las puertas de entrega están en [CIERRE-V1](CIERRE-V1.md#puertas-de-entrega-para-el-otro-servidor).
  El checksum de los bundles históricos 0.9.0 y 0.12.0 pasó (0).
  El empaquetador serializa construcciones y rechaza un tar o checksum existente (2).
  Antigravity leyó el diff y `scripts/build_bundle.sh` en `job-1795129989883-770823828`
  y detectó que publicar primero el tar podía dejarlo sin checksum.
  Codex invirtió el orden y agregó la limpieza del checksum propio si falla
  la publicación. Las pruebas controladas cubren concurrencia, fallo de
  exportación y fallo de publicación. No se construyó un bundle de entrega.
  El ensayo de una hora se recuperó y figura en la sección siguiente. Sigue
  pendiente perfilar el tiempo por nodo. El bundle nuevo requiere definir el
  alcance de V1 y confirmar el origen de una eventual actualización.

### Reconciliación M0–M16 y benchmark M6

- [ROADMAP](ROADMAP.md) separa entrega instalable y evolución. M11 está
  parcial, M12 está implementado con validación de laboratorio, M13–M16
  tienen piezas reutilizables y criterios finales pendientes. M7b proviene
  de ADR-036. Las alternativas de alcance siguen abiertas en [CIERRE-V1](CIERRE-V1.md).
- Corrida de 50 nodos completada el 19 de noviembre de 2026 a las 21:25
  de Santiago, código 0. En 60,2 min persistió 31.760 de 43.200 muestras
  teóricas (73,5 %) con 20,9 s de atraso máximo registrado. El objetivo de
  cadencia quedó pendiente. Evidencia original en
  `/tmp/zt-m6-hour.In9ZIiBP/{run.log,report.md,exit-code}` y resumen en
  [bench/poller-m6.md](bench/poller-m6.md).
- Antigravity (Gemini 3.8 Flash Medium) verificó el aislamiento y distinguió
  los recuentos persistidos y teóricos en `job-1795131320840-716324830`.
  Señaló que la duración de lectura requiere ponderar por trabajos de cada
  ventana. El trabajo inicial `job-1795130761767-697095091` agotó su
  tiempo sin devolver una revisión verificable.
- Diseño M11: clasificar como transporte solo con evidencia vigente del
  puerto. Antigravity leyó `descriptors.py` y `ericsson-minilink-tn.yaml`
  en `job-1795130918981-507998823`. Separó el ifIndex de RF frente a
  los índices de RAU y portadora y señaló el caso de discovery parcial.
  M11 incorpora ese criterio en los enlaces inferidos por descripción.
  Se exige el mismo ifIndex y la misma pasada de discovery para interfaz y
  radio, con el catálogo vigente. LLDP conserva la prioridad.
  Integración dirigida de topología, enlaces por descripción, Fuentes
  de datos, caché, Neo4j de laboratorio y vistas de transporte: 35
  pruebas aprobadas, código 0. Los casos RF usan datos sintéticos.
  Desplegado en desarrollo con `make up` (0). `zt-migrate` terminó
  con 0, los seis servicios quedaron saludables y `/health/ready` dio HTTP 200.

### Mejoras recientes y evidencia

| Mejora y commit | Problema y acción del operador | Estado y evidencia | Límite concreto |
|---|---|---|---|
| Detalle de eventos · `7835fb7` | El resumen perdía contexto. Desde Inicio → Últimos eventos se puede abrir el detalle o filtrar el historial por nodo, tipo y fecha. | Implementado y probado, 26 comprobaciones Chromium. Disponible en el código desplegado. | Las filas históricas muestran solo el detalle que quedó guardado. |
| OID en lote · `997be1f` | Un OID ausente podía confundirse con un fallo. Desde «Ver brechas» se prueban nodos seleccionados y se activan solo las instancias revisadas. | Implementado y probado, 28 comprobaciones Chromium y laboratorio. Migraciones 0030/0031 en el desarrollo actual. | Requiere OID y credenciales válidas por nodo. El resultado depende de las lecturas del lote. |
| Selección de interfaces · `19ddfda` | La activación masiva carecía de alcance por estado y descripción. «Elegir qué monitorear» permite filtrar, revisar y guardar los criterios como política. | Implementada y probada, 27 comprobaciones Chromium antes y después de una caída del laboratorio. Disponible en el código desplegado. | UP selecciona la activación inicial. Las interfaces ya activadas conservan el monitoreo al caer. |
| Resiliencia · `6abf61f` | Faltaba evidencia de recuperación. En desarrollo se comprobó la continuidad de muestras, la recuperación de alertas y «Respaldar ahora» con restauración. | Implementada y probada 20/20 en el stack vivo. Primeras muestras a los 46 s tras reiniciar poller y 51 s tras reiniciar PostgreSQL. | Intervalo de 300 s y equipos simulados. La entrega actual requiere un ensayo de restauración del candidato. |
| Identidad y tablas · `7cdcbc0` | Discovery podía reemplazar el nombre. Nodos, Alertas y Eventos muestran nombre completo e IP; las listas se adaptan a pantallas estrechas. | Implementada, probada y desplegada. 88 comprobaciones Chromium, migración 0032. | Los eventos anteriores muestran los detalles que quedaron guardados. |
| Laboratorio interconectado · `da7e521` | Los simuladores no mostraban un recorrido común de inventario y vecinos. En Topología se pueden revisar los enlaces descubiertos tras importar y confiar en las claves. | Implementado, probado y activo en desarrollo. 44 comprobaciones Chromium, más pruebas unitarias y de integración. | Ocho equipos ficticios. La cobertura de parsers de equipos reales sigue abierta. |
| Identidad SSH · `097f0c5` | La aprobación manual de huellas trababa lotes. Revisar las primeras claves desde el lote y revisar una clave cambiada en la ficha individual. | Implementada, probada y desplegada. Chromium 22 + 8 comprobaciones con rotación en el laboratorio original; flujo de credenciales 24 + 8 en una verificación posterior. | La primera conexión confía en la red. Telnet carece de identidad y las claves cambiadas requieren decisión individual. |
| Credenciales · `222ff36` | Los formularios dispersaban credenciales y podían perder el avance. Inventario → Credenciales centraliza SNMP y SSH/Telnet; el alta y la importación pueden abrir el mismo formulario conservando valores. | Implementada, probada y desplegada. 491 unitarias, 19 de integración, Chromium y readiness tras `make up`. | Permisos vigentes y casos de laboratorio; falta medir lotes representativos. |
| Asignación masiva · `b427d21` | Era difícil ver alcance, conflictos y reintentos. Inventario → Credenciales → Asignar a nodos muestra actual → nuevo y permite reintentar los fallidos. | Implementada, probada y desplegada. Chromium con 52 nodos, conflicto y reintento. Regresión 991 aprobadas con exclusiones y readiness tras despliegue. | Falta medición de aproximadamente 500 nodos; identidad SSH cambiada se revisa por nodo. |
| Actualizar inventario · `9996362`, `406df23` | Los cambios de inventario podían abrir trabajo de discovery. Inventario → Nodos → Importar nodos → Actualizar nodos existentes permite elegir campos, revisar y solicitar redescubrimiento expresamente. | Implementada, probada y desplegada. Chromium 29 + 10 y control de BD, 11 integraciones, regresión 992 aprobadas con exclusiones. | Campos del modelo vigente; los cambios en un sitio compartido requieren confirmación. |
| Incorporación guiada · `c244e5e` | No era claro qué etapa seguía. Importar nodos marca Importar, Descubrir, Elegir qué monitorear y Verificar muestras. | Implementada, probada y desplegada. Chromium 54 comprobaciones, dos primeras muestras y 390 px; última regresión recuperada 992 aprobadas, 2 omitidas y 11 deseleccionadas. | Prueba con base y simuladores; falta verificar la vuelta a operaciones largas en lotes representativos. |
| Configuración de monitoreo · `9d71e35` | El menú confundía ajustes de recolección con selección. Monitoreo ofrece «Cómo recolectar» y «Qué monitorear». | Implementada, probada y desplegada. Chromium en tres escenarios, 16 integraciones, acceso directo 403 para lectura y readiness. | Permisos, rutas y esquema existentes. |
| Terminología de sitio · `d46f01f` | «POP» se usaba para el sitio genérico. Alta, ficha, importación y credenciales usan «Sitio». | Implementada, probada y desplegada. Chromium 54 + 60 + 3 comprobaciones, control de BD, 20 integraciones, readiness 200. | El tipo POP, los alias y formatos históricos siguen disponibles. |
| Protección de bundles · `00349a0` | Una nueva corrida podía sobrescribir la distribución existente. El empaquetador serializa construcciones y protege el archivo y su checksum. | Implementada y probada en desarrollo. Fallos controlados de exportación/publicación y concurrencia, checksums históricos correctos. | El candidato offline nuevo sigue pendiente. |
| Menú compartido · `0aff61e` | En escritorio los grupos requerían clic. Pasar el mouse abre la vista previa; llegar a una opción mantiene el grupo abierto. Clic fija el grupo y el siguiente clic lo cierra. | Implementado, probado y desplegado. Chromium 131.0.6778.33 contra `:8480`, escritorio 1400 px y móvil táctil 390 px. `aria-expanded`, Escape con retorno de foco, clic exterior, Tab, Enter, Espacio, toque y navegación a Nodos. | Hover reservado a puntero mouse en el diseño de escritorio. Navegación móvil comprobada en emulación táctil. |
| Usabilidad y rendimiento de lotes | Recuperar operaciones largas y medir importación/asignación con carga representativa. | Pendiente. El ensayo del poller de una hora tiene su propio informe. | Faltan mediciones sobre los recorridos actuales de aproximadamente 500 nodos. |

**Verificación del menú.** `make up` reconstruyó desarrollo. Chromium
descargó JavaScript y CSS con HTTP 200 y caché desactivada, comparó sus
bytes con el checkout y observó `ba0b75f5d4` → `7acd85d679`. Bitácoras
`/tmp/zt-nav-hover-up.log` y `/tmp/zt-nav-hover-chromium.log`.
El primer intento de la prueba pidió el cuerpo del recurso después de
una navegación. Otro intento apuntó a una parte de la página cubierta
por el submenú. Se corrigieron ambas acciones del verificador.

### Permisos del piloto Work

`pilot.sh work` se adjunta a la sesión tmux existente o lanza `_work`
en la raíz del proyecto. `_work` conserva `workspace-write`, agrega
la raíz de copias de revisión y configura `on-request` con revisión
humana para solicitudes fuera de regla. La consulta de Antigravity
usa el modo de solo lectura sobre su copia.

Lectura, edición, pruebas y checks de pre-commit se ejecutan en el
sandbox. La regla local `.codex/rules/zt-work.rules` del checkout
confiable permite el auxiliar externo
`~/.local/share/codex-gemini-pilot/work-dev` para las operaciones fijas
`health`, `services`, `chromium`, `build`, `stage` y `commit`.
El auxiliar se limita al checkout de desarrollo. La consulta HTTP
apunta únicamente a `127.0.0.1:8480/health/ready`. Chromium usa una
imagen local y prueba ese endpoint. Las verificaciones Chromium con
guiones propios y `make up` siguen por la vía de aprobación.

El build autorizado usa la etiqueta de desarrollo, admite acceso a
repositorios públicos para las dependencias fijadas y corta la red
al empaquetar o ejecutar código del proyecto. Cambiar la receta,
el contexto excluido o las dependencias requiere aprobación aparte. Los commits del auxiliar
requieren mensaje y archivos explícitos, sin enmienda. Se ejecutan
los checks de pre-commit previamente en el sandbox, pues el auxiliar
crea un commit sin ejecutar hooks ni firmar en el host.

La CLI 0.170.0 admite Auto-review, pero su selector envía también
solicitudes sensibles al revisor. Para mantener confirmación humana
en borrados persistentes, destrucción, producción, publicación y
gastos adicionales, las operaciones rutinarias usan la regla acotada
y el resto conserva confirmación humana. Las reglas se cargan al
iniciar Codex. Salir al terminar el trabajo y reabrir con
`pilot.sh work --last`; adjuntarse a la sesión tmux existente conserva
los permisos que ya tenía esa sesión. En el host se verificaron
readiness HTTP, los once servicios saludables y la respuesta de
readiness en Chromium sin instalar una imagen. El parser de reglas
distingue el auxiliar de las invocaciones generales de Git, Docker,
Bash y Python. Las reglas locales exigen aprobación para comandos
directos de publicación y acciones destructivas comunes.

### Bloque visual NOC y recorrido integrado

Base de comparación `fbd6513` más el benchmark pendiente, identificado
antes de tocar el producto. El cambio de `scripts/bench_poller.py` prepara
un benchmark con base/red temporales, carga controlada y telemetría
ponderada. Sigue fuera de este bloque y conserva su diff.

La consola comparte color petróleo, superficies claras, foco visible,
controles y espaciado. Inicio muestra los contadores reales de cobertura,
alertas y salud y ofrece las acciones disponibles por permiso. En el alta
masiva, el formato detallado queda accesible y la tabla se desplaza dentro
de su contenedor. El progreso conserva su última lectura si falla el refresco. Topología mantiene el grafo y agrega un selector nativo
para inspeccionar el mismo nodo o enlace por teclado, con nombres y puertos.

Revisiones de Antigravity, siempre en copias de `pilot.sh review-copy`:

- Flash Medium, `job-1795144763675-596278192`, exitoso. Leyó tres fragmentos
  de Inicio y CSS. Señaló visibilidad de foco, refresco HTMX, estado de
  alertas desactivadas y lectura redundante de medidores.
- Flash High, `job-1795144816176-596278193`, agotó el plazo. No cuenta como
  revisión. El seguimiento acotado `job-1795147348044-596278194` fue exitoso
  con dos lecturas y cero denegaciones. Señaló el bloqueo independiente de
  LLDP por identidad SSH y qué acciones faltan ante carga fallida o grafo vacío.
  La vista conserva los datos ante fallos de sondeo y señala cómo recuperar
  el progreso. La topología vacía remite a filtros y al acceso CLI.
- Flash Medium, `job-1795151105700-596278195`, exitoso con tres lecturas.
  Confirmó el selector, la sincronización con el canvas y el aviso de carga.
  La API ya excluye enlaces cuyos extremos no están en el mapa del grafo.
- Flash Medium, `job-1795151587945-596278196`, exitoso con dos lecturas.
  Contrastó el plan con la matriz y comprobó la separación entre la
  evidencia histórica, actual y pendiente. Revisó coherencia documental.
  Ninguno ejecutó pruebas. Las capturas de Chromium fueron inspeccionadas
  por Codex. El tester recibió únicamente archivos de texto.

**Matriz del recorrido actual.** Codex ejecuta Chromium 131 sobre API,
worker y poller temporales en `:8494`, con una base de nombre aleatorio
en PostgreSQL local. La regresión usa `ztnms_test`. Como la regresión y
el recorrido L2 pueden cambiar el mismo simulador, se ejecutan en serie
mediante `/tmp/zt-noc-lab-topology.lock`. Los recorridos complementarios
solo leen simuladores desde sus bases separadas. El generador verificó
los 14 artefactos, incluido el contenido del Excel. El laboratorio usa el mismo plan de ocho nodos.

| Escenario | Esperado | Observado y resultado | Límite | Evidencia |
|---|---|---|---|---|
| Comparación visual M6 | Navegación utilizable y sin desborde de página | Cinco vistas por revisión y dispositivo. Menú mouse/táctil y Escape. El desborde móvil de Importar pasó de 148 px a 0. Pasó. | Móvil emulado a 390 px. | `before-*` y `after-*`, bitácora Chromium. |
| Alta manual y SNMP M1/M6 | Crear, conservar borrador y distinguir acceso | Alta con perfil v2c guardado y sin CLI. Creación de perfil v3 desde la ficha, IP y sitio conservados. Agente v3 respondió. Comunidad v2c incorrecta y destino sin agente devolvieron ausencia de respuesta. Pasó. | SNMP v2c no distingue por respuesta un destino silencioso de una comunidad incorrecta. | `zt-noc-workflow.log`, `11-snmpv3.png`. |
| Excel y CSV M8 | Mapeo, vista previa, sitio, credenciales y repetición | Ocho filas nuevas desde Excel, cero altas al repetir por CSV. El recorrido adicional comprobó sitio explícito, nomenclatura y corrección antes de confirmar. Cancelar el diálogo de credenciales conserva la carga. Pasó. | `Descartar` elimina la vista previa deliberadamente. Volver desde una vista ya creada a reasignar columnas requiere volver a cargar el archivo. | `1-columnas.png`, `4b-csv-duplicados.png`, `zt-noc-sites.log` (54). |
| SSH M1/M7 | Cancelar, aceptar y conservar revisión individual de claves discrepantes | Pasó. Seis claves nuevas leídas, cancelación individual, aceptación individual y por lote. La huella discrepante bloqueó la autenticación, generó alerta, se revisó aparte y recuperó LLDP. | Se sembró una huella anterior distinta solo en la base desechable. El servidor SSH del laboratorio presentó su clave vigente. | `zt-noc-ssh.log` (24 + 8), `5-clave-cambiada-nodo.png`, `6-clave-cambiada.png`. |
| Telnet y asignación M1/M6 | Éxito/rechazo Telnet y reintento del alcance correcto | Pasó Telnet real en el puerto 23 del Huawei simulado con `display version`, y credencial incorrecta rechazada con error visible. En 52 nodos se comprobó vista previa, cancelación, conflicto y reintento de una fila. | Una persona Huawei y credenciales de laboratorio. Las alternativas y la herencia se conservan en las pruebas de integración. | `12-telnet-ok.png`, `13-telnet-rechazado.png`, `zt-noc-workflow.log`, `zt-noc-ssh.log`. |
| Discovery, selección y muestras M3/M4/M10 | Distinguir completo, parcial, fallido, primera muestra y reinscripción | Pasó. El lote de ocho mostró 246 ítems midiendo. Otra carga mostró un parcial y un fallido y se recuperó de un sondeo HTMX abortado. La selección por UP y descripción incluyó/excluyó puertos y un segundo envío creó cero ítems. El OID ausente se distinguió de timeout y las muestras verificadas fueron posteriores a la activación. | Límite parcial fijado en 12 PDUs. En el ensayo aislado de filtros la caída se inyectó en los datos de prueba. L2 usa lecturas reales del simulador. | `3-importado.png`, `7-muestras.png`, `zt-noc-diagnostics.log` (28 OID), `zt-noc-workflow.log` (21 + 6 interfaces). |
| Topología M7 | Puertos y enlaces del plan; detalle accesible | Cinco enlaces recíprocos y dos vistos desde un extremo. El octavo nodo aparece sin enlaces al mostrar aislados. Detalle de enlace por teclado. Pasó. | Los vecinos se generan por CLI; las lecturas de puerto son SNMP. | `6-vecinos.png`, `8-topologia.png`. |
| Pérdida, caída y recuperación M4/M5/M7 | Distinguir pérdida LLDP de muestra DOWN y validar recuperación | L2 perdió dos vecindades (10 de 12 activas), conservadas como perdidas. El poller reflejó DOWN y el camino L3 siguió operativo. Al subir L2 volvieron 12 vecinos y 7 enlaces sin duplicar tras repetir discovery. Pasó. La base temporal registró dos alertas activas durante la caída. Chromium verificó en el ciclo final la apertura y resolución automática de la alerta del puerto L2 y su línea de tiempo. | L2 modifica ambos fenómenos en el simulador. Se observaron por separado. La lectura DOWN tardó 261 s y la recuperación 241 s después del discovery, con intervalo de 300 s. | `9-enlace-caido.png`, `10-recuperado.png`, `9b-alerta-abierta.png`, `10b-alerta-recuperada.png`. |

Capturas en `/tmp/zt-noc-{proof,workflow,diagnostics,ssh,sites}-current`
y bitácoras `/tmp/zt-noc-{run,workflow,diagnostics,ssh,sites}.log`.
La primera prueba de acceso completo falló por un localizador anidado en el
verificador Telnet. La corrida complementaria corrigió el selector y
comprobó la respuesta de error real. La primera prueba OID usó un enlace
antiguo por IP y se repitió con el vínculo actual del nombre. La fase de
caída inicial se ejecutó dos veces dentro del mismo proceso después de editar
el lanzador durante la espera. Se contabiliza una fase de caída; la base y
el simulador no se compartieron con otras pruebas de escritura.

La primera regresión obtuvo 990 aprobadas, 2 fallidas, 2 omitidas y
11 deseleccionadas. Las dos fallas eran textos de ayuda y herencia antiguos.
Se ajustaron las aserciones al texto actual. La repetición dirigida pasó
ambos casos (código 0, 16,60 s). Regresión final con código 0:
992 aprobadas, 2 omitidas, 11 deseleccionadas y un aviso sobre
`regconfig` en 26 min 56 s. Se excluyó `test_import_volume.py` y se
aplicó `-k 'not cli_collect and not counter_wrap'` tal como en la
regresión anterior. Omitidas explícitas: nodo interno ausente en la base
de pruebas y grabaciones reales ausentes.

El registro de la suite terminó a las 11:09:02 y el recorrido final tomó
el bloqueo de topología a las 11:09:05, hora de Santiago. El primer cierre
salió con código 1 al buscar la alerta: el localizador regex de Playwright
interpretó las barras del puerto como delimitadores. Se cambió por filtros
literales sobre el título y el puerto. El producto quedó igual.
SSH/asignación, diagnóstico/OID e importación por sitios salieron con código 0. El
lanzador complementario salió con 1 por el primer caso OID. Sus fases
de acceso e interfaces pasaron y OID pasó en el lanzador de diagnóstico.

Para repetir y descargar los archivos sintéticos,
ver [LAB](LAB.md#demostración-operativa-aislada),
[Excel](../lab/import/lab-topologia.xlsx) y [CSV](../lab/import/lab-topologia.csv).
**Cierre local.** Interfaz `fbee502`, laboratorio y runner `f257252`.
La corrida final de topología y acceso salió con código 0. Chromium confirmó
la alerta activa al caer L2, su resolución automática al recuperar las
muestras y los eventos de apertura y resolución. Capturas y bitácora en
`/tmp/zt-noc-topology-final` y `/tmp/zt-noc-topology-final.log`.
El intervalo de 30 s solo se aplicó a los dos puertos L2 en la base
desechable. La comprobación de estados anterior y posterior del simulador
fue idéntica.

`make up` salió con código 0 en desarrollo, seis servicios saludables,
`zt-migrate` con salida 0 y readiness HTTP 200. Se verificaron bytes de
CSS y JavaScript servidos y las plantillas instaladas de Inicio, Nodos,
Importación, Progreso, Topología y CLI. Ruff, mypy y `git diff --check`
salieron con código 0. Inventario de prueba en bases separadas.

La verificación habilita preparar un candidato offline de la base.
Quedan el alcance de M7b y las pruebas de instalación, actualización y
restauración del candidato. M11–M16 mantienen sus brechas. Transporte
requiere evidencia de puertos RF, MIB y walks reales. Neo4j requiere el
esquema y caminos reales de referencia. El siguiente bloque funcional
queda pendiente de revisión.

### Alta manual con acceso SSH/Telnet

Bloque cerrado por el operador el 2026-11-20 con la evidencia existente.

`444a247` agrega el bloque visible **Acceso SSH/Telnet** después de SNMP
primaria en **Inventario → Agregar nodo**. Heredar muestra método, puerto,
credenciales y el origen de cada uno. SSH/Telnet reutiliza el diálogo
central con enable opcional. Guardar selecciona la credencial creada y
Cancelar deja la selección y el borrador vigentes. Sin CLI deja fuera
puerto y cadena propios. El puerto se puede dejar en el valor resuelto o
editarlo. Los respaldos se aplican en orden y viven en un desplegable.

Contraste inicial con Antigravity Flash Medium,
`job-1795186762456-596278197`, exitoso. La alternativa de ocultar todos
los campos después de elegir el método ahorraba espacio, pero hacía
difícil reconocer la herencia. Se mantuvo el bloque visible y se mostró
el origen por atributo. El primer intento de revisión del diff
`job-1795186889637-596278198` agotó su tiempo. El seguimiento
`job-1795187919768-596278199` leyó el código del alta y confirmó atomicidad,
descarte en Sin CLI y ausencia de exposición de secretos. El dictamen
del diff `job-1795188087282-596278201` verificó el orden de respaldo.
Señaló que se pasan huecos a `set_chain`. Codex comprobó el contrato
del helper, que descarta huecos y repetidos antes de persistir.
Sin comandos ni pruebas a cargo del tester.

- Chromium `ZTNMS_NOC_SCENARIOS=manual-cli`: **0**. Desde Inventario se
  verificó herencia por sitio, cancelar y crear credencial, conservar IP
  y selección, SSH nuevo con cancelar/aceptar su identidad, Telnet con
  puerto y respaldo, autenticación y LLDP con ambos protocolos. Un
  segundo intento de autenticación Telnet con credencial incorrecta
  mostró el error de consola. La primera ejecución salió **1** por un
  localizador ambiguo entre el atajo de Inicio y el enlace del menú.
  El verificador quedó acotado a Inventario.
- Integración dirigida `test_web_discovery.py`,
  `test_ssh_trust_first_use.py` y `test_web_cli.py`: 15 pasaron, **0**.
  Ruff, mypy y `git diff --check`: **0**. Sin repetir el bloque anterior.
- `make up`: **0**. `zt-migrate`: **0**. Readiness HTTP **200**.
  Se verificaron hashes de los seis archivos de producto en la imagen y
  el estado saludable de los seis servicios de desarrollo.
- Capturas en `/tmp/zt-manual-cli-shots`. Bitácoras
  `/tmp/zt-manual-cli{,-integration,-up}.log`. Las pruebas de acceso
  usaron Huawei simulado y una base temporal exclusiva.

### Laboratorio de operador persistente

Web de desarrollo del ejercicio en `127.0.0.1:8496`, con base
`operator_demo`, volumen propio y credenciales de laboratorio. Los equipos
y sitios ficticios TXL01–TXL06 están en los archivos de carga. El inventario
del ejercicio empieza disponible para practicar altas desde la web.
Las instancias comparten el simulador existente. El lanzador no lo
recrea y el ejercicio de caída requiere una ventana exclusiva.
[Guía, descargas y matriz por módulo](LAB.md#recorrido-manual-en-la-instancia-persistente).

- Configuración Compose, arranque y segundo arranque: código 0.
  Migración 0, cuatro servicios saludables y readiness HTTP 200 en
  8496 y 8480. CSV y Excel descargados coinciden byte a byte con Git.
  Chromium confirmó el ingreso en 8496. Tres pruebas del generador
  aprobaron (0). El recorrido funcional conserva la evidencia previa.
- Antigravity Gemini 3.8 Flash Medium revisó la propuesta
  (`job-1795188938501-596278203`) y el diff
  (`job-1795189213686-596278204`) con lecturas estáticas en sendas copias.
  Comprobó el aislamiento de la base y el estado compartido de L2.
  El primer intento `job-1795188860542-596278202` tuvo una acción
  denegada y se excluye. Codex ejecutó las verificaciones.
- Detalle para una revisión posterior. El archivo privado de alta
  conserva la contraseña temporal original después de su cambio.
  La demo no recibe traps UDP.

### Topología · Distribución y observaciones LLDP

Filtros, disposición y visibilidad tienen grupos independientes.
En escritorio, «Ampliar detalle» coloca el panel a ancho completo y
conserva selección y lectura. En intermedio y móvil, el detalle queda
debajo del grafo. Las tablas conservan el tamaño de letra y los puertos
completos, con desplazamiento horizontal propio y foco por teclado.

El panel de nodo cuenta vecindades activas por par normalizado de
puertos y cuenta por separado las observaciones. Las direcciones
recíprocas se agrupan y se pueden desplegar las filas originales.
Paralelos y observaciones unilaterales conservan sus puertos y
dirección. La lista de vecinos sigue mostrando una observación por fila.

- Prueba de transporte recuperada. Fallaba al comprobar literalmente
  «Ocultar capa de transporte». Se conservó la etiqueta y la prueba
  comprobó que el filtro sigue dejando fuera los enlaces de radio y
  que el panel sigue mostrando su evidencia. Una prueba adicional
  contó inicialmente dos enlaces en vez de tres: el fixture conserva
  PE → D. Se corrigió ese recuento y se verificaron los puertos.
- Regresión dirigida: 20 pruebas aprobadas (0). Chromium 131: seis
  combinaciones aprobadas (0), 1440, 1040 y 390 px en ambas instancias.
  Se comprobó que filtros, teclado, expansión, selección, filas LLDP y
  desplazamiento local funcionan. Codex inspeccionó las capturas.
- En 8496 se usaron datos vivos de la demo. En 8480 se comprobó primero
  su estado vacío real y después se reprodujeron respuestas de la demo
  para grafo y paneles. El último tramo valida presentación, no el
  backend LLDP de 8480. CSS y JS coincidieron byte a byte entre orígenes.
- En la sesión previa se recuperó la imagen ya cargada y ambas migraciones
  habían terminado con 0. El despliegue posterior de la etiqueta final
  registró `make up` 0, `operator_demo.sh up` 0 y readiness HTTP 200
  en ambas, con la misma plantilla y servicios saludables.
- Antigravity Flash Medium analizó captura y código inicial
  (`job-1795195183370-596278213`) y revisó el diff final sin hallazgos
  bloqueantes (`job-1795199202433-596278214`). Solo revisó archivos.
  El primer Chromium salió 1 por un localizador de prueba. El
  verificador final acotó el selector al formulario.
- Capturas, bitácora y huellas en `/tmp/zt-topology-layout/capturas-topologia.zip`.
  La prueba desactivó sus cuentas temporales al terminar.

### M13 · Camino alternativo en el grafo LLDP

Desde Topología, el detalle de un enlace permite excluir sus dos
puertos y buscar otro camino entre sus extremos. El resultado separa
un enlace paralelo directo de un itinerario con nodos intermedios e
identifica los saltos vistos por un solo extremo. Usa las observaciones
LLDP guardadas, sin deducir reenvío de servicio.
[ADR-077](DECISIONS.md#adr-077--2026-11-20--camino-alternativo-observado-en-lldp-m13).

- 31 pruebas dirigidas aprobaron (0). La integración HTTP con filas
  sintéticas comprobó anillo, paralelos, vecinos perdidos y falta de
  alternativa. No alteró los simuladores. Ruff y mypy pasaron (0).
- `make up` y la actualización de la demo terminaron con código 0.
  Ambos readiness devolvieron HTTP 200. Después se verificó el desvío
  desde la sesión de operador de la demo.
- Antigravity Flash Medium contrastó el diseño en `job-1795189319798-596278205`.
  Señaló paralelos, unilateralidad y la diferencia con el reenvío real.
  Los intentos del diff `job-1795189741846-596278206` y
  `job-1795190038687-596278207` agotaron sus plazos y no cuentan.
- Chromium 131, sesión con rol operador en `8496`, comprobó L2 activo
  con ambos puertos UP, perdido con ambos puertos DOWN y activo de
  nuevo con ambos puertos UP. En cada fase abrió el detalle por el
  selector del grafo y comprobó los puertos de L1 + L3. Ambos IDs LLDP
  de L2 se conservaron. Resultado 0. Las primeras corridas del
  verificador salieron 2 por permisos del archivo y 1 por un selector
  que incluía la cabecera de fila. No llegaron a cambiar L2.
- Se reservó el simulador con el bloqueo existente, se confirmó que el
  inventario de desarrollo no usaba las tres IP del triángulo y se
  verificó el estado restaurado. La cuenta temporal quedó desactivada.
  El recorrido conserva los tres nodos de prueba en la demo.
  Evidencia: `/tmp/zt-m13-operator/proof.nhP0Xv`. El ensayo confirma
  adyacencias y estado de interfaces, sin medir tráfico de servicio.
- Revisión final estática de Antigravity Flash Medium
  `job-1795192114047-596278210`, exitosa, dos lecturas y ningún comando.
  Confirmó vecinos activos, exclusión de ambos puertos y alcance del
  texto. Codex ejecutó Chromium y las tres pruebas afectadas (0).
- M13 sigue parcial. Faltan segmentos MPLS con etiquetas y next-hop
  contrastados, pares de sitios y tramos del grafo real, y datos de
  afectación y redundancia de servicios.

### M16 · Estadísticas del poller durante la escritura de una ventana

El acumulador cambia antes del primer await de base de datos. Los
trabajos concurrentes quedan en la siguiente ventana. Si la escritura
falla antes de confirmar, se combinan sumas y máximo de atraso con los
resultados nuevos. Una pérdida de conexión con confirmación ambigua
puede duplicar una ventana de estadísticas al reintentar.

| Escenario | Esperado | Evidencia | Pendiente |
|---|---|---|---|
| Commit demorado y trabajos concurrentes | Dos ventanas conservan muestras, errores, duración y lag | Integración PostgreSQL con commit detenido mediante eventos | Medir cadencia bajo carga. |
| Rollback antes de confirmar | Una ventana combinada conserva suma, promedio y máximo | Integración PostgreSQL que falla antes de confirmar | Confirmación ambigua no deduplicada. |

- 26 pruebas dirigidas del poller aprobaron (0), con Ruff y mypy (0).
  Las pruebas usaron la base de integración y lectores controlados.
  `make up` y la actualización de la demo devolvieron 0. Las
  migraciones finalizaron y ambos readiness devolvieron HTTP 200.
- Antigravity Flash Medium revisó propuesta y diff mediante una lectura
  cada uno, sin ejecutar pruebas (`job-1795190064829-596278208` y
  `job-1795190203872-596278209`).
- El ensayo histórico de 50 nodos registró 31.760 de 43.200 muestras
  previstas. El planificador calcula el vencimiento a partir de
  `last_polled_at`, guardado al terminar la lectura. El siguiente ensayo
  debe separar espera, lectura y persistencia antes de cambiar cadencia,
  conservar el mínimo de CLI y comprobar que el atraso no provoca
  sondeos en ráfaga. No se repitió el benchmark ni se tocó su script.
  [Protocolo y evidencia histórica](bench/poller-m6.md).

### M16 · Medición separada de espera, lectura y persistencia

40 trabajos SNMP y 30 muestras persistidas. Se reutilizaron tres nodos
de ADR-069 y el destino silencioso `172.31.10.118`. El ensayo tuvo
bloqueo exclusivo y PostgreSQL con nombre y ciclo de vida propios.
No modificó enlaces, claves, datos de la demo ni datos operativos.
Las 18 pruebas dirigidas del poller, Ruff y mypy dieron código 0.
`make up` permitió continuar a la actualización de la demo. El
comando compuesto terminó con 143 después al inicializar la demo.
La comprobación independiente terminó 0: ambas migraciones 0,
servicios saludables, HTTP 200 y los dos pollers cargan los nuevos
campos con la misma imagen de desarrollo.

| Escenario | Esperado | Observado y evidencia | Pendiente |
|---|---|---|---|
| 1 cupo con destino mudo primero | Los trabajos válidos esperan el cupo | Medianas espera/lectura/escritura de los válidos 4.238/561/15 ms | Medir carga sostenida. |
| 4 cupos para los mismos destinos | Menos espera y persistencia registrada | Medianas de los válidos 163/1.962/12 ms. El lector consumió más tiempo de pared. | Separar preparación local, latencia y contención antes de extrapolar. |

El guion `lab/scripts/measure_poller_phases.py` salió 0. La primera
ejecución salió 1 porque el OID `ifNumber.0` falta en una grabación,
así que se usaron los ifIndex de los overlays. El JSON por trabajo
quedó en `/tmp/zt-m16-phases/jobs.json`.
[Protocolo y resultados](bench/poller-m6.md#separación-de-fases-en-el-laboratorio).

Antigravity Flash Medium revisó la propuesta y el diff en
`job-1795192908935-596278211` y `job-1795193522269-596278212`.
Validó la separación de fases y la semántica previa de `duration_ms`.
Su estimación de drenado de unos 3 s con un solo cupo no se usa:
el ensayo midió tiempos mayores y forzó tandas, sin medir el
solapamiento sostenido. Codex ejecutó las verificaciones. M16 sigue
parcial y conserva la cadencia y el script pendiente del benchmark.

### M16 · Línea base breve de cadencia

`measure_poller_phases.py --sustained-seconds 135` usó los mismos
cuatro destinos, una base exclusiva y el bloqueo del simulador.
El planificador mantuvo su tick normal de 2 s y el vencimiento
natural de 60 s. Terminó con código 0. Se programaron 12 trabajos y
se persistieron 9 muestras. Los seis intervalos medidos fueron de
61,731 a 62,265 s. La base temporal se retiró al terminar. El producto
conserva su cadencia. M16 sigue parcial, pendiente de medición bajo
carga representativa.
[Protocolo y tiempos por IP](bench/poller-m6.md#línea-base-con-vencimientos-naturales).
Evidencia en `/tmp/zt-m16-phases/sustained.json`.
Antigravity Flash Medium confirmó por lectura de `sustained` el
vencimiento natural (`job-1795199601860-596278216`), sin ejecutar
pruebas. El intento de diff completo `job-1795199437703-596278215`
agotó su plazo y se excluye. Ruff y mypy terminaron con 0.

### M16 · Cuatro fases y reutilización de cupos

- Espera, lectura de red, procesamiento y persistencia se miden por
  trabajo. Se conserva la semántica histórica de `duration_ms`.
  Desarrollo actualizado con `make up` (0), servicios saludables y HTTP 200.
  Las 22 pruebas dirigidas terminaron con 0. Con dos cupos SNMP y
  cuatro tareas, dos entran y dos esperan. En éxito, error, timeout
  simulado y cancelación en curso, el siguiente lector entra sin
  otro tick mientras el segundo cupo sigue ocupado. Las pruebas de
  carril CLI permanecen verdes.
- Laboratorio con cuatro destinos y vencimientos naturales durante
  135 s, código 0. 12 trabajos, 9 muestras de 9 esperadas de agentes
  con respuesta y 3 intentos sin respuesta. Cadencia observada
  61,901–62,014 s para 60 s configurados; CPU 6,779 s y RSS máxima
  128.644 KiB del proceso de prueba. Medianas con respuesta
  espera 94,479 ms, lectura 1.640,791 ms, procesamiento 0,018 ms y
  persistencia 13,536 ms. `/tmp/zt-m16-four-phases.json`.
- Antigravity Flash Medium revisó propuesta y diff en
  `job-1795200568852-596278217` y `job-1795200701995-596278218`.
  La reanudación inmediata comprobada aplica a trabajos admitidos.
  Los que el planificador omite, por ejemplo por cupos CLI o por
  nodo, se reconsideran en un tick posterior. El revisor no ejecutó pruebas.
- «Cómo recolectar» ya define frecuencias por categoría y herencia
  global → sitio → rol → nodo. En general parte de 300 s. Discovery
  usa esa política al sugerir intervalos, y el poller respeta el valor
  guardado por ítem. La vista previa masiva actual modifica flags de
  discovery. Quedan programación semanal, previsión y visualización
  explícita de pausas. El benchmark pendiente ya incluye aislamiento,
  agentes mudos y estadísticas de recursos reutilizables, pero crea
  otro simulador. La corrida anterior reutilizó ADR-069 y el diff de
  `scripts/bench_poller.py` permanece intacto.

### M16 · Punto de recuperación y colaboración

Base verificada: `72f817e` (24 pruebas, `make up` 0, readiness
HTTP 200). Recuperar la medición de `8e35a06` antes de repetirla
(`/tmp/zt-m16-four-phases.json`, código 0). Conservar el diff de
`scripts/bench_poller.py`. La continuación quedó registrada en «Admisión acotada del poller»
y «Horarios y cupos». El pendiente es validar escala y presión de
PostgreSQL con carga representativa.

- Codex integra, implementa y ejecuta pruebas y despliegue.
  Antigravity responde preguntas delimitadas en una copia vigente
  de `pilot.sh review-copy`, rol `tester`. La herramienta conoce
  el rol `implementer`, pero esta sesión autoriza únicamente
  copias de revisión y rol `tester`. Un worktree aislado no cambia
  ese límite.
- Acotar archivos y criterios de aceptación. Usar revisión de diseño
  ante decisiones relevantes y revisión final según el riesgo.
  Verificar referencias y límites sin repetir la exploración.
  Corregir la causa de un intento fallido antes de repetirlo.
- Ejecutar las pruebas afectadas con bases y simuladores sin conflicto.
  Reservar la regresión completa para cambios transversales o el cierre
  de un bloque que la justifique. En trabajos largos, guardar log y
  código de salida y consultar por hitos. Registrar quién ejecutó cada
  trabajo y el consumo por trabajo cuando el puente lo devuelva.
  Usar el modelo habitual salvo cuando la decisión justifique mayor
  razonamiento.
- Consumo informado por el puente para el último bloque M16 (tokens
  totales por trabajo): medición, diseño 14.377 y diff 13.693;
  reservas, diseño 26.497 y diff 21.016. Codex ejecutó la medición,
  las pruebas, los commits y el despliegue. El puente no informa el
  consumo de Codex.

### M16 · Reservas de tareas del poller

- Pruebas de reproducción antes del ajuste, código 1. Una cancelación
  previa a entrar en la corrutina dejaba reservado el ítem y dos ticks
  concurrentes admitían dos veces el mismo trabajo.
- El callback de finalización libera las reservas incluso si la tarea
  no empezó. Un lock serializa lectura de elegibles y reserva en cada
  instancia del poller. Los semáforos de SNMP y CLI conservan sus cupos
  y liberación independientes. Las 24 pruebas dirigidas terminaron
  con 0. Ruff y mypy terminaron con 0.
  Desarrollo actualizado con `make up` (0), servicios saludables y HTTP 200.
- Antigravity Flash Medium advirtió que el callback se ejecuta en un
  paso posterior del bucle y cuestionó el lock para el worker secuencial
  (`job-1795200769612-596278219`). La regresión concurrente justificó
  proteger la entrada `tick()`. El diff final fue revisado sin
  hallazgos bloqueantes (`job-1795201059449-596278220`). No ejecutó pruebas.
- En un reinicio reaparecen los ítems que siguen vencidos según su
  última lectura persistida. El planificador agrupa por nodo y carril
  y no reconstruye el historial de intervalos vencidos. La reserva
  es local a un proceso por shard. Quedan la admisión SNMP acotada,
  prioridad con antigüedad y dispersión de arranques antes de medir
  presión representativa en PostgreSQL. Las ventanas y su vista
  previa siguen pendientes.

### Fuentes de datos y transporte

El operador confirmó el 2026-11-20 que la fuente actual es Neo4j.
**Fuentes de datos** ofrece Neo4j para topología de transporte, con su
configuración, mapa de esquema y caché existentes. SQL queda como
propuesta futura de inventario y enriquecimiento. Reutilizaría la
actualización masiva de M8 y queda fuera de los criterios actuales de M12.
M14 conserva su alcance de migración. Antigravity Flash High revisó el
diseño histórico y el registro de tipos en `job-1795188052821-596278200`.
[ADR-076](DECISIONS.md#adr-076--2026-11-20--propuesta--fuentes-sql-para-enriquecer-inventario).

M11 y M12 siguen parciales. Para ampliar M11 se requieren modelos y
versiones de software, sysDescr/sysObjectID, MIB y walks anonimizados que
relacionen los índices y unidades con puertos reales. Validar con
muestras de ACM, óptica o protección según la capacidad evaluada.
Para M12 se requiere acceso autorizado de solo lectura a Neo4j, URI Bolt,
base y versión, mapa de etiquetas, relaciones y propiedades, cardinalidades
e índices, y pares de sitios con caminos físicos y lógicos conocidos.
Las credenciales se gestionan fuera de Git. El laboratorio aporta
evidencia del flujo y la caché con un grafo ficticio.

## 4. Pruebas históricas de Claude Code [Probado en sesión anterior]
Commit probado: **`097f0c5`** salvo donde se indica. Exclusiones de la suite: `tests/integration/test_import_volume.py` (por archivo) y `-k "not cli_collect and not counter_wrap"`; con 9 e2e son los 11 deseleccionados.

| Función terminada | Prueba ejecutada | Resultado | Código |
|---|---|---|---|
| Todo el producto hasta ADR-070 | `.venv/bin/pytest tests -q --ignore=tests/integration/test_import_volume.py -k "not cli_collect and not counter_wrap" -p no:cacheprovider` (sobre `097f0c5`) | **990 pasados, 2 saltados, 11 deseleccionados, 1 warning, 26 min 38 s** | **0** (`/tmp/claude-1000/suite-tofu.log`) |
| Identidad SSH por primera conexión (ADR-070) | `scripts/test_browser_ssh.sh` (Chromium contra `zt-lab-topo`) | 22 + 8 comprobaciones PASS | 0 (`/tmp/claude-1000/ssh-browser.log`) |
| Laboratorio interconectado (ADR-069) | `scripts/test_browser_topo.sh` (3 fases) | 24 + 11 + 9 PASS | 0 (sin log guardado; capturas en `/tmp/zt-topo-shots/`) |
| Identificación unificada y tablas (ADR-068) | `scripts/test_browser_ident.sh` (1165 px, amplio, móvil) | 88 PASS | 0 |
| Actualización masiva de nodos (ADR-067) | `scripts/test_browser_update.sh` | 29 + 9 PASS + chequeo de BD | 0 |
| Interfaces por UP/descripción (ADR-066) · OID masivo (ADR-065) · eventos | `test_browser_iface.sh` · `test_browser_oid.sh` · `test_browser_events.sh` | 27 · 28 · 26 PASS | 0 |
| Resiliencia en el stack vivo | `uv run python scripts/lab_resilience.py` (sobre `6abf61f`) | 20/20: tras reiniciar poller y PostgreSQL la primera muestra llega a los 46 s y 51 s; caída del simulador abre alertas y la recuperación las cierra; respaldo restaurado con conteos iguales | 0 (`/tmp/claude-1000/resilience.log`, `docs/bench/resilience-lab.md`) |
| Bundle, instalación limpia, actualización 0.9.0 → 0.12.0 | `make bundle` · `make test-install` · `make test-upgrade OLD=dist/zt-nms-0.9.0-offline.tar.gz` (sobre `6abf61f`+) | OK los tres | 0 (`/tmp/claude-1000/{bundle4,install4,upgrade4}.log`) |

**Límites de estas pruebas [Probado en sesión]:** todo es contra grabaciones y simuladores. El bundle `dist/zt-nms-0.12.0-offline.tar.gz` **está desactualizado** (anterior a la migración 0032 y a ADR-068/069/070): hay que reconstruirlo. `make test-upgrade` desde «el 0.12.0 anterior» devolvió código 2 (el mismo nombre de versión choca en el servidor de prueba): no se pudo ejecutar. Los logs en `/tmp` pueden desaparecer; esta tabla es el registro.

## 5. Procesos o pruebas en ejecución [Verificado hoy]
La corrida M6 terminó y su sesión `zt-m6-hour` ya no existe. Al retomar,
tmux mostró únicamente la sesión `zt-nms` adjunta y Docker mostró los seis
servicios de desarrollo y los cinco del laboratorio saludables.

## 6. Estado del entorno y cómo levantarlo y verificarlo
**[Verificado hoy]** Stack de desarrollo sano: `zt-api`, `zt-worker`, `zt-poller`, `zt-trapd`, `zt-backup`, `zt-db` (healthy); `/health/ready` → **200**; Alembic en **`0032`** más las ramas de módulo `about_0001` y `mibdb_0001` (por eso los tests usan `upgrade heads`). Laboratorio: `zt-lab-snmpsim`, `zt-lab-cli`, `zt-lab-snmpd-v3`, `zt-lab-neo4j`, `zt-lab-topo` (healthy).
**[Recordado]** `ZTNMS_MODULES` de fábrica: `about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting` (`make check-env`). La BD de desarrollo es `ztnms` y **los tests usan `ztnms_test`** (no confundirlas al limpiar; algunas pruebas fallidas dejan filas, p. ej. credenciales `tfu-*`). La BD de desarrollo no tiene nodos de red y tiene guardadas las credenciales `lab-huawei`, `lab-huawei-sw`, `lab-cisco`, `lab-ericsson`, `lab-raisecom`, `lab-generic` (SNMP) y `lab-cli` (CLI).
```bash
cd /home/macjara/zt-nms && git status && git log --oneline -5
make up                                   # construye y levanta el stack, espera sanos
curl -s -o /dev/null -w "%{http_code}\n" localhost:8480/health/ready   # 200
docker ps --format '{{.Names}} {{.Status}}' | grep zt-
.venv/bin/ruff check . && .venv/bin/mypy
.venv/bin/pytest tests/unit -q -p no:cacheprovider    # rápido; la suite completa tarda ~27 min
```
Los scripts de Chromium (`scripts/test_browser_*.sh`) usan el contenedor `mcr.microsoft.com/playwright/python:v1.49.0-noble` con `--network host`; la CSP del producto (`script-src 'self'`) bloquea `wait_for_function` con cadenas: usar bucles en Python.

## 7. Laboratorio
- **Iniciar:** `make lab-up` (recrea **todo** el laboratorio). Para solo el interconectado: `docker compose -p zt-lab -f lab/docker-compose.lab.yml up -d --build zt-lab-topo`. Regenerar sus archivos: `uv run python lab/scripts/gen_lab_topology.py` (`--check` detecta diferencias). Preparar credenciales y huellas: `uv run python lab/scripts/seed_lab_topo.py`.
- **`zt-lab-topo`:** 8 nodos ficticios que responden **SNMP y SSH en la misma IP** (172.31.10.110-117): PE-RAN-LAB1/2, R6K, ATN, ACSR, Raisecom, MINI-LINK (ficticio) y un **nodo aislado**; vecinos LLDP por CLI generados desde `lab/topo/topology.yaml`. Topología esperada con diagrama: **`lab/topo/generated/TOPOLOGY.md`**. Caída/recuperación de un enlace: `uv run python lab/scripts/lab_link.py down|up|status L2`.
- **Archivos para importar desde la web:** `lab/import/lab-topologia.xlsx` y `lab/import/lab-topologia.csv` (columnas de la plantilla de «Importar nodos»). Credenciales guardadas que deben existir antes: SNMP `lab-huawei`, `lab-ericsson`, `lab-raisecom` y CLI `lab-cli` (las crea `seed_lab_topo.py`; los valores son fixtures en `lab/snmpsim/nodes.conf` y `lab/cli-sim/devices.conf`). Las claves SSH se aceptan en la web con «Confiar y continuar» (ADR-070).
- **Documentación:** `docs/LAB.md` (sección «Laboratorio interconectado»), `docs/IMPORTACION.md`, `docs/INSTALL.md` (identidad SSH).
- **Estado conocido [Recordado]:** la última prueba de navegador **regeneró la clave SSH de `PE-RAN-LAB2`**; `lab/import/lab-topologia-huellas-ssh.csv` puede estar desfasado (regenerar). Los cambios a `lab/snmpsim/entrypoint.sh` y `healthcheck.py` (variables `OVERLAY_DIR`/`NODES_CONF`, valores por defecto sin cambio) **no se reconstruyeron** en `zt-lab-snmpsim`; aplican en el próximo `make lab-up`. Neo4j del lab es un grafo **ficticio**.

---
## 8. Decisiones vigentes que reemplazan acuerdos anteriores [Recordado, en `docs/DECISIONS.md`]
| Nuevo | Reemplaza | Qué cambia |
|---|---|---|
| **ADR-070** | ADR-050 (aprobación tecleando la huella) | Identidad SSH por **confianza en la primera conexión**: pantalla con nombre, IP, puerto y huella y «Confiar y continuar» / «Cancelar»; guarda usuario y fecha; una clave aceptada que cambia **bloquea antes de autenticar**, con aviso, alerta y revisión **nodo por nodo** (nunca en lote). Riesgo aceptado: la primera lectura confía en la red. La transición para nodos existentes y la importación de huellas siguen en «Avanzado». |
| **ADR-067** | `dbee690` («actualizar solo coordenadas») | «Importar nodos» = **Importar nodos nuevos** + **Actualizar nodos existentes** con campos elegibles, `[borrar]` explícito, vista previa por cambio actual → nuevo, alcance sobre el sitio compartido, identidad del nodo conservada. |
| **ADR-068** | nombre del archivo en `sys_name` | El nombre del operador/importado vive en `display_name` y el discovery no lo pisa; en pantallas, nombre completo + IP o «nombre pendiente». |
| **ADR-063** | administración independiente de POPs | El sitio es un dato del nodo; Inventario → Nodos es la entrada única. |
| **ADR-069** | enlaces inferidos por descripción junto a LLDP | El LLDP borra los enlaces inferidos del nodo en cuanto se guardan sus vecinos. |
Otras vigentes: ADR-024 (zero-template), ADR-033/034 (LLDP solo por CLI), ADR-047/051 (flujo de lotes), ADR-065/066.

---
## 9. Pendientes concretos y siguiente tarea
### M13 · Comparación OSPF con capa Neo4j

- En Transporte → Topología → Comparar rutas OSPF, pegar
  `lab/import/ospf-m13.json`. El backend calcula un área desde el
  snapshot, compara el coste tras excluir una adyacencia dirigida y
  muestra el alcance perdido desde el origen. El modo predeterminado
  es solo OSPF. Con una fuente seleccionada se reutilizan la consulta
  y la caché de M12, hasta ocho pares de sitios y 10 s por comparación.
- Tres unitarias y cuatro de integración, salida 0. La integración
  comprobó datos de transporte guardados y fuente no disponible, rol
  lector, CSRF y preservación del borrador inválido. Chromium a 1440 y
  390 px reprodujo el HTML de esa base desechable, salida 0.
  Capturas en `dist/proofs/ospf-2026-11-23/`.
- Quedan la aceptación en operación, las rutas interárea y la
  correlación MPLS/BGP y de servicios. No se consultaron equipos ni
  el Neo4j de operación.

### M12 · Lecturas y dependencias de transporte

- El cliente acepta los patrones MATCH emitidos por la aplicación y la
  consulta fija de salud. Rechaza escritura, CALL arbitrario, consultas
  múltiples y credenciales en URI. El servidor debe asignar a la
  cuenta únicamente permisos de lectura.
- La ruta conserva extremos ordenados de cada dependencia y el sitio
  por salto, incluidos emplazamientos desconocidos. La UI muestra
  frescura también en respuestas vivas o de caché vigente.
- 44 unitarias y 40 integraciones, salida 0. La validación utilizó una
  instancia Neo4j sintética con puerto efímero y PostgreSQL desechable.
  Antigravity `job-1795407887366-138547922`, Gemini 3.8 Flash Medium,
  revisión válida, 41.476 tokens informados. Verificó las formas de
  consulta, el bloqueo de INSERT y CALL y la exclusión de credenciales
  de URI. No se conectó al Neo4j de operación.

### Navegación lateral y alcance de transporte · 2026-11-23

- La navegación mantiene un carril fijo a la izquierda en escritorio.
  El panel superpuesto y sus submenús se abren mediante clic, teclado
  o toque. En móvil el cajón se alinea a la izquierda bajo el control.
  Escape devuelve el foco y la sección activa usa coincidencia por
  segmento. Las rutas de asignación y edición CLI marcan Credenciales.
- Chromium a 1440, 1040 y 390 px, salida 0. Probó que hover no abre,
  posición fija tras desplazarse, geometría estable del contenido,
  foco, selección y filtrado por rol. Capturas en
  `dist/proofs/sidebar-2026-11-23/`. Cinco pruebas unitarias de
  navegación, salida 0.
- M11 se pausa por decisión de alcance. Neo4j conserva la capa de
  transporte autoritativa de solo lectura. Se mantienen los perfiles
  y el discovery existentes.

### M17 · Loops L2 mediante traps

- **Alertas → Loops L2** reutiliza la alerta y la línea de tiempo
  existentes. Los traps aislados y parciales quedan en señales recientes.
  La confirmación exige dos familias fuertes compatibles. Las ventanas
  son 120 s para correlación, 120 s de recuperación observada y
  300 s de cooldown. Los traps propietarios requieren un mapeo
  explícito que se valida al iniciar el receptor.
- Pruebas aisladas de UDP, web, API, permisos y auditoría, salida 0
  (16 aprobadas). Normalización y BER, salida 0 (22 aprobadas).
  Repetición focal del bloque final, 6 aprobadas y salida 0.
  `0034 → 0035 → 0034`, salida 0 con un trap anterior intacto.
  Chromium a 1440 y 390 px sobre HTML del laboratorio, salida 0.
  Capturas en `dist/proofs/m17-2026-11-23/`.
- Build y actualización acotada de API y receptor en desarrollo,
  salida 0. `zt-migrate` terminó con 0. API y receptor saludables,
  readiness HTTP 200 en desarrollo y demo. La demo conservó su imagen,
  sus datos y sus volúmenes. Los traps de prueba solo se enviaron a
  receptores efímeros en loopback.
- Revisión de persistencia y estabilidad solicitada a Antigravity
  en copia y rol tester. Gemini 3.8 Flash Medium,
  `job-1795406784295-138547921`, terminó con lecturas denegadas
  y respuesta vacía. No hay revisión válida ni tokens informados.
- Pendiente contrastar capturas autorizadas de incidente, recuperación
  y control normal por modelo y versión. Los fixtures no certifican
  mapeos de proveedores. [Procedimiento](LAB.md#m17--traps-de-loop-l2-en-laboratorio).
  M16 conserva pendiente el ensayo sostenido con recursos aislados.

### M16 · Preflight breve y plan de escala

- Ocho nodos, 16 ítems por nodo, 15 s, tres rondas y un timeout en
  una instancia simulada y base temporal. Resultado 336/336 muestras,
  48 errores esperados, atraso máximo de ventana 1,5 s, CPU 14,2 %
  de un núcleo, RSS 360 MB y base +116.216 bytes. Salida 0 y limpieza
  verificada por el arnés. No es un ensayo sostenido.
- La unidad de caché con 1.000 destinos sintéticos conservó como
  máximo 64 recursos inactivos, expulsó 936 y comprobó el cierre de
  todos. SNMPv3 conserva sesiones independientes. El plan offline
  verificó 1.000 direcciones únicas en la /21. El protocolo y el
  presupuesto de muestras están en [el benchmark](bench/poller-m6.md#preparación-del-ensayo-m16-de-24-horas).
- Prueba corta de /21 con 101 destinos y 95 sin agente. El primer
  intento salió 1 por la colisión de una dirección simulada con el
  gateway. Tras reservarlo, seis simuladores respondieron al preflight.
  La pasada extrema completó 28/48 muestras, 368/760 errores esperados
  de ítem y 412 ítems nominales sin completar. Atraso p99 19,06 s y
  lectura p99 20,18 s. Salida 2 por quedar debajo del 90 %, con limpieza
  del arnés. La red quedó verificada; la capacidad en ese escenario
  sigue pendiente. Resultados en `dist/proofs/m16-roadmap/`.
- Quedan el arranque a 1.000 con capacidad real, el ensayo sostenido
  autorizado, la guía basada en sus resultados y un ensayo dedicado
  de recuperación con backoff.

### M11–M13 · Evidencia externa y regresiones locales

- El [roadmap](ROADMAP.md#puertas-restantes-desde-m11) identifica el
  responsable y dato mínimo por criterio. M11 requiere un enlace RF
  con los dos puertos identificados. M12 mantiene Neo4j como capa
  autoritativa de transporte en solo lectura.
- Se conservaron las claves de caché de rutas ordinarias y se separaron
  las rutas que antes podían colisionar por longitud o delimitador,
  independientemente de dirección, saltos y política de enlaces lógicos.
  La regresión unitaria de fuentes, impacto y caché pasó.
- El pase de integración M11–M13 en base desechable salió 1 (14 pasadas,
  1 fallida por una aserción que buscaba contadores retirados). La
  prueba corregida exige cada observación LLDP y sus puertos, incluso
  la dirección inversa, el enlace paralelo y el estado perdido.
  Repetición del caso afectado, 1 aprobada, salida 0. Pase focal final,
  15 aprobadas en integración y 54 unitarias, ambas salidas 0.
- `work-dev build`, reemplazo de solo `zt-api` en desarrollo y Chromium
  de readiness, salida 0. Readiness devolvió HTTP 200 en :8480 y :8496.
  La demo quedó en su imagen anterior.

### M8 · Importación breve de 500 filas y recuperación

La prueba focal de volumen y la recuperación tras la pérdida simulada
del worker pasaron juntas en una base desechable, 2 aprobadas en
13,12 s, salida 0. De 500 filas, 450 se crearon, 50 se rechazaron
por falta de sitio y al cargar el mismo archivo no quedaron altas
pendientes. 167 sitios, archivo 27 KB. Lectura 0,3 s, preparación
0,1 s, vista previa 0,4 s, creación 8,4 s y vista previa repetida
0,4 s. Pico Python 5 MB, RSS del proceso 360 MB. Sin discovery ni
consultas a equipos.

La asignación por filtro a 500 nodos sintéticos aplicó una credencial
SNMP a los 500. La vista previa no escribió y todos los cambios se
comprobaron en base. Vista previa 0,33 s, confirmación 2,15 s, prueba
1 aprobada en 7,60 s, salida 0. El primer fixture sin sitio obligatorio
salió 1. El retorno a la URL de progreso guardada, con una sesión web
nueva, devolvió el resultado de 10 de 10 y el acceso fila por fila en
HTML completo y HTMX. Prueba focal 1 aprobada en 4,80 s, salida 0.
Pre-commit 0. Bloque de pruebas y evidencia, sin cambio de servicios.

La próxima prioridad de evolución es M11. Para verificar el tipo de
enlace de transporte falta una referencia RF por puerto con sus dos
extremos, la versión y el modelo del equipo, y la MIB y walk autorizados
del mismo equipo. M12 continúa con el criterio de laboratorio ya
cubierto. Su aceptación con el grafo real requiere accesos y caminos
de referencia. Los ensayos largos de M16 quedan fuera de esta ejecución.

### M8 · Colores del mapa y actualización de inventario

- En el fixture JSON aislado, Chromium verificó disponible (verde),
  degradado (ámbar), caído (rojo) y sin verificar (gris), a 1440 y
  390 px. Al desactivar el control los cuatro volvieron al azul
  de origen. Salida 0. El primer arnés buscaba SVG, pero Leaflet
  utiliza canvas. Evidencia en `dist/proofs/pop-map-status-2026-11-22/`.
  La demo no recibió escrituras ni consultas a equipos.
- Actualizar inventario agrupa los cambios de una línea en móvil y
  conserva la tabla y el alcance compartido en escritorio. El número de
  línea enlaza al resultado de esa fila. Las cinco pruebas de integración
  pasaron contra `ztnms_test`, salida 0. La prueba focal ampliada confirmó
  que una confirmación rechazada conserva el borrador y la causa, salida
  0. Chromium reprodujo HTML de esa prueba a 390 y 1440 px, salida 0.
  Capturas en `dist/proofs/update-inventory-2026-11-22/`.
- `work-dev build` y actualización de solo `zt-api`, salida 0.
  Readiness de desarrollo devolvió 200 con base y migraciones OK.
  Antigravity excluido por tratarse de presentación.

### M8 · Mapa y verificación de muestras

- Recuperación inicial en `70cc648`, árbol limpio. Chromium en 1440 px
  activó y desactivó «Colorear por estado» con respuestas HTML y JSON
  renderizadas por la demo :8496 desde PostgreSQL en solo lectura.
  Había tres sitios sin coordenadas y cero marcadores. Queda pendiente
  comprobar el color de un marcador con coordenadas guardadas. El
  primer intento del arnés salió 1 porque la lista estaba plegada; al
  abrirla y repetir la comprobación focal salió 0, sin errores JS.
  Captura en `dist/proofs/pop-map-status-2026-11-22/`.
- **Importar → Verificar muestras.** Las listas por estado muestran
  nombre completo e IP con el componente de Inventario y pasan de
  tabla a tarjetas en pantallas pequeñas. Chromium con la plantilla y
  CSS actuales, fixture aislado, 390 y 1440 px, salida 0. Capturas en
  `dist/proofs/batch-results-2026-11-22/`. Regresión dirigida de
  conteos y listas paginadas, 1 aprobada con salida 0 contra
  `ztnms_test`. El primer intento salió 1 por la restricción TCP del
  sandbox. Ruff, formateo y mypy pasaron en pre-commit.
- Compilación con `work-dev build` y actualización de solo `zt-api`
  con Compose `--no-build --no-deps --wait`, ambas con salida 0.
  Readiness 200 en desarrollo y demo. Desarrollo devolvió base y
  migraciones OK. La demo conservó su despliegue.
- Codex realizó el bloque. Antigravity excluido por tratarse de
  presentación y pruebas dirigidas. Siguiente bloque local,
  revisar a 390 px la vista previa actual → nuevo de Actualizar
  inventario y su retorno al resultado por fila.

### Pendientes de consolidación

El registro principal está en [ROADMAP.md](ROADMAP.md#consolidación-de-recorridos-de-operación).
La revisión de «POP» en inventario, importación y credenciales quedó en
`d46f01f`. El volcado concurrente de estadísticas ya se corrigió en
`68dcf10`. La evidencia más reciente de cadencia está en
[el benchmark del poller](bench/poller-m6.md).

Las tres prioridades y la matriz por hito están en
[ROADMAP](ROADMAP.md#estado-verificable-de-m0m16). M7b sigue siendo una
adenda de alcance de V1. Las alertas y traps v2c existentes se registran
en M5, el empaquetado en M7 y la salud del NMS en M9.

### Otros pendientes (priorizados)
- **P1:** decidir **M7b** (canales de notificación distintos de ntfy, ventanas de mantenimiento, reportes de disponibilidad, traps v1/v3) antes del bundle final; reconstruir el bundle y repetir `make test-install` / `make test-upgrade` con versión y tag nuevos al cerrar; reunir los **datos reales** (lista en `docs/CIERRE-V1.md` §3).
- **Pendiente de datos reales (supuesto hasta entonces):** PE-RAN real (`vrp_ne` no dice si es NE40E o CX), ATN/ACSR (la familia `acsr` es un patrón **supuesto**), R6K (simulación genérica con un SSR 8020), MINI-LINK con ACM (solo el nodo **ficticio**), parser LLDP de Ericsson (no existe) y de Raisecom (muestras sintéticas), Neo4j real, un trap UDP real, ntfy contra un servidor real.
- **P2:** la detección de nodo caído tarda 5-10 min por defecto (`ZTNMS_STATUS_CHECK_S=300`, 2 fallos); el layout automático de la topología solapa etiquetas; Telnet sin identidad; no hay campos personalizados por nodo; M13 (correlación de ruta e impacto) y M14-M18 según `docs/ROADMAP.md`.

### Qué leer, en este orden
`CLAUDE.md` → `docs/ROADMAP.md` → `docs/DECISIONS.md` (ADR-050, 051, 063 a 072) → `docs/CIERRE-V1.md` → `docs/ARCHITECTURE.md` (fuente de verdad) → `docs/LAB.md` y `lab/topo/generated/TOPOLOGY.md` → `docs/IMPORTACION.md` → `docs/INSTALL.md` → `docs/bench/resilience-lab.md`.

### M16 · Admisión acotada del poller

Con 24 equipos sintéticos vencidos y dos cupos, la versión anterior
admitió 24 tareas (prueba de reproducción, código 1). La versión actual
admite cuatro, con dos lectores activos. Cada carril mantiene hasta un
trabajo en espera por cupo. Al liberar cupos el worker puede replanificar
sin esperar el tick ordinario. Ordena por atraso y prioriza Base y
Alarmas en empates. Espacia arranques por carril.

18 pruebas dirigidas, código 0. `make up` 0, readiness HTTP 200.
Antigravity revisó el diff (`job-1795201932728-596278222`, 22.379 tokens).
Señaló que la consulta base aún puede leer todos los vencidos. Falta
medir presión sobre PostgreSQL con carga representativa.

### M16 · Horarios y cupos en el recorrido del operador

- **Monitoreo → Cómo recolectar → Política global, Sitio, Rol o Nodo**.
  En Horarios, `1,2,3,4,5 22:00-06:00 America/Santiago` abre de lunes a
  viernes a las 22:00 y conserva el tramo de madrugada. `siempre`
  anula la ventana heredada y un campo vacío vuelve a heredar. Revisar
  antes de confirmar. Los horarios de monitoreo y redescubrimiento
  automático son independientes. La incorporación y el discovery
  manual siguen ejecutándose bajo demanda. Los intervalos aplican
  al catálogo sin reescribir ítems activos.
- **Inventario → Nodos → Datos** indica «Fuera de horario» y antigüedad.
  Base y Alarmas quedan continuos. Si todos los ítems SNMP del nodo
  quedan fuera de horario, el chequeo de disponibilidad toma el relevo.
  Una tarea en espera se vuelve a filtrar justo antes de leer.
- **Sistema → Poller → Cupos avanzados del recolector** muestra cupos,
  activos, espera admitida y atraso por recolector. La instantánea
  se actualiza cada minuto. Los cupos efectivos vienen de
  `ZTNMS_POLLER_MAX_INFLIGHT`, `ZTNMS_POLLER_PER_NODE` y
  `ZTNMS_POLLER_CLI_SESSIONS`.
- Ensayo actual con el laboratorio interconectado, código 0,
  40 trabajos y 30 muestras. Diez trabajos esperaron a un destino
  sin respuesta. La espera del lector se mide desde la admisión,
  por lo que no incluye el tiempo de trabajos todavía sin admitir.
  Evidencia en `/tmp/zt-m16-admission-verified.json`. El primer intento
  salió 1: el guion suponía una única tanda y ahora usa la replanificación.
  El benchmark pendiente conserva su diff.
- 65 pruebas dirigidas y 3 de cobertura de disponibilidad, código 0.
  Se probaron medianoche en Santiago, salto y repetición por DST,
  excepción por nodo, separación de discovery manual y programado y
  conservación de la vigilancia. Un intento previo salió 1 por dos
  compatibilidades recuperadas: valor de reloj para consumidores de
  DUE_SQL y etiqueta de tareas activas del panel.
- Chromium en demo terminó 0. Abrió «Cómo recolectar» desde el menú,
  revisó el alcance global, confirmó una excepción del nodo de
  laboratorio, vio su pausa en Datos y restauró la herencia. También
  comprobó la instantánea de Sistema. Capturas y bitácora en
  `/tmp/zt-m16-window-browser/proof.37s782`.
- `make up` y `operator_demo.sh up` finalizaron con 0. Ambos
  `/health/ready` devolvieron HTTP 200. Antigravity, en solo lectura,
  revisó semana y vista previa (`job-1795202893054-596278223`,
  15.315 tokens) y relevo de disponibilidad
  (`job-1795203167165-596278224`, 15.463 tokens). Un intento inicial
  del diseño de admisión quedó denegado y no se contabiliza.
  Codex implementó, midió, probó y desplegó.

### M16 · Recuperación tras pausa

- Base verificada `ca8ea3b`, con admisión acotada en `7de03bb`. El
  único cambio pendiente al comprobar Git era `scripts/bench_poller.py`.
  Su diff conserva SHA-256
  `edb32e893da8fc31c60aed712690e61555d78b01089dbda07258101ca092fa46`.
- En la sesión no aparecieron procesos de pruebas, medición, Chromium
  de verificación ni despliegue activos. Los servicios de desarrollo y
  demo quedaron en ejecución tras el último despliegue, con readiness
  HTTP 200 en ambos. No se volvió a consultar readiness para esta pausa.
- Códigos guardados 0. Despliegue en
  `/tmp/zt-m16-final-{up,demo}.{log,exit}`, pruebas en
  `/tmp/zt-m16-{windows,coverage}-verified.{log,exit}`, medición en
  `/tmp/zt-m16-admission-verified.{json,log,exit}` y Chromium en
  `/tmp/zt-m16-window-browser/proof.37s782`.
- Retomar con medición representativa de la consulta de vencidos y su
  presión en PostgreSQL, equidad sostenida y dispersión de arranques.
  Sigue pendiente el ensayo de 1.000 nodos durante 24 h. Reutilizar
  resultados actuales mientras el código afectado no cambie y
  coordinar el simulador compartido antes de medir.

### M16 · Acceso visible a horarios y cupos

`a79515d` desplegado en :8480 y :8496. Las huellas de los ocho
archivos modificados coinciden en ambas imágenes. `make up` y
`operator_demo.sh up` 0, ambas respuestas de readiness HTTP 200.
Pasaron 15 pruebas dirigidas (0) y cuatro recorridos Chromium con
roles administrador y operador (0), desde Inicio y por enlaces visibles.
Dos intentos previos del verificador fallaron al localizar el encabezado
de cupos por rol accesible; el localizador final se acotó a la tabla.

- **Monitoreo → Cómo recolectar → Horarios globales / Intervalos globales**
  permite modificar con rol administrador. Operador ve «Qué monitorear»
  y recibe 403 si intenta abrir directamente la edición de recolección.
- **Inventario → Nodos → ficha** permite consultar horarios e intervalos.
  Administrador también abre «Editar horarios e intervalos». En la demo
  se confirmó una excepción temporal, se comprobó la antigüedad en Datos
  y se restauró la política inicial. :8480 solo tiene el nodo interno y
  muestra el inventario de equipos vacío.
- **Monitoreo → Sistema → Consultar cupos del recolector** abre
  la tabla de consulta, sin formulario de edición.

Capturas y bitácora en `/tmp/zt-m16-nav/capturas-horarios-y-cupos.zip`.
El recorrido desactivó las cuentas temporales. El diff pendiente de
`scripts/bench_poller.py` se conserva.
