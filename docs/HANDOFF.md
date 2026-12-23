# Traspaso de zt-nms (reescrito 2026-11-26)

Estado vigente para continuar sin rehacer trabajo. **No contiene contraseñas, tokens ni el contenido de `.env`** (las claves
del laboratorio son fixtures que viven en archivos del repo; `ZTNMS_SECRET_KEY` solo existe en el `.env`, no versionado).

> **Historia:** el HANDOFF anterior (1.947 líneas de notas apiladas por fecha, con estados que se contradicen) se conserva
> íntegro en [`history/HANDOFF-hasta-2026-11-26.md`](history/HANDOFF-hasta-2026-11-26.md). Si algo de aquí contradice a esa
> copia, manda este archivo; si contradice al código, manda el código.

## PURGA VIGILADA Y TRES BAJOS DE ADR-112 (2026-12-22, ADR-115, sin migración)

Pedido del usuario. (1) Se borraron las 22 bases de prueba antiguas del PostgreSQL de desarrollo (quedan `ztnms` y `ztnms_test`);
con eso los trabajos de TimescaleDB volvieron a correr (307.253 muestras vencidas → 3.640 dentro del último fragmento). (2) Prueba en
una base nueva (`test_retention_watch.py`): la purga borra el fragmento viejo y deja el reciente. (3) «Salud» avisa de datos vencidos
y de trabajos detenidos más de 2 días (ADR-115). (4) C112-02 (id «007» leído igual por SQL y Python; antes un valor inválido hacía
fallar al resolvedor), C112-03 (trapd olvida los nodos borrados) y C112-04 (cuatro niveles, perfil superior sin marca, revocación
dentro de un lote). **Codex (estático, sobre `e3f274b`, base `115a64e`): laboratorio con observaciones; producción NO.** Abiertos, sin corregir:
C115-01 (alta: un trabajo iniciado sin éxito tiene `last_successful_finish = -infinity` y la resta falla; el `except` descarta
también el atraso de fragmentos), C115-02 (alta: un trabajo borrado o ausente no se detecta; compresión y refresco quedan
invisibles), C115-03 (alta: si falla la lectura y el disco sigue leyéndose, el aviso se cierra como «recuperado» sin evidencia),
C115-04 (media: la marca `policies_applied_at` es global y se reinicia entre series y eventos), C115-05 (media: `alert_event` y
esquemas no delimitados), C115-06 (media: la pérdida de visibilidad es silenciosa y la prueba del rol no usa datos conocidos),
C115-07 (baja: el redondeo retrasa el umbral); de ADR-112: C112-02 (baja: id ≥ 10^9 lo acepta Python y no SQL), C112-03 (baja: la
poda falla con más de 32.767 nodos en caché), C112-04 (baja: el caso `None` no prueba JSON nulo). Informe completo:
`codex-purga/codex-informe.md` del área temporal.
**Corregidos (2026-12-22, a la espera de la segunda revisión de Codex):** C115-01 (fechas infinitas → «nunca»; cada lectura
aparte), C115-02 (`policy_missing`: trabajos esperados que no existen, incluidos compresión y refresco), C115-03 (una lectura
fallida cuenta como problema y no cierra el aviso; sin la métrica el estado es «desconocido»), C115-04 (referencia propia por
trabajo en `selfhealth.job_first_seen`; se retiró la marca global), C115-06 (la falla se registra y se ve; prueba del rol con datos
conocidos), y de paso C115-05 (esquema y módulo `alerting`) y C115-07 (3 decimales). Quedan los bajos de ADR-112.
**Segunda ronda de Codex (sobre `541f77d`): laboratorio con observaciones; producción NO; ninguna alta abierta.** Nuevos: R2-01
(trabajo de eventos contado con `alerting` apagado), R2-02 (`ztnms migrate` no recreaba el refresco de `sample_1h`), R2-03
(referencia «primera vez visto» en el futuro oculta un trabajo detenido), R2-04 (recrear políticas iguales reiniciaba su plazo y
podía cerrar el aviso sin evidencia), R2-05 (pruebas con carrera contra el planificador), R2-07 (redondeo); bajos R2-06 y R2-08.
**Corregidos R2-01 a R2-05 y R2-07 (2026-12-22, a la espera de la tercera revisión);** R2-06 y R2-08 quedan anotados.
**Tercera ronda de Codex (sobre `a61df8f`): laboratorio con observaciones; producción NO; ninguna alta nueva.** Suite completa
sobre `a61df8f`: 1940 pasadas, 0 fallidas, 9 omitidas. R2-01, R2-02, R2-07 cerrados; R2-03, R2-05 parciales. Abiertos, sin corregir:
R3-01 (media: `1 month` = `30 days` al comparar intervalos), R3-02 (media: quien escribe en `app_setting` puede reiniciar
`job_first_seen` una y otra vez), R3-03 (media: una política pausada o alterada se conserva), R3-04 (media: la prueba del rol reactiva
trabajos que no pausó), R3-05 a R3-08 (bajas: esquema/`regclass`, relojes distintos, `job_ids` por diccionario, módulos supuestos).
Falta evidencia de `ztnms migrate` real y de actualización con cambio de retención. Informe: `codex-purga3/codex-informe.md`.
**Cuarta ronda (sobre `d8fb82e`): lab con observaciones.** R3-01 y R3-04 cerrados; R3-02 parcial (R4-01: quien escriba en `app_setting`
puede borrar la referencia o poner una hora reciente; límite aceptado). Suite 1940/0. R3-03 por decisión del usuario, opción B
(`73dc14a`): Salud avisa de trabajos pausados o con otra ventana (`policy_altered`) y no los cambia. Evidencia de `ztnms migrate`
y del cambio de retención: `docs/bench/purga-adr115.md` (laboratorio; actualización desde un paquete instalado no hecha).
Sin revisión de Codex sobre `73dc14a`.
**Quinta ronda de Codex (sobre `e650f58`): lab con observaciones; producción pendiente.** R5-01 a R5-04 corregidos en `ae3384c`
(la pausa se conserva al cambiar el plazo, por decisión del usuario). Paso 8 de la evidencia: reproducido en una campaña; causa
**deadlock (40P01) entre trabajos recién creados**, reintento a los ~5 min (`docs/bench/purga-adr115.md`). Sexta revisión no pedida.
**Sexta ronda de Codex (sobre `cd39d74`, suite 1941/0): laboratorio con observaciones; producción pendiente.** R5-01..R5-03
cerrados; R5-04 parcial. Nuevos: R6-01 (media: la prueba de la ventana ilegible usa un refresco pausado y no ejercita el
aislamiento), R6-02 (baja: el `except` de la ventana atribuye cualquier error a «ventana alterada»), R6-03 (baja: la evidencia no
muestra que el trabajo reintentado purgó). Deadlock del paso 8: explicación suficiente para laboratorio; segundo participante
sospechado: compresión de `sample` (no demostrado); no escalonar la primera ejecución por ahora. Pendientes obligatorios para
producción: actualización desde un paquete instalado, recuperación del 40P01 observada, ciclos con políticas ya existentes y
compresión atrasada, R6-01.
**R6-01 y R6-02 corregidos (`9a0ef54`); R6-03 cerrado con la captura del deadlock:** retención de `sample` (trabajo 1001) contra
compresión de `sample` (trabajo 1003), 40P01, reintento solo a los ~4,5 min y purga a los 261,9 s (`docs/bench/purga-adr115.md`).
**Séptima ronda de Codex (sobre `8769f7e`): R6-01..R6-03 cerrados, sin hallazgos nuevos; laboratorio aprobado, producción pendiente.**
Suite completa sobre esos cambios: 1942 pasadas, 0 fallidas, 9 omitidas. Pendientes para producción: actualización desde un paquete
instalado y ciclos con políticas ya existentes y compresión atrasada (siguiente paso, por decisión del usuario).
**Evidencia de producción (2026-12-23, `50df9af`, `c1a349b`, `51ce649`):** actualización desde 0.18.0 con paquete `0.19.2-dev.1` (`make test-upgrade` PASS; retención 30→14 d), ciclos con compresión atrasada y retorno a 0.18.0 (bajar 0050→0038 y reinstalar), en `docs/bench/purga-adr115.md`.
**Octava ronda de Codex (sobre `51ce649`, sin cambios de código): laboratorio aprobado; producción pendiente.** Actualización real aprobada; ciclos parciales; retorno aprobado solo con la retención intacta. Hallazgos (todos de evidencia, sin corregir, a decisión del usuario): R8-01 (alta: los 4 ciclos posteriores meten ~9.640 filas y no reproducen el atraso inicial de ~172.700; la cifra «≈170 mil por tanda» es incorrecta), R8-02 (alta: el retorno tras cambiar la retención no está probado; la frase sobre el poller de 0.18.0 sin sustento), R8-03 (conservación de muestras no identificada por grupo), R8-04 (tiempos y simultaneidad con más precisión de la disponible), R8-05 (guiones sin validar errores), R8-06 (la copia del retorno se hizo después de bajar el esquema). Pendiente para producción según Codex: P1 ciclos representativos (políticas con historial, atraso real en cada ciclo, ingestión concurrente), P2 actualización y retorno 30→14→30 con muestras identificables y copia previa al downgrade, P3 restauración real con `zt-restore.sh`, P4 corregir la exactitud de la evidencia.
**Tras la octava ronda (`712338f`):** evidencia rehecha (R8-01..R8-06) con retorno 30→14→30 (grupos identificables, copia previa al downgrade), restauración real con `zt-restore.sh` y ciclos representativos (política con historial, atraso verificado en cada ciclo, ingesta concurrente de ~1.000 filas/s, 3 ciclos por la programación ordinaria): 0 fallos, 0 interbloqueos. Hallazgos operativos: bajar el esquema NO devuelve la retención (las políticas se recrean según el `.env`; por el código de v0.18.0 solo el arranque del poller aplica las políticas, aunque el ensayo no aisló el proceso; hay que volver a 30 y `up -d`); los días ya purgados solo vuelven con una copia; una carrera de borrado de trozos contra la compresión dio `XX000` con reintento a los 9,5 min (provocada por el guion; no se reprodujo con los trabajos reales en 13 ciclos). Sin la novena revisión de Codex todavía.
**Sin versión nueva; `:8480` sin redesplegar.** Las pruebas de otros módulos que usan reloj
en 1970 dejan fragmentos vencidos: la limpieza de `test_selfhealth.py` los borra.

## PUBLICACIÓN DE 0.19.1 (2026-12-21)

Tag `v0.19.1` (local `431084c`; publicado `b15e586`, historial filtrado) enviado a `NoorJara/zt-nms` con autorización. El
flujo `publish-image` construye `ghcr.io/noorjara/zt-nms:0.19.1`; **pendiente de confirmar en GitHub** que terminó bien y
que el paquete es privado, y de probar una instalación desde `ghcr.io`. Instalación: `INSTALL.md`, «Desde el registro».
Ensayo local: `scripts/test_registry.sh` (actualización desde 0.19.0: PASS). El último arreglo de `publish.yml` no tuvo
nueva revisión de Codex.

## AUDITORÍA GENERAL: CORRECCIONES (2026-12-21, sin migración; sin push; `:8480` en `be5f503`)

Redesplegado `:8480` con autorización: servicios sanos bajo `ztnms_app` (sin superusuario, sin errores de permisos),
datos conservados, muestras nuevas. Respaldo previo `dist/respaldo-dev-20261221-0409.dump`; retorno `zt-nms:dev-b532f23`
(y quitar `ZTNMS_DB_APP_USER`/`ZTNMS_DB_APP_PASSWORD` del `.env` si se quiere volver al superusuario).

Corregidos G1–G4, M1–M5, M7, B1, B2, B4, B5; M6 medido. Detalle, veredictos de Codex y pendientes:
[`INFORME-2026-12-21.md`](INFORME-2026-12-21.md). Suite bajo el rol sin superusuario: 1879 pasadas, 0 fallidas, 40 omitidas.
Suite normal: 1907 pasadas, 3 fallidas: dos de Salud por aislamiento entre pruebas (corregidas; respaldo + salud 19/19) y
`test_alert_rule_index.py::test_timing_with_many_batches...` (compara velocidades, falló por carga, sola pasa 3/3, sin
tocar). No se repitió la suite completa tras ese ajuste de pruebas. Instalación anterior → paquete `0.19.1-dev.1`: PASS,
con servicios bajo `ztnms_app`, respaldo, restauración, cambio de clave y vuelta a 0.19.0.

## TRAPS: TRES CASOS DE LA QUINTA RONDA (2026-12-18, `2277a60`, sin migración; sin push; `:8480` sigue en `b532f23`)

Las pérdidas heredadas se suman a lo perdido entretanto, las recientes viajan con su hora y vencen solas, y una fila dañada
no impide arrancar. **Codex, sexta ronda: con observaciones** (cierra 1 y 3; 2 en parte). Abiertos, sin corregir: (1) un lote
correcto baja `unrecovered` sin cambiar `failing`, no se anota al momento y un reinicio puede dejar «Degradado» hasta el
siguiente trap (`trapd.py:873-878`, media); (2) una señal escrita por `b532f23` pierde la ventana reciente al actualizar
(ningún paquete publicado usa ese formato). Revisión general del proyecto: `dist/auditoria-2026-12-18.md` (fuera de git).

## TRAPS: PÉRDIDAS Y REINICIO (2026-12-18, `b532f23`, sin migración, ADR-113; sin push; `:8480` sigue en `68c1c52`)

`make test` sobre `b532f23`: ver el resultado en la conversación (1875+ pasadas). Corrige los dos casos límite de la ronda
anterior: las pérdidas se anotan en la señal de vida al instante, el receptor nuevo hereda lo no resuelto y las de los
últimos 5 min, y no manda señal hasta poder leerlo; solo un trap de un nodo guardado cierra las pérdidas (un lote de
rechazados no). **Codex, quinta ronda: con observaciones**; abiertos, sin corregir (todos rebuscados): (1) si la lectura
inicial falla y luego funciona, lo heredado puede pisar lo acumulado (`trapd.py:796-797,866-867`); (2) la ventana heredada
se vuelve «pendiente»: un lote correcto la borra antes de 5 min y, sin tráfico, puede dejar «Degradado» sin salida
(`trapd.py:212,226,796-797`); (3) un contador heredado no convertible aborta el arranque (`trapd.py:796-802`). Decisión del
usuario pendiente: seguir o dar por cerrado.

## SALUD DE TRAPS Y `:8480` (2026-12-18, `68c1c52` + `71ebf59`, sin migración, ADR-113; sin push)

`make test` sobre `68c1c52`: 1875 pasadas, 9 omitidas, 0 fallidas; lint limpio. **`:8480` reconstruida y redesplegada** con
este código (imagen `zt-nms:dev` del 2026-12-18; copia previa de la base en el scratchpad de la sesión). Incluye la casilla
«para traps», el alcance por nodo (ADR-112), el conteo IPv4 y la tarjeta Traps (ADR-113). Verificado en vivo: sin la marca el
trap de `zt-atn-sim` se rechaza, con la marca llega, al desmarcar se rechaza otra vez. Usuario de prueba `prueba-traps`
(admin) creado en `:8480`; acceso en `dist/acceso-8480.txt` (fuera de git). `lab/scripts/send_test_trap.sh` manda el trap
(sin revisión de Codex). **Codex, tercera ronda: con observaciones**; abiertos, sin corregir: (1) al reiniciar `zt-trapd` se
borra la memoria de traps perdidos y su primera señal puede dar «Sano» (`trapd.py:144-145`, `metrics.py:208`); (2) un lote
solo de rechazados cuenta como «algo guardado» y puede borrar pérdidas pendientes (`trapd.py:210-211,329`). Siguen los bajos
C112-02 a 04 de ADR-112.

## TRAPS POR NODO: `bce6820` (2026-12-14, base `d0c2f87`, sin migración, ADR-112; sin push)

La community de un trap solo se acepta si es la del perfil que aplica al nodo de origen, sin caché. `make test`: 1869
pasadas, 9 omitidas, 0 fallidas; lint limpio. **Codex (solo lectura): con observaciones**; la media anterior queda cerrada,
sin críticos ni altos. Abiertos, sin corregir (todos de Codex):

- **C112-01, media:** `modules/selfhealth/metrics.py:151-163` cuenta orígenes IPv6 y `trapd` solo escucha IPv4
  (`trapd.py:702-709`): posible aviso falso de silencio.
- **C112-02, baja:** `core/inventory.py:376-401` compara como texto los ids de perfil de rol/por defecto; un valor no
  canónico puesto a mano en la base se resolvería distinto que en `effective_credential`.
- **C112-03, baja:** `trapd.py:118-119,177-178`: `labels` y `sites` ya no se vacían al borrar nodos.
- **C112-04, baja:** faltan pruebas de precedencia con los cuatro niveles a la vez, perfil superior sin marca y
  revocación dentro de un mismo lote (`tests/integration/test_trapd.py`).
- Sin medir: latencia en ráfagas con la consulta extra por datagrama (las pruebas de 1.000 y 2.000 traps pasan).

## PENDIENTE PARA LA PRÓXIMA VERSIÓN (anotado el 2026-12-11)

- **Pantalla «Agregar nodo»** (`modules/discovery/templates/new_node.html`, opción «Descubrir y elegir después»): dice
  «Nada se consulta periódicamente hasta que usted lo confirme» y es falso. El estado del nodo se consulta por SNMP cada
  `ZTNMS_STATUS_CHECK_S` (300 s, `modules/discovery/status.py`, si tiene perfil y el recolector no lo cubre), el nodo se
  redescubre cada 24 h de fábrica (`core/pipeline.py`) y los vecinos LLDP pueden refrescarse
  (`modules/topology/worker.py`). Hallado por Codex al revisar `INSTALL.md`; presente en `v0.19.0`. El usuario pidió
  solo anotarlo. `docs/INSTALL.md` ya lo describe bien.

- **Traps (resuelto en `main`, no en `v0.19.0`):** la web de `v0.19.0` no permite marcar un perfil «para traps» (los traps
  quedan rechazados salvo cambio en la base) y editar un perfil le quitaba la marca. Corregido en `f2eff9b`/`d0c2f87`;
  además la community se valida solo para los nodos que usan el perfil (ADR-112).

## ESCENARIO DE DEMOSTRACIÓN `zt-showcase` (2026-12-11, solo laboratorio)

Compose y guiones en `dist/showcase/` (fuera de git; acceso en `acceso.txt`), web `http://192.168.0.222:8502`, imagen
`zt-nms:0.19.0`, equipos simulados y grafo ficticio. Usa `ollama-general` (solo consultas) por pedido del usuario. Marca
de traps puesta directamente en la base. Bajar: `docker compose -p zt-showcase down` (sin `-v` para conservar datos).

## DOCUMENTACIÓN posterior a `v0.19.0` (2026-12-11, solo texto)

`docs/INSTALL.md`, «Primer ingreso»: reescrito y corregido tras tres revisiones de Codex (`0b7f62b`, `dff2422`,
`034b07c`). Las dos últimas frases sobre el redescubrimiento (política frente a `0`; sin reintento si el primero no quedó
registrado) se añadieron después, **sin revisión de Codex**, por decisión del usuario. El paquete `0.19.0` conserva el
texto anterior.

## VERSIÓN `v0.19.0` (2026-12-10, tag sobre `810ae60`; sin push, sin instalar en producción)

Autorizada por el usuario. Respecto de `c3d4c90` (revisado por Codex) solo cambia el número de versión.

- `make test`: 1863 pasadas, 0 fallidas, 9 omitidas.
- Con el paquete oficial: instalación limpia (con respaldo y restauración), actualización desde 0.18.0 y desde
  0.19.0-rc.2, proxy HTTPS y bind: PASS (`dist/proofs/ux/lote41/`).
- Paquetes: `dist/zt-nms-0.19.0-offline.tar.gz` y `dist/zt-nms-fuente-0.19.0.tar.gz`, cada uno con su `.sha256`.
- El `.sha256` del paquete offline nombra `dist/...` (igual que en versiones anteriores): `sha256sum -c` se ejecuta desde
  el directorio que contiene `dist/`; en un servidor con los dos archivos juntos falla. Sin corregir.
- Sin probar en equipos reales. Migraciones nuevas desde 0.18.0: aplican con `install.sh` (probado en la actualización).
- Abiertas (mejoras según Codex): POP obsoleto en una importación que esperó la cola; mensaje y `sent_credentials`
  inexactos tras un envío parcial.

## RONDA EXTRA: `c3d4c90` (2026-12-10, base `a861587`, sin migración nueva)

Autorizada por el usuario para que las conexiones SSH no lean configuración local. Sin tag, push ni versión oficial.

- `make test`: 1863 pasadas, 0 fallidas, 9 omitidas. Instalación limpia, actualización desde 0.18.0 y desde rc.2, proxy
  y bind: PASS (`dist/proofs/ux/lote40/`). Las tres pruebas nuevas fallan sin la corrección.
- `:8480` y `:8501` en `c3d4c90`, sanos. Respaldo previo: `backups/pre-c3d4c90-20261210.dump`.

**Codex (estático): el hallazgo de la contraseña SSH queda CERRADO, sin bloqueantes de código; laboratorio sí;
producción y equipos reales sí en el alcance revisado, a condición de registrar la evidencia de ejecución sobre la
versión exacta** (la de arriba, posterior a su informe). Equipos reales: con SSH directo desde zt-nms al equipo.

- Garantía comprobada: la contraseña llega hasta el socket con el bloqueo tomado; el sistema operativo puede
  transmitirla o retransmitirla después.
- Mejoras abiertas: POP obsoleto en una importación que esperó la cola (afecta también solo SNMP); mensaje y
  `sent_credentials` inexactos tras un envío parcial (afecta además la reserva de línea de consola).

Pendiente del usuario: autorizar el tag `v0.19.0` y la versión oficial.

## RONDA CORTA: `a861587` (2026-12-10, base `0407d9e`, sin migración nueva)

Autorizada por el usuario solo para los dos bloqueantes de `0407d9e`. Sin tag, push ni versión oficial.

- `make test`: 1860 pasadas, 0 fallidas, 9 omitidas. Instalación limpia, actualización desde 0.18.0 y desde rc.2,
  proxy y bind: PASS (`dist/proofs/ux/lote39/`).
- Las tres pruebas nuevas fallan sin la corrección; el interbloqueo se reprodujo.
- `:8480` y `:8501` en `a861587`, sanos.

**Codex (estático, sin ejecutar pruebas): laboratorio sí con observaciones; producción y equipos reales no; no
recomienda el tag `0.19.0`.**

- Interbloqueo borrar nodo / guardar acceso CLI: **cerrado**.
- Contraseña del login SSH: **parcial** (cerrado en conexión directa). Con `ProxyJump` el búfer consultado es el del
  canal interior y puede reportar cero; con `ProxyCommand` hay además una **regresión** (el adaptador no tiene
  `get_write_buffer_size()`). Ambos solo se activan con un archivo de configuración SSH local. Comprobado por Claude
  Code: la imagen del producto no lo trae (usuario `ztnms` con HOME `/nonexistent`, sin `/etc/ssh`, sin montaje en
  Compose). Corrección posible, sin aplicar: no leer configuración SSH local (`config=None`).
- Mejoras abiertas: POP obsoleto en una importación que esperó la cola (**la única que afecta a una instalación solo
  SNMP**); mensaje y `sent_credentials` tras un envío parcial.

Pendiente del usuario: seguir corrigiendo, o etiquetar `0.19.0-rc.3` como piloto (solo SNMP, sin credenciales CLI).

## RONDA SOBRE LOS HALLAZGOS: `0407d9e` (2026-12-10, migración 0050), en `:8480` y `:8501`; SIN tag

Autorizada por el usuario: «corrige los hallazgos de Codex y avísame antes del tag». Dos vueltas: `e00dd1a` (hallazgos
sobre `d69d07c`; Codex dejó dos puntos parciales, `lote37`) y `0407d9e` (esos dos).

**Sobre `0407d9e`:** `make test` **1857 pasadas, 0 fallidas, 9 omitidas**; instalación limpia, actualización desde 0.18.0
y desde 0.19.0-rc.2, proxy HTTPS y `bind`: **PASS** (`dist/proofs/ux/lote38`). `:8480` actualizado con `OLLAMA=0`,
datos conservados; respaldo previo `backups/pre-0407d9e-20261210-1533.dump`.

**Codex (estático, `lote38/codex-informe.md`): laboratorio sí; producción y equipos reales NO; no recomienda el tag
`0.19.0` como versión de producción.** Sin corregir:

1. **Alta, bloqueante** — la contraseña del **inicio de sesión SSH** (equipo directo o servidor de consolas) puede quedar
   en el búfer del transporte tras soltar el bloqueo (leído en `asyncssh`; la entrega tardía es deducida).
2. **Alta operacional, bloqueante** — borrar un nodo con credenciales propias puede interbloquearse con guardar su acceso
   CLI (deducido).
3. **Mejoras** — con `ProxyCommand`/`ProxyJump` en la configuración SSH local la comprobación nueva no sirve o falla; una
   importación que esperó la cola puede usar un POP ya borrado; tras un envío parcial el mensaje y `sent_credentials`
   afirman que no se envió.

## PREPARACIÓN DE LA VERSIÓN OFICIAL: `bf42032` (2026-12-10, migración 0049), en `:8480` y `:8501`

Pedido del usuario: aplicar el ajuste de la prueba, repetir los ensayos y «terminar todo» para tener lista la versión
oficial para producción. Se interpretó como cerrar lo pendiente y dejar `:8480` al día; **sin versión, tag, push ni
candidata**.

**Cambios:** prueba de aceptación ajustada; migración 0049 (`cli_send_gate`) y bloqueo del sitio (nada heredado cambia
mientras sale la contraseña); autorizar ya no puede interbloquearse con una edición del nodo; el catálogo dice que el
equipo no respondió.

**Sobre `bf42032`:** `make lint` limpio (en `d69d07c`; después solo cambió una prueba), `make test` **1843 pasadas, 0
fallidas, 9 omitidas**; instalación limpia con respaldo y restauración, actualización desde 0.18.0 y desde 0.19.0-rc.2,
instalación con proxy HTTPS y con `bind`: **PASS**. Evidencia `dist/proofs/ux/lote35` (suite, Codex) y `lote36` (ensayos).
La suite corrió sobre el código de `d69d07c`.

**`:8480`:** estaba no disponible (imagen vieja y base ya migrada por las pruebas). Actualizado con `OLLAMA=0` (sin la red
de `ollama-general`); `/health/ready` ok; 11 nodos, 35 alertas, 18 usuarios y las alertas #382/#383 conservadas;
credenciales descifran. **Las 5 líneas SAFE piden autorización.** Respaldo previo `backups/pre-bf42032-20261210-1402.dump`;
imagen anterior `zt-nms:dev-antes-bf42032` (volver exige restaurar el respaldo).

**Codex sobre `d69d07c` (estático, `lote35/codex-informe.md`): laboratorio aislado sí; producción y equipos reales
pendientes.** Cerrados: interbloqueo de la primera confirmación SAFE, mensaje de catálogo y prueba. Sin corregir:

1. **Media** — renombrar por SQL una clave `cli.default*` o `TRUNCATE` no pasan por la compuerta (sin ruta en la aplicación).
2. **Media** — asignación masiva frente a una edición global o un borrado de nodos puede interbloquearse y no se recupera
   por fila (deducido).
3. **Media** — bajar la migración 0049 con la aplicación en marcha puede interbloquearse (bajar con servicios detenidos).
4. **Media** — esperas cruzadas entre envíos y cambios de configuración; permisos de `LOCK TABLE` si se separan roles.
5. **Parcial** — cierre del bloqueo ante cancelación durante la adquisición.
6. **Abierto** — envío diferido de `asyncssh` en un intercambio de claves; pool de conexiones y escala sin medir.

## INSTALACIÓN Y ACTUALIZACIÓN SOBRE `d939461` (2026-12-10): sin candidata ni tag

Pedido del usuario: `make test-install` y `make test-upgrade` sobre `d939461`, avisando antes de cualquier candidata o tag.
Paquete de ensayo (no es candidata): `dist/zt-nms-0.18.0-prueba.d939461-offline.tar.gz`, construido desde `d939461`.
Evidencia: `dist/proofs/ux/lote34`.

| Ensayo | Tal como está en el repositorio | Con la prueba de aceptación ajustada |
|---|---|---|
| Instalación limpia (incluye respaldo y restauración) | **FAIL** | PASS |
| Actualización desde 0.18.0 | **FAIL** | PASS |
| Actualización desde 0.19.0-rc.2 | **FAIL** | PASS |

**Causa de las tres fallas:** `tests/e2e/test_installed.py` (`check_inventory`) sigue la redirección del alta, que desde
`d1ef006` lleva a `…/catalog`, y busca ahí el estado «sin respuesta», que esa pantalla no muestra. El ajuste consulta la
ficha del nodo (`dist/proofs/ux/lote34/ajuste-prueba.patch`, **sin aplicar** en `main`).

**Observado, sin corregir:** tras agregar un equipo que no responde, la pantalla de catálogo solo dice «Sin catálogo
todavía: revise Incorporación en la ficha»; la prueba no encontró ahí el estado «sin respuesta».

No se corrieron `test_install_proxy.sh` ni `test_install_bind.sh`.

## CONTRASEÑA EN ESPERA, `collect_cli.py` E INTERBLOQUEO: `d939461` (2026-12-10, sin migración nueva)

Ronda autorizada por el usuario sobre lo abierto de `66ae9fe`.

**Pruebas:** `make lint` limpio. Suite completa sobre `d939461`: **1837 pasadas, 2 fallidas, 9 omitidas**
(`dist/proofs/ux/lote33`). Las dos fallas eran `test_cli_pool.py` (dejaba la lista de credenciales sin confirmar y el
bloqueo nuevo, correctamente, no enviaba); ajustada la prueba, 5/5. La suite completa **no se repitió** tras ese ajuste de
prueba. Los caminos del producto que conectan no llevan cambios sin confirmar en nodo ni credenciales (revisado en código).

**Codex (estático, `lote33/codex-informe.md`): laboratorio aislado con credenciales sintéticas con observaciones; equipos
reales NO.** `collect_cli.py` **cerrado**; interbloqueo en lote **cerrado para ese cruce**; contraseña en espera **parcial
(alta)**. Sin corregir:

1. **Alta** — SSH directo: cambiar el puerto global/de sitio, o insertar una lista de credenciales de mayor precedencia,
   justo después de leerlos no toca ninguna fila bloqueada; la contraseña sale al destino anterior (clave aún aceptada).
2. **Baja (supuesta)** — en `asyncssh`, durante un intercambio de claves el paquete puede quedar en cola y salir después de
   soltar el bloqueo; la prueba no cubre ese caso ni `keyboard-interactive`.
3. **Media (deducida)** — la **primera** confirmación de una línea SAFE puede cruzarse con una edición del nodo que toma
   `FOR UPDATE` (interbloqueo).
4. **Menor** — el cierre del bloqueo no está protegido contra una segunda cancelación; una prueba no libera su último intento.

Siguen sin medir el consumo del pool y la escala.

## HALLAZGOS DE `ca0d3c2` CORREGIDOS EN PARTE: `66ae9fe` (2026-12-10, ADR-111 adenda, migración 0048)

Orden del usuario: corregir los 5 hallazgos de Codex sobre `ca0d3c2` y el caso del operador que cambia credenciales.

**Pruebas:** `make lint` limpio; suite completa **1832 pasadas, 0 fallidas, 9 omitidas** (`dist/proofs/ux/lote32`).

**Codex (estático, `lote32/codex-informe.md`): laboratorio aislado con credenciales sintéticas con observaciones; equipos
reales NO.**

| Caso | Estado según Codex |
|---|---|
| 1. Conexión en espera | **Parcial (alta):** un cambio confirmado *durante* la comprobación (entre sus consultas) todavía pasa |
| 2. Reaparece al deshacer | Cerrado |
| 3. `collect_cli.py` | **Parcial:** la configuración OpenSSH local (`KnownHostsCommand`, `VerifyHostKeyDNS`) puede aportar confianza |
| 4. Pantalla vieja y carreras al conceder | Cerrado (la credencial del servidor de consolas no entra en el vínculo SAFE) |
| 5. Lista en lote | Cerrado |
| 6. Operador que cambia credenciales | Cerrado |

Nuevos, sin corregir:
- **Media** — posible interbloqueo entre guardar los valores globales y conceder en lote (orden inverso de filas); deducido,
  no reproducido.
- **Media** — la comprobación abre otra sesión de base; `run_commands` (consola web) retiene la suya: con el pool saturado el
  login se bloquea hasta agotar el tiempo. Sin medir.
- **Media** — la lista y los disparadores crecen con el inventario (reemplazar la lista global recorre miles de nodos). Sin medir.
- La bajada 0048→0047 pierde las autorizaciones; solo probada en una base sin nodos.

## EXCEPCIÓN DE IDENTIDAD `ca0d3c2` (2026-12-10, ADR-111, migración 0047)

Orden del usuario: «corrige la excepción de identidad antes de pensar en equipos reales». Decisiones suyas: eliminar la
transición SSH; Telnet con autorización por nodo; consola SAFE con confirmación por línea.

**Pruebas:** `make lint` limpio; suite completa **1815 pasadas, 0 fallidas, 9 omitidas** (`dist/proofs/ux/lote31`). Dos
pruebas de diagnóstico fallaban al reconstruir el laboratorio (el simulador de consola anota `session=` desde ADR-103 y corría
una imagen vieja); se ajustaron las pruebas, no el producto.

**Codex (estático, `dist/proofs/ux/lote31/codex-informe.md`): laboratorio aislado con credenciales sintéticas con
observaciones; equipos reales NO. El hallazgo 1 del lote25 sigue abierto.** Sin corregir, a decisión del usuario:

1. **Alta** — una conexión ya preparada (en espera de cupo o de línea) envía la contraseña aunque entretanto se revoque la
   autorización, cambie el destino o se revoque la clave SSH (`cli/service.py`, `cli/console.py`, `core/ssh_hostkeys.py`).
2. **Alta** — con método o puerto heredados del sitio o globales, cambiar y volver reactiva la autorización. Un operador puede
   además cambiar la cadena de credenciales de un nodo Telnet autorizado sin nueva autorización.
3. **Alta si se usa con equipos reales** — `tools/collect_cli.py` acepta claves nuevas (`accept-new`) y usa Telnet sin
   autorización.
4. **Media** — el token del formulario es un hash del contenido: una pantalla anterior a un cambio y su reversión puede volver
   a conceder; no se bloquean sitio, valores por defecto ni servidor al conceder.
5. **Media** — la sección de autorizaciones ignora el filtro del lote, descarta en silencio lo que pase de 500 y no muestra la
   credencial SAFE.
6. Menor — los disparadores borran permisos sin dejar evento de revocación en la auditoría.

No ejecutado por Codex: suite, carreras y subida/bajada de la migración. La bajada de 0047 no se probó tampoco aquí.

## HALLAZGO 1 Y PRUEBAS SIN `ollama-general` `b127eae` (2026-12-10)

- Suite (`lote30`): **1813 pasadas, 0 fallidas, 9 omitidas** (las 2 de más son las de Ollama real), **7 excluidas**. `:8501` en `ux-b127eae`.
- **Codex (`lote30/revision/codex-informe.md`), estático:** ambos **cerrados**; laboratorio con observaciones; equipos reales NO.
- **Abierto (baja):** la prueba de `session_setup` no comprueba qué comando recibió (`test_cli_reach.py`). Siguen los puntos 2 a 4
  de `00a358a` (auditoría `cli.run`).

## TRES PUNTOS DE LA CONSOLA CLI `00a358a` (2026-12-09, sin migración nueva)

- Corregidos los puntos 1 a 3 de `b1f4d4b`. Suite (`lote29`): **1813 pasadas, 1 fallida**, 7 omitidas, 7 excluidas. La falla es
  `test_ai_agent.py::test_end_to_end_with_the_real_ollama...` (el modelo no devolvió el formato pedido); no se repitió. `:8501` con
  `ux-00a358a`.
- **Atención:** esas pruebas usan por defecto el contenedor `ollama-general`, contra la regla de no usarlo: las corridas de
  `make test` hechas en este equipo lo consultaron. **Corregido el 2026-12-10:** las pruebas con Ollama real solo corren si
  `ZTNMS_TEST_OLLAMA_URL` lo nombra; ya no se busca el contenedor.
- **Codex (`lote29/revision/codex-informe.md`), estático: laboratorio con observaciones; equipos reales NO.** Rotación de
  contraseña **cerrado**; primer comando y auditoría **parciales**. Abiertos, sin corregir:
  1. **Media, corregida el 2026-12-10:** si falla `session_setup` tras el prompt ya no se registra «Sin acceso» (cuenta el prompt).
  2. **Media:** un commit de auditoría de resultado incierto puede duplicar `cli.run` (respaldo en la transacción del llamador).
  3. **Media:** el commit de auditoría pide otra conexión del pool sin plazo propio.
  4. Parte del punto 3: si entra el respaldo, o falla `finish()`, o se cancela la ejecución, la entrada aún puede perderse.

## RONDA DE LA COLUMNA CLI `b1f4d4b` (2026-12-09, migración 0046)

- Corregidos los 3 medios y el bajo del informe de `f58c3ab`. Suite: la de `lote27` dio 2 fallas (sustituto de prueba sin `stamp`
  ni `started`); sobre `8971249`: **1811 pasadas, 0 fallidas** (`lote28`). `:8501` con `ux-b1f4d4b`.
- **Codex (`lote27/revision/codex-informe.md`), estático: laboratorio con observaciones; equipos reales NO.** Clave por puerto y
  enlace a la consola física **cerrados**; «Listo» y resultado guardado **parciales**.
- **Abiertos, sin corregir (no se abre otra ronda sin orden del usuario):**
  1. **Media:** una rotación de contraseña entre resolver la credencial y calcular el sello atribuye el resultado a la nueva.
  2. **Media:** login correcto con fallo del primer comando no se registra (puede persistir «Sin acceso»).
  3. **Parte del punto 3:** el commit de `cli.run` espera a la escritura de la nota; empates y orden por reloj de preparación.
  4. **Bajas:** `states` carga todo el catálogo de credenciales y lee las claves dos veces; el poller escribe aunque nada cambie.
  Sigue abierta la excepción de identidad previa (transición, Telnet, SAFE) y los dos abiertos de `e51ebda`.

## CONSOLA CLI SIMPLIFICADA `f58c3ab` / `2273031` (2026-12-09, sin migración, ADR-110)

- Menú de comandos primero; acceso, identidad SSH y consola SAFE plegados; columna accionable en la pestaña CLI. Suite sobre
  `2273031`: **1809 pasadas, 0 fallidas** (`lote26`). `:8501` con la imagen `ux-cli` (`f58c3ab`; el commit posterior solo cambia
  un comentario y dos pruebas). Vista en Chromium con HTML renderizado de datos del simulador; no se navegó en `:8501`.
- Pendiente: los recorridos de `tests/browser/manual_cli_flow.py` (fuera de la suite) pueden necesitar abrir las secciones plegadas.
- **Codex (`lote25/revision/codex-informe.md`), estático sobre `f58c3ab`: laboratorio con observaciones; equipos reales NO.** Sin corregir:
  1. **Alta, previa:** la garantía de identidad tiene excepciones (transición SSH activa, Telnet, línea SAFE antes del prompt).
  2. **Media:** el estado SSH se calcula por nodo y la conexión verifica por puerto («Listo» o «Revisar clave» falsos).
  3. **Media:** «Listo» sin intento previo o sin comandos en el perfil; un fallo anterior sigue valiendo si cambia la IP o la contraseña.
  4. **Media:** discovery/diagnóstico pueden pisar `node.attrs.cli_reach`; la nota se escribe antes de la auditoría con otra conexión del pool.
  5. **Baja:** el enlace «o usar la consola física» abre el acceso, no la sección SAFE.

## RESULTADO DE LA RONDA `e51ebda` (2026-12-09, migración 0045)

- Corregidos los tres medios de `b4eff60`: generación por fuente (ADR-109), bloqueo exclusivo solo al escribir y «conflicto» en el
  resumen. Suite: **1808 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`lote24`).
- **PostgreSQL de revisión:** `zt-review-db` (sin red, socket) y `zt-review-neo4j` (sin red). El sandbox de Codex no puede abrir ningún
  socket; las pruebas las lanzó un ejecutor externo (`lote24/ejecutor.py`) en un contenedor sin ruta hacia fuera, a pedido de Codex.
  Codex corrió con `workspace-write` (solo la copia desechable), no `read-only`.
- **Codex (`lote24/revision/codex-informe.md`), con ejecución real: laboratorio aprobado con observaciones; equipos reales NO.**
  54 pruebas pedidas pasan; reproducciones propias 3 pasan y 2 fallan. Interbloqueo **cerrado**, A→B→A **cerrado**, resumen **parcial**.
- **Abiertos, sin corregir (no se abre otra ronda sin orden del usuario):**
  1. **Media, regresión de esta ronda:** `sync.py` ya no comprueba la generación entre la prueba de conexión y el snapshot: si la
     dirección cambia durante la prueba, el snapshot consulta la dirección anterior con la credencial anterior (la respuesta se descarta).
  2. **Parcial (resumen):** con captura incompleta, una fila de la rama padre sigue saliendo «responde=sí» (encabezado «INCOMPLETA»).
  3. Sin verificar: actualización desde 0044 con fuentes preexistentes (solo inspeccionada por Codex).
  Siguen los tres bajos de `b4eff60` y los límites aceptados.

## RESULTADO DE LA RONDA `b4eff60` (2026-12-09)

- Suite: **1804 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`lote23`). `:8501` en `b4eff60`.
- **Codex (`lote23/revision/codex-informe.md`): laboratorio aprobado con observaciones; equipos reales NO aprobada.** Ejecutó 91 pruebas
  unitarias y el driver de Neo4j; **no pudo levantar PostgreSQL** (sin servidor ni timescaledb/vector en su entorno): las 13 pruebas de
  integración solo se recolectaron. Cierre: C-03.1 y C-03.2 cerrados; C-04.1 y C-04.2 cerrados por inspección; **C-04.3 parcial**.
- **Abiertos, sin corregir (no se abre otra ronda sin orden del usuario):**
  1. **Media:** interbloqueo posible entre dos operaciones sobre la misma fuente (ambas toman `FOR SHARE` y luego actualizan); la
     sincronización conserva el bloqueo durante el snapshot remoto.
  2. **Media:** un cambio de URI A→B→A deja pasar una respuesta anterior a ambos cambios (la guarda compara solo la URI).
  3. **Media:** el resumen de columnas mezcla filas de ramas solapadas (una rama padre aporta una fila y la columna `absent` sale «sí»,
     aunque con aviso de discrepancia).
  4. **Baja:** la rama de error de `cache.get` puede devolver la caché de la URI anterior como «stale».
  5. **Baja:** un formulario inválido sobre una fuente borrada a la vez puede dar 500.
  6. **Baja:** el resumen y la huella leen el walk en dos lecturas.
  Límites aceptados confirmados en ROADMAP: `bolt://` sin TLS, falsificación coherente de walk+.meta, grafía de `ZTNMS_SECRET_KEY`.

## RONDA DE LOS CINCO ABIERTOS DE `04605be` (2026-12-09, sin migración)

- **C-03.1:** el recolector cierra el walk y guarda su huella SHA-256 en el .meta (`# sha256`); el resumen la compara con el archivo y
  lee **todas** las ramas, también las columnas del perfil: un marcador por consulta planeada, cada fila dentro de una sección y bajo
  su OID, sin repetir, tantas como declara el .meta, «absent» sin filas y «ok» con filas. Mover una fila entre columnas o dejarla
  fuera de toda sección ya no da «completa».
- **C-03.2:** truncar o editar el valor de cualquier fila (también la última) cambia la huella: «INCOMPLETA». Sin `# sha256` (recolector
  anterior) también. **Límite aceptado:** quien edite a la vez el walk y el .meta (recalculando la huella) fabrica una captura coherente.
- **C-04.1:** `service.save(..., before=...)` toma el estado «antes» de la fila ya bloqueada y refrescada; la auditoría lo usa.
- **C-04.2:** borrar la fuente entre la carga y el guardado vuelve a la lista con un aviso (`SourceGoneError`); dos altas con el mismo
  nombre a la vez dan el error del formulario (la restricción única se traduce).
- **C-04.3:** al cambiar la URI se borran la caché y el estado (`never`, sin errores ni resumen) de la fuente; probar, sincronizar y
  consultar guardan su resultado solo si la fila sigue con la dirección preguntada (bloqueo compartido de la fila), si no
  responden «La dirección de la fuente cambió mientras se consultaba». Pruebas con dos sesiones en
  `tests/integration/test_datasources_races.py`.

## RESULTADO DE LA RONDA `04605be` (2026-12-09)

- Suite: **1795 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`lote22`). `:8501` en `04605be`.
- **Codex (`lote22/revision/codex-informe.md`): laboratorio aprobado con observaciones; equipos reales NO aprobada.** Ejecutó 89 pruebas
  unitarias (resumen, recolector, fuentes) y cargó el driver de Neo4j; no ejecutó integración, PostgreSQL, Neo4j ni navegador.
- **Abiertos, sin corregir (decisión del usuario: no abrir otra ronda sin su orden):**
  - **C-03.1 (media):** el cotejo por rama omite las columnas del perfil: mover una fila de una columna a otra sección deja «completa».
  - **C-03.2 (baja):** truncar el valor de la última fila (`INTEGER: 1` → `INTEGER:`) deja «completa».
  - **C-04.1 (media):** la auditoría toma el estado «antes» antes de bloquear la fila; con ediciones concurrentes puede atribuir mal.
  - **C-04.2 (media):** un borrado entre la carga y el guardado, o dos altas con el mismo nombre, dan 500.
  - **C-04.3 (media):** al cambiar la URI se conservan estado y caché del servidor anterior; una prueba iniciada antes puede dejar la nueva
    URI «conectada» con la respuesta del servidor anterior.
  - Límites aceptados por decisión: `bolt://` sin TLS (revisar antes de conectar a un Neo4j o equipo real), falsificación coherente
    de walk y .meta, grafía de `ZTNMS_SECRET_KEY` (ROADMAP, «Límites aceptados»).

## RONDA DE LAS CUATRO MEDIAS DE C-03 Y C-04 (2026-12-09, sin migración)

- **Orden del usuario:** corregir las medias; `bolt://` sin TLS **no se corrige**: queda documentado como límite del laboratorio
  (ROADMAP, «Límites aceptados») y debe revisarse antes de conectar a un Neo4j o equipo real. C-01 y C-02 sin más cambios.
- **C-03:** el recolector pone `# rama <oid>` antes de las filas de cada consulta; el resumen lee cada rama fuera del perfil por
  separado (todas sus filas bajo su prefijo, sin repetir, tantas como declara el .meta, y «absent» sin filas / «ok» con filas), de
  modo que una rama solapada ya no desactiva el cotejo de las demás. Un marcador repetido o de una consulta no planeada la deja
  incompleta. Un walk sin marcadores (recolector anterior) se lee como incompleto.
- **C-04:** una credencial ilegible, dañada, de otra clave o mal formada nunca lanza: «vuelva a escribirla» al probar y sincronizar;
  el guardado valida contra la fila ya bloqueada y refrescada (una edición vieja no restaura una URI ya reemplazada); no se guarda
  una contraseña nueva para una dirección que ya no se acepta; el formulario no dice «sin cambios» en ese caso.
- **Fixture de navegador:** `scripts/test_correlation_isolated.sh` pasa la IP numérica del contenedor de Neo4j.

## CORRECCIÓN DE C-01 A C-04 (2026-12-09, sin migración)

- **C-01:** el formato ligado lleva una etiqueta con clave (HMAC con la clave de la instalación) sobre dirección y contraseña: una
  contraseña anterior, con los caracteres que tenga, no puede hacerse pasar por una ligada.
- **C-02:** `bolt+ssc://` ya no se acepta; `bolt://` solo con dirección numérica o `localhost`; con nombre, `bolt+s://` (certificado
  verificado). Un nombre de contenedor del laboratorio aislado se inserta a mano (`tests/browser/corr_env.py`).
- **C-03:** el recolector escribe `# consultas N` y un `# plan <oid>` por consulta; el resumen exige un único aviso, un plan sin
  repetidos, un registro por consulta planeada (ni duplicados ni ajenos) y, fuera del perfil, filas del .meta = filas del walk.
  **Límite:** quien edite a la vez walk, .meta, aviso y plan puede fabricar una captura coherente; el resumen detecta accidentes, no
  falsificaciones con acceso a los archivos.
- **C-04:** una fuente guardada antes sigue editable y desactivable sin cambiar su dirección (aunque sea `neo4j://`); el formulario
  dice que la contraseña hay que reescribirla; probar o sincronizar da un resultado en pantalla, no un 500.

## CORRECCIÓN DE LOS DOS ALTOS ABIERTOS (`a88da67`, 2026-12-09, sin migración)

- Neo4j: la contraseña se guarda ligada a su dirección y no se envía si esta cambia por cualquier vía; las guardadas antes quedan
  sin envío hasta reescribirlas; solo URI directas (`bolt`, `bolt+s`, `bolt+ssc`), sin `neo4j://`.
- Resumen: el recolector anuncia `# consultas N`; «Captura: completa» exige un registro por cada una (un walk anterior se lee como
  incompleto). Suite: **1773 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`lote20`). `:8501` en `a88da67`. Sin revisión nueva de Codex.

## RESULTADO DE LA RONDA DE CIERRE (`ab4075f`, 2026-12-09, sin migración)

- Suite sobre `ab4075f`: **1771 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`dist/proofs/ux/lote19/`). Antes, sobre `ec9bb69`: 1770/0
  (`lote18`).
- **Codex, revisión final** (`lote18/revision/codex-informe.md` sobre `ec9bb69`; segunda pasada `lote19/revision/codex-informe.md`
  sobre `ab4075f`): **laboratorio con observaciones; equipos reales no aprobada.** Corregido tras la primera: la contraseña de
  Neo4j ya no sigue a una dirección cambiada al editar, el resultado de una prueba de IA se descarta si la configuración cambió, el
  error de la fuente se oculta a lectores, «completa» exige que no falle ninguna consulta, y los diagnósticos no llevan datos del
  equipo. **Abiertos tras la segunda** (sin corregir, límites conocidos):
  - **Alta:** fuentes heredadas con dirección y contraseña ya mal asociadas; una URI `neo4j://` puede autenticar en otro servidor
    que anuncie el clúster.
  - **Alta:** «Captura: completa» tolera la ausencia del registro de una rama fuera del perfil si coinciden marca y total.
  - **Media:** un error al abrir el walk puede imprimir la ruta en un traceback; las API de transporte del POP y del nodo devuelven
    a un lector el error del conector.
  - **Baja:** si otro administrador borra la fuente durante una edición rechazada, la respuesta es un 500.
- `:8501` sirve `ab4075f` (`zt-nms:ux-ab4075f`; anterior `ux-e1009ff`, copia del compose en `/root/docker-compose.ux-e1009ff.bak`
  del contenedor `zt-test-ux-dind`); 4 servicios sanos, sin errores en los logs.
- Paquete de código fuente para revisión externa: `dist/zt-nms-fuente-2026-12-09.tar.gz` (sin `.git`, sin `.env`, sin capturas con
  direcciones públicas; direcciones de la VM y códigos de sitio de ejemplo sustituidos). Sin push, tag ni candidata.
- **Hallazgo de la revisión del paquete:** `lab/vendor-images/CX.img` y `NE40E.img` (imágenes de disco VRP de Huawei, 1,1 GB cada
  una) estaban versionadas desde el commit `34430d2` aunque `.gitignore` y `CLAUDE.md` lo prohíben. Se sacaron del índice (siguen
  en el disco y en la **historia** de git, cuyo paquete pesa 815 MB). **Sin reescribir la historia:** decidirlo es del usuario. Las
  copias que `scripts/revision_codex.sh` entregó a Codex en revisiones anteriores las incluían.

## RONDA DE CIERRE (2026-12-08, sin migración)

Orden del usuario: una sola ronda, sin preguntas intermedias. Hecho: motor de IA sin mezcla de clave y destino en guardados
simultáneos; marca común de captura entre `.walk` y `.meta`, parada ante fallos de temporales, opciones validadas y encabezado
`CON FALLOS`; dos textos de la regla de datos; códigos de sitio de ejemplo sustituidos por inventados (`ZZ9xx`); roadmap con
porcentajes y límites aceptados (`ROADMAP.md`, «Estado vigente»). Resultado de la suite, Codex, `:8501` y paquete: más abajo.

## RONDA — cinco puntos de la regla de datos reales, solo documentación (`f0c3aff`, 2026-12-08)

Autorizada por el usuario. **Codex** (`dist/proofs/ux/lote17/revision/codex-informe.md`): **con observaciones**; los cinco puntos
quedan resueltos salvo uno en parte. Sin corregir (se propuso cerrar el tema):
- **Media:** `ROADMAP.md` (M17, «mapeos de OID») no repite que son los OID de definición, no los de instancia.
- **Media:** `CIERRE-V1.md` ofrece Telegram, Teams, SMTP y webhooks sin exigir destino interno para probar con eventos reales.
- Límite: el valor de fábrica de `ZTNMS_MAP_TILE_URL` sigue siendo el mapa público (`.env.example`, sin cambiar).

## RONDA — segunda corrección de la regla de datos reales, solo documentación (`5646de4`, 2026-12-08)

Autorizada por el usuario; incluye el riesgo de reconocimiento aceptado. **Codex** (`dist/proofs/ux/lote16/revision/codex-informe.md`):
**con observaciones** (lo anterior quedó resuelto). Sin corregir, a la espera del usuario:
- **Alta:** `INSTALL.md` mantiene OpenStreetMap como mapa base por defecto, contra la regla de `LAB.md`.
- **Media:** `INSTALL.md` admite ntfy público con token; la «copia externa» del respaldo y del `.env` (`INSTALL.md`, `POC-SITIO-1.md`,
  `CIERRE-V1.md`) no dice que sea fuera del servidor pero dentro de la red; «OID de varbind» debe ser el de definición, no el de
  instancia (puede llevar IP o MAC en el índice).
- **Baja:** las versiones de Neo4j y Zabbix/PRTG se piden y no están en la lista de lo que puede salir.

## RONDA — ninguna muestra de la red real se entrega, solo documentación (`e407b17`, 2026-12-08)

Autorizada por el usuario. La regla está en `LAB.md`, «Datos de la red real». Sin código ni suite (la última, 1763/0 sobre
`23190ed`). **Codex** (`dist/proofs/ux/lote15/revision/codex-informe.md`): **no aprobada.** Sin corregir, a la espera del usuario:
- **Alta:** `POC-SITIO-1.md` pide nombres, IP y salidas de diagnóstico sin decir que se quedan dentro.
- **Alta:** `BLOQUEOS.md` (M18) pide asociaciones nodo-sector, geometrías y sitios que se solapan.
- **Alta:** `ROADMAP.md` (M7b histórico) pide un respaldo con su clave sin exigir que sea sintético.
- **Media:** M15 no dice que usar una API externa de IA con datos reales los saca de la red.
- **Media:** las listas de «qué puede salir» de `LAB.md` y `CIERRE-V1.md` no coinciden; nombres de esquema, conteos y combinaciones
  de modelo y versión pueden distinguir una instalación (decisión del usuario).

## RONDA — captura incompleta y fallos al escribir (`23190ed`, 2026-12-08, sin migración)

Autorizada por el usuario como última ronda sobre estas herramientas. Suite sobre `23190ed`: **1763 pasadas, 0 fallidas, 7
omitidas, 7 excluidas** (`dist/proofs/ux/lote14/`). Con snmpsim: captura completa y captura cortada marcada `INCOMPLETA`; nunca
con un equipo real. **Codex** (`dist/proofs/ux/lote14/revision/codex-informe.md`): **laboratorio con observaciones; equipos reales
no aprobada, incluido compartir solo el resumen.** Sin corregir, a la espera del usuario:
- **Alta:** un `.meta` de otra captura con el mismo total pasa por `Captura: completa.`.
- **Alta:** si falla la escritura de los temporales del recolector (`branch.out`, `.err`, `.kept`), puede seguir y terminar en 0.
- **Alta:** quedan peticiones de muestras reales no walk (`ROADMAP.md` M1/M3 y M11; `BLOQUEOS.md` OSPF, LFIB, sesiones y traps;
  `LAB.md` capturas de un incidente).
- **Media:** «completa» significa que el recolector llegó al final, aunque fallen consultas (las columnas sí se marcan); la guía
  no corta si falla `mktemp`/`cd` y usa `$ZT` sin comillas; `LAB.md` promete de más sobre el anonimizador y `--extra`.

## RONDA — archivos privados, `.meta` sin dirección, solo Huawei y resumen (`7039311`, 2026-12-08, sin migración)

Autorizada por el usuario (la propuesta de la ronda anterior). Suite sobre `7039311`: **1757 pasadas, 0 fallidas, 7 omitidas, 7
excluidas** (`dist/proofs/ux/lote13/`). Comprobado con snmpsim y una dirección local sin respuesta; nunca con un equipo real.
**Codex** (`dist/proofs/ux/lote13/revision/codex-informe.md`): **laboratorio con observaciones; equipos reales no aprobada: no
ejecutar `--solo-huawei` contra un equipo real para compartir su resumen con esta versión.** `--solo-huawei` pide las 34 columnas
y el resumen no copia ningún dato. Sin corregir, a la espera del usuario:
- **Alta:** una captura interrumpida (filas ya escritas, sin estado en `.meta`) sale como `responde=sí` con conteo sin aviso; no se
  comprueba el final de la captura ni que `.meta` y `.walk` sean de la misma.
- **Alta:** si no puede restringir permisos, el conversor avisa, escribe igual y termina en 0.
- **Alta:** las salidas se abren por nombre y siguen enlaces (riesgo en carpetas donde otros pueden escribir).
- **Media:** `.meta` copia `--level/--auth/--priv` y la línea de versión sin validar; fallos de lectura o escritura del recolector
  quedan silenciados y pueden figurar como `absent`; `--branch-limit 0` quita el límite (anterior).
- **Media:** `ROADMAP.md`, `BLOQUEOS.md` y `LAB.md` aún nombran walks o muestras reales sin decir que no salen de la red.
- El diff que recibe Codex no incluye `docs/` (`scripts/revision_codex.sh`); evaluó los documentos de la copia.

## RONDA — resumen estructural del perfil Huawei (`0d3ad09`, 2026-12-08, sin migración)

Autorizada por el usuario. `tools/summarize_walk.py` informa por cada una de las **34** columnas Huawei del perfil si hay filas,
cuántas, tipo y forma del índice, sin valores. El walk y el anonimizador quedan **solo para uso dentro de la red del usuario**
(advertido en las herramientas y en `docs/LAB.md`). Los ópticos siguen sustituidos por el anonimizador (decisión del usuario).
Probado con snmpsim y grabaciones del laboratorio; nunca con un equipo real.

Suite sobre `0d3ad09`: **1751 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`dist/proofs/ux/lote12/`).
**Codex** (`dist/proofs/ux/lote12/revision/codex-informe.md`): **laboratorio con observaciones; equipos reales no aprobada.** El
resumen puede compartirse **solo** si sale de una captura propia y confiable y el operador acepta divulgar conteos, tipos, formas
y notas de consulta; no se halló copia literal de ningún dato. Sin corregir, a la espera del usuario:
- **Alta:** «responde=no» significa solo «sin filas reconocidas»; una captura sin ninguna fila sale con error y sin diagnóstico.
- **Alta:** el recolector puede reescribir `error` o `time-limit` como `absent`, y el resumen acepta un `.meta` vacío o ajeno.
- **Alta:** el resumen no acredita el descubrimiento (identificación, filtros, centinelas, escalas y umbrales).
- **Alta:** `docs/ROADMAP.md` (reanudación de M11) todavía pide adjuntar un walk anonimizado.
- **Alta (anterior):** `docs/LAB.md` promete código 2 ante «algún» valor original y usa `--secret` en la línea de comandos (queda
  en `ps` y en el historial); «sin secretos» del `.meta` no está garantizado.
- **Media:** conteos y formas permiten codificar datos con una entrada hostil; una fila malformada anula el informe; tipos y
  duplicados se cuentan por la forma escrita; los errores del conversor citan OID y valor; `--extra` bloquea solo algunos prefijos
  de rutas; `--branch-limit 0` quita el límite de tiempo.

**B2 y B4** quedaron corregidos en `dd49bf9` (sin desplegar). **A3, A4, A5, B3 y B5** siguen documentados sin corregir (tabla
más abajo). **M5 (resto) está resuelto** desde `f6aa844`: la misma VRF recibe un solo sustituto (comprobado 2026-12-08).
**Propuesta pendiente de decisión:** permisos 600 de los intermedios, `.meta` sin dirección, recolección solo Huawei y exactitud
del resumen; las tablas estándar del anonimizador se dejan para después.

## RONDA — anonimizador Huawei como lista cerrada (2026-12-08, sin migración)

Autorizada por el usuario. Ver adenda de ADR-108. En las grabaciones Huawei del laboratorio se conservan todas las filas que lee
el perfil. **Conocido y anterior:** tres de ellas terminan con código 2 porque una MAC o un nombre de interfaz (la descripción de
puerto LLDP es el nombre) sigue en otra columna estándar; falla hacia el lado seguro, sin corregir. **No compartir ni generar un
walk real hasta que el usuario lo confirme.**

Suite sobre `f6aa844`: **1745 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`dist/proofs/ux/lote11/`).
**Codex** (`dist/proofs/ux/lote11/revision/codex-informe.md`): **laboratorio con observaciones; equipos reales no aprobada; un
walk anonimizado NO debe compartirse tras una revisión ordinaria, aunque termine en 0.** Sin corregir:
- **Alta, rama Huawei:** el valor OID de una alarma sale íntegro y puede codificar texto; los arcos de índice numéricos (hasta 3,
  y los 4 primeros de BGP) no se validan; un par DNS `peer-001`, la IPv6 `2001:db8::1` o la zona `1` pueden quedar como estaban
  (la regla «ningún sustituto es real» no las cubre).
- **Alta, fuera de Huawei (anterior):** MPLS/pseudowire (nombres, vecinos, RD/RT), sysDescr, nombres e inventario, LLDP e IPv6;
  `.walk` y `.meta` quedan con datos reales y permisos del `umask`.
- **Media:** IPv4 especiales se conservan; sufijos de tag sin validar; dos MAC pueden recibir la misma identidad; el conversor
  funde OID duplicados sin avisar; mapa sin bloqueo y salida escrita aunque dé 2; índices fuera de la forma esperada se pierden.

## RONDA — fugas del anonimizador, B2 y B4 (2026-12-08, sin migración)

Autorizada por el usuario. Corregido: descripciones de ventilador y fuente, destino de alarma de cualquier codificación (también
`target-*`), vecino BGP con zona; una fila con índice que no se entiende **se descarta** en vez de salir; B2 (un usuario de solo
lectura no recibe el texto de la última falla); B4 (el estado de IA mira el motor que usa el asistente; MIB exige el nombre).

Suite sobre `dd49bf9`: **1742 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`dist/proofs/ux/lote10/`). Sin desplegar.
**Codex sobre `dd49bf9`** (`dist/proofs/ux/lote10/revision/codex-informe.md`): **laboratorio con observaciones; equipos reales no
aprobada. Las cuatro fugas NO quedan cerradas por completo;** el anonimizador solo sirve como paso previo dentro de la red del
operador, y su código 0 no autoriza compartir. Sin corregir, a la espera del usuario:
- **Alta:** un destino de alarma llamado `target-001` puede recibir ese mismo sustituto y salir intacto, con el detector en 0.
- **Alta:** las ramas completas de estado y óptica de Huawei (`.31.1.1.1`, `.31.1.1.3`) recogen columnas con texto libre
  (p. ej. `vendor_name`) sin regla de sustitución.
- **Alta (código anterior, análisis estático):** dos guardados simultáneos del motor de IA pueden dejar la URL nueva con la clave
  de la anterior.
- **Media:** los 4 octetos de zona BGP salen intactos; filas que pueden perderse con salida 0 (destinos `ff` texto/binario, índice
  de un arco, vacío, tipo DNS); IA, MIB, CLI y alerting pueden mostrar «Funciona» sin evidencia suficiente (el historial CLI
  ignora `cli.run`, que no registra `after.ok`).
- **Baja:** el nombre de cada fuente activa sigue visible para un lector. B2 corregido para el texto de las fallas.

**Documentados sin corregir por decisión del usuario (2026-12-08):**

| # | Hallazgo (Codex) |
|---|---|
| A3, M3 | Reconfirmar o retomar un lote en marcha puede mezclar opciones y atribuir a otra persona; en un caso la vista previa oculta el botón |
| A4 | El texto del evento dice «reglas de la carga» aunque las haya cambiado la ficha (el autor ya es correcto) |
| A5 | Con políticas superpuestas el evento no reconstruye toda la decisión |
| B3 | Varios «Probar ahora» simultáneos repiten las pruebas; sin plazo global |
| B5 | La muestra SNMP se corta antes de buscar credencial; SNMPv3 authPriv reintenta sin privacidad |
| Alta | Nodos de la versión anterior ya en `named` aún aplican una asociación de carga sin autor (0 en `:8501`) |
| Alta | «Probar ahora» consulta con su comunidad la IP nueva de un nodo editado y aún no redescubierto |
| M1 | La limpieza de lo no elegido puede borrar selecciones anteriores al registro de autor |
| M2 | Guardar la ficha sin nada marcado recupera `monitor_categories` antiguas |
| M4 | Un OID de lote se activa al cerrar la revisión también en nodos «elegir después» |
| M5 (resto) | La misma VRF queda con un nombre en el índice L3VPN y otro en el valor BGP de Huawei |

**Límites del anonimizador que no se tocaron:** números de alarma y de pseudowire visibles; `entPhysicalDescr`/`entPhysicalName`
no se sustituyen. **No compartir ni generar un walk real hasta que el usuario lo confirme.**

## RONDA — tres graves y walk Huawei (`7322804` + pruebas `b6adb53`, 2026-12-08, sin migración nueva)

Autorizada por el usuario. Suite sobre `7322804`: 1736 pasadas, 2 fallidas (esperaban que «elegir después» guardara política y
categorías); sobre `b6adb53`, solo pruebas y docs: **1738 pasadas, 0 fallidas, 7 omitidas, 7 excluidas** (`dist/proofs/ux/lote9/`).
**Sin desplegar:** `:8501` sigue en `e1009ff`.
**Codex sobre `7322804`** (`dist/proofs/ux/lote8/revision/codex-informe.md`): **laboratorio con observaciones; equipos reales no
aprobada.** Sin corregir, a la espera del usuario:
- **Alta:** el anonimizador deja pasar nombre/descripción de ventiladores y fuentes, destino de alarma no ASCII o que empieza por
  `target-`, IP en índice BGP con zona y los identificadores de alarma/PW, con el detector de fugas en 0 (reproducido con datos
  inventados). **No compartir walks Huawei.**
- **Alta:** nodos ya en `named` con una asociación de carga sin autor (versión anterior) aún la aplican (0 en `:8501`).
- **Alta:** «Probar ahora» SNMP consulta la IP nueva de un nodo editado y aún no redescubierto, con su comunidad.
- **Media:** `forget_unchosen` puede borrar selecciones previas al registro de autoría; guardar la ficha sin nada marcado recupera
  `monitor_categories` antiguas; reconfirmar un lote en marcha mezcla opciones; un OID de lote se activa en nodos manuales;
  el anonimizador puede perder filas por colisión de nombres.
- `scripts/revision_codex.sh` arma el diff solo con `src` y `tests`: `tools/` no va en `cambio.diff`.

## RONDA — residuos de propiedad, auditoría de autorización y autodiagnóstico (`e1009ff`, 2026-12-07, migración 0044)

Autorizada por el usuario en cuatro puntos. Commits `5624b21` (propiedad mira todas las filas; asociación vacía no bloquea la
edición), `8b1c14d` (ADR-107, migración 0044), `eedc3d8` (ADR-108) y `e1009ff` (tres defectos propios del autodiagnóstico:
`alerting` sin reglas propias salía «Con fallas»; `cli` y `ai` decían «Funciona» sin probar nada). Suite sobre `e1009ff`:
**1734 pasadas, 0 fallidas, 7 omitidas, 7 excluidas, código 0** (`dist/proofs/ux/lote7/`). En `:8501`; chequeo en vivo ahí: 9
funcionan, `topology` sin evidencia, `datasources` sin configurar, ntfy y motor de IA sin configurar.
**Codex revisó `eedc3d8`, no `e1009ff`** (`dist/proofs/ux/lote6/revision/codex-informe.md`): **laboratorio con observaciones;
equipos reales no aprobada; ADR-107 y ADR-108 no se dan por cerrados.** Revisión estática. Sin corregir:

| # | Hallazgo (Codex) | Gravedad |
|---|---|---|
| A1 | Carga en «elegir después»: tras cerrar la revisión, el siguiente descubrimiento aplica las reglas de la carga **sin decisión ni autor** (el camino existía desde antes; era el #4 de `0cc2f42`) | Alta |
| A2 | Una política preasociada y no elegida puede activarse al asociar otra distinta desde la revisión (modo `named` acepta todas) | Alta |
| A3 | Reconfirmar un lote con trabajo activo registra a una persona y ejecuta con otra | Media |
| A4 | Reglas editadas en la ficha por B se atribuyen a A en el redescubrimiento | Media |
| A5 | Con varias asociaciones prevalece la más específica aunque no tenga autor; el evento omite intervalo e ids de ítems | Media |
| B1 | «Probar ahora» (operador) autentica contra Neo4j; si cambió la URI se envía el secreto anterior al destino nuevo | Alta |
| B2 | El GET muestra a un VIEWER resúmenes de comandos CLI y errores guardados | Media |
| B3 | La reutilización de 30 s no cubre peticiones simultáneas; sin plazo global | Media |
| B4 | `ai` ignora el motor configurado por entorno; `mibdb` puede pasar con solo la raíz (lo de `cli` y `alerting` se corrigió en `e1009ff`) | Media |
| B5 | La muestra SNMP se corta antes de buscar credenciales; un timeout v3 authPriv repite en authNoPriv | Baja |

Propiedad de cargas: Codex no halló rutas que miren solo una fila.

**Punto 4 (contraste con el código, sin cambios):** M12 renombra etiquetas y propiedades pero la estructura de consultas es
fija; M13 carga OSPF como JSON propio (128 routers, 256 KiB), sin conversor, MPLS sin pantalla; M14 Zabbix en JSON o API,
tope 500; M17 por `ZTNMS_LOOP_TRAP_PROFILES`, traps v2c; M18 sin modelo; M7b diferido por decisión; **walk Huawei:
`tools/collect_walk.sh` recoge 2 de las 7 tablas del perfil** y `test_real_walks.py` solo comprueba la identificación.

## RONDA — lotes sin dueño, alcance vacío, OID y prueba SAFE (`41e5f6f`, 2026-12-07, sin migración)

Decisión del usuario: **la propiedad es solo de la carga y su revisión**; nodos y políticas son compartidos entre operadores.
Commits `0336340` y `41e5f6f` (sobre `0336340` la suite falló 5 pruebas: `test_audit` sondeaba un nodo ajeno a su lote y dejaba
residuo que rompía las de Excel). Suite sobre `41e5f6f`: **1728 pasadas, 0 fallidas, 7 omitidas, 7 excluidas, código 0**. En
`:8501`. **Codex: laboratorio con observaciones; equipos reales no aprobada** (`dist/proofs/ux/lote5/revision/codex-informe.md`).
La prueba SAFE queda cerrada; 1, 2 y 3 en parte. Sin corregir:

| # | Hallazgo (Codex) | Gravedad | Requiere |
|---|---|---|---|
| 1 | Vista previa, confirmación y actualización de cargas autorizan por la primera fila, no por todas | Alta | Un lote con autores mezclados (no hay camino normal que lo cree) |
| 2 | Una asociación «lote» vacía ya guardada rompe la edición de su política (introducido en `0336340`) | Media | Dato previo anómalo |
| 3 | Un lote de solo espacios aún resuelve ventanas y asociaciones | Media | Dos datos anómalos a la vez |
| 4 | El worker ejecuta resultados OID pendientes anteriores al cambio sobre nodos ajenos | Alta | Pruebas encoladas antes de actualizar |
| 5 | Resultados y verificación OID muestran datos fuera del lote en pruebas antiguas | Media | Pruebas anteriores al cambio |

Conteo en dev y `:8501` (solo lectura, 2026-12-07): 0 asociaciones vacías, 0 lotes mezclados, 0 resultados OID pendientes y 0
fuera de su lote. No se revisó otra instalación.

## RONDA — propiedad de los lotes (`c5af199`, 2026-12-07, sin migración)

`modules/discovery/ownership.py` en las 13 rutas de revisión/OID y en el alcance «lote» de las políticas; prueba de consola SAFE sin
depender del orden. Suite **1727 pasadas, 0 fallidas, 7 omitidas, 7 excluidas, código 0** (`dist/proofs/ux/lote3/`). En `:8501`.
**Codex (funcional y seguridad): laboratorio con observaciones; equipos reales no aprobada**
(`dist/proofs/ux/lote3/revision/codex-informe.md`). La propiedad queda **cerrada solo en parte**. Revisión estática; sin corregir.

| # | Hallazgo (Codex) | Gravedad |
|---|---|---|
| 1 | Lote sin dueño (creador borrado o candidatos purgados): entra cualquier operador; `LIMIT 1` sin orden | Alta |
| 2 | Alcance `lote` vacío puede guardarse como asociación y alcanzar las ventanas de nodos sin lote | Alta |
| 3 | La prueba OID acepta nodos que no son del lote de la URL (lecturas SNMP y activación) | Alta |
| 4 | Por alcance `node`/`nodes`/sitio/rol/fabricante y por la ficha se actúa sobre nodos de un lote ajeno en revisión | Alta (decisión de diseño) |
| 5 | Otro operador puede editar o borrar una política asociada a un lote ajeno | Alta (decisión de diseño) |
| 6 | Importaciones heredadas Zabbix/PRTG: ver, recalcular y aplicar por id sin comprobar autor | Alta |
| 7 | Listados, fichas, eventos y reintentos por nodo muestran o encolan sobre lotes ajenos | Media (decisión de diseño) |
| 8 | La prueba SAFE puede aceptar una auditoría anterior del puerto 7002 (no exige `object_id` del nodo) | Media |

Pregunta abierta para el usuario: ¿la propiedad es solo de la **carga y su revisión** (inventario compartido entre operadores) o se
extiende a los nodos y políticas que salen de ella? De eso dependen 4, 5 y 7.

## RONDA — seguridad de `a514177` por Codex (2026-12-07)

Primera revisión con la regla de dos IA (ADR-106). Informe: `dist/proofs/ux/lote2/seguridad/codex-informe.md` (lanzada con
`scripts/revision_codex.sh`). **Laboratorio: con observaciones. Equipos reales: no aprobada.** Suite 1726/0 y dictamen funcional
de `a514177` sin cambios; las cinco limitaciones de importación siguen en `b4a37ae`. Sin corregir; esperan decisión.

| # | Hallazgo | Gravedad |
|---|---|---|
| 1 | Sin comprobación de propietario en `batch_routes.py` (`/review`, `/review/apply`, `/review/save-policy`, `/review/close`, `/review/retry`, `/oid/*`, `/gap`, `/found`, `/results`) ni en «Aplicar política» con alcance `lote`; `mark_named` lo agrava | Alta (reales) |
| 2 | Auditoría incompleta de quién autorizó aplicar la política (alta, `candidate.confirm`, alcance `nodes`, `batch.policy_saved`, redescubrimiento `named` sin autor) | Media |
| 3 | CSRF grande: análisis de 100 000 campos antes del permiso, sin tope de bytes; cuatro rutas con límite normal si el token va en cabecera | Media |
| 4 | Detalle de estado: consulta toda la serie antes de recortar la tabla a 200 | Media |

## RONDA — lote retomado y filas pendientes (`a514177`, 2026-12-06, sin migración)

`candidates.clear_review_choice` (al confirmar con «aplicar la política») y `mark_named` también sobre filas pendientes;
`bulk_confirm` cuenta `named`. Suite **1726 pasadas, 0 fallidas, 7 omitidas, 7 excluidas, código 0** (`dist/proofs/ux/lote2/`).
Desplegado en `:8501`. **Codex: laboratorio con observaciones, equipos reales no aprobada**
(`dist/proofs/ux/lote2/revision/codex-informe.md`); no halló activación sin decisión expresa. **Antigravity: sin revisar** (cuota).

| # | Hallazgo (Codex) | Gravedad |
|---|---|---|
| 1 | Carrera: el worker lee filas sin bloquear; `mark_named` durante la creación puede dejar el lote mezclado manual/named | Media |
| 2 | `bulk_preview.html:65` no muestra «Aplicar la política» si las filas solo traen `named` | Media |
| 3 | `monpolicies.py` (alcance `lote`) guarda la asociación sin `mark_named` | Media |
| 4 | Reconfirmar un lote activo conserva el `discover` original; «Solo crear» + «Aplicar la política» termina sin descubrir (`import_jobs.py`) | Media |
| 5 | Las filas pendientes conservan `review` tras cerrar la revisión y nacen retenidas | Media |

La prueba nueva no recorre el POST, un trabajo activo ni el cierre.

**Decisión del usuario (2026-12-07):** las cinco se documentan como **límite del piloto**, sin corregir; la forma segura de operar
está en `docs/ROADMAP.md`, «Límites del piloto aceptados».

## RONDA — regresión del lote (`fdd7323`, 2026-12-06, sin migración)

`_after_create` (`core/candidates.py`): `manual` gana sobre política o reglas preseleccionadas. Prueba nueva con cuatro casos.
Suite completa **1725 pasadas, 0 fallidas, 7 omitidas, 7 excluidas, código 0** (`dist/proofs/ux/lote/`). Desplegado en `:8501`.
**Codex: laboratorio con observaciones, equipos reales no aprobada** (`dist/proofs/ux/lote/revision/codex-informe.md`).
**Antigravity: sin informe** (`RESOURCE_EXHAUSTED`, cuota individual agotada, reinicio en ~144 h): revisión de seguridad
**pendiente**; repetirla sobre el mismo commit cuando haya cuota o decidir otro revisor.

| # | Hallazgo (Codex) | Gravedad |
|---|---|---|
| 1 | Retomar un lote marcado «revisar» y confirmar con «aplicar la política»: las filas pendientes conservan `manual`/`review` y no siguen la política. Arreglo: al elegir `policy`, limpiar esas marcas en las filas pendientes | Media |
| 2 | `mark_named` no alcanza filas pendientes; con el parche quedan `manual` y el lote queda mezclado | Media |
| 3 | El cierre de revisión cuenta como «siguen las políticas» a nodos que están en `manual`; los lotes de `4e2599d` conservan `named` | Baja |

## RONDA — bloqueantes de política y catálogos grandes (2026-12-06, `4e2599d`, sin migración)

Sobre `bf37126`. Suite completa **1724 pasadas, 0 fallidas, 7 omitidas, 7 excluidas, código 0** (`dist/proofs/ux/blockers/`).
Desplegado en `:8501` (datos conservados; al recrear contenedores se reconectó la red `zt-lab-sim`). Informes en
`dist/proofs/ux/blockers/revision/`. **Codex: no aprobada. Antigravity: laboratorio con observaciones, equipos reales no
aprobada.** Sin corregir; esperan decisión.

| # | Hallazgo | Quién |
|---|---|---|
| H-01 | **Regresión mía.** `_after_create` (`core/candidates.py`) deja `named` aunque el operador eligió revisar: tras cerrar la revisión se aplica la política del lote. Arreglo propuesto: `manual` gana | Cx, Ag |
| 2 | El modo elegido aplica todas las asociaciones de nodo y lote, más reglas de categoría y OID del lote | Cx |
| 3 | Las ventanas de recolección de sitio, rol o fabricante siguen rigiendo si la política elegida no define la suya (`monpolicy.py`, `poller/runner.py`) | Cx |
| 4 | `mark_named` no alcanza filas del lote aún no creadas | Cx |
| 5 | Historial BGP: corte entre dos cambios pintado como continuo; punto usado también en tramos cortos | Cx |
| 6 | Encabezado BGP: «error de lectura» junto a la hora de la última lectura válida | Cx |
| 7 | CSRF grande: parseo de 100 000 campos antes del permiso y sin tope de cuerpo (un `VIEWER` puede forzarlo) | Ag |
| 8 | Cuatro rutas (`save_catalog`, tres de OID del lote) con límite normal si el token va en cabecera; `IN` con >32 767 ids no comprobado | Ag |
| 9 | SVG del historial y lista de vecinos BGP sin cota; solo `bgp.peer_state` | Ag |
| 10 | Importación: política borrada entre vista previa y confirmación aborta el bloque | Ag |

Corregidos de la ronda anterior (según ambos): #1 (campos) y #6 (`action=policy` sin política); parciales: #2 y #8. Siguen
abiertos a propósito: #3, #4, #5, #7, #9, #10, #11 y #12 de `0cc2f42`. Demostración en `:8501`: formulario de 2209 campos → 200;
token falso → 403.

## RONDA — vecino BGP presentable (2026-12-06, `bf37126`, sin migración)

Sobre `0cc2f42`. Capturas en `dist/proofs/ux/web/shots/` (`presentacion-*`, escritorio y móvil, sin desborde horizontal). Datos
sintéticos: `BGP-REVISION` (`.18`, del usuario, sin tocar), `BGP-DEMO` con **dos cambios de estado inyectados en SQL** (idle de
14:18 a 14:58 UTC) para mostrar el historial, y `BGP-PUNTO` (`.119`) creado por la web para el caso de una sola lectura.
Al recrear los contenedores en `:8501` se perdió su conexión a la red del laboratorio; se reconectó a mano
(`docker network connect zt-lab-sim`) y hubo unos minutos sin muestras.
Pruebas: 862 relacionadas y 5 nuevas (`tests/integration/test_peer_detail.py`); suite completa y revisiones **pendientes**.

## RONDA — flujo principal: el operador elige qué monitorear (2026-12-05, `0cc2f42`, sin migración)

Cambios `d1ef006`, `6cbcf2c`, `0cc2f42` sobre `01f0f64`. Suite en base limpia sobre `0cc2f42`: **1714 pasadas, 0 fallidas,
7 omitidas**. Sin candidata nueva, tag, push, `:8480` ni equipos reales. rc.2 sin cambios (su entorno `:8498` se volvió a
encender tras un reinicio de la VM).

**Caso `.18` de la rc.2 (sin tocarlo):** alta 05:45:51 UTC; primera incorporación activó los 2 ítems BGP a las 05:45:53
(modo automático de fábrica, `origin=auto`, sin autor); el redescubrimiento de las 05:47 sobrescribió el detalle de la etapa y
cuenta solo ítems nuevos («0 activados»). Ambos tienen muestras (`established`).

**Demostrado en laboratorio** (entorno aislado `:8501`, `zt-test-ux-*`, instalación rc.2 con la imagen del commit; capturas en
`dist/proofs/ux/web/shots/`): alta con nombre y sin política (2 vecinos, 0 seleccionados); elegir uno y primera muestra; el
otro sin seleccionar; redescubrimiento conserva nombre y selección; política elegida; lote mixto con excepción; sysName
distinto del nombre.

**Dictámenes sobre `0cc2f42`** (`dist/proofs/ux/0cc2f42/revision/`): **Codex: no aprobada** (laboratorio ni equipos reales).
**Antigravity: laboratorio con observaciones; equipos reales no aprobada.** Hallazgos **sin corregir**, esperan decisión:

| # | Hallazgo | Quién |
|---|---|---|
| 1 | Revisar/confirmar falla con más de 1000 campos (≈333–500 ítems): el control CSRF lee el formulario sin el límite ampliado. **Reproducido** (600 ítems → HTTP 400) | Antigravity |
| 2 | Elegir una política en el alta también aplica las heredadas de sitio/rol/fabricante; con «lo heredado» o política, además | Codex, Antigravity |
| 3 | La ficha conserva activaciones de un paso («Guardar y activar», casillas al instante, ítems OID/CLI) | Codex |
| 4 | Cerrar la revisión deja correr reglas de categoría y OID del lote en redescubrimientos; lotes previos recuperan caminos automáticos | Codex, Antigravity |
| 5 | La confirmación del lote compara solo cantidades, no qué ítems | Codex |
| 6 | `action=policy` sin política deja los nodos en automático | Antigravity |
| 7 | Token CSRF en la URL de «Ver qué se activaría» (formulario GET); excepciones cortadas en 500 nodos sin aviso | Antigravity |
| 8 | Política guardada desde el lote «para redescubrimientos» no se aplica a nodos manuales | Codex |
| 9 | Estado «error»/«midiendo» incoherente en resultados del lote y reactivaciones (incl. importación heredada) | Codex, Antigravity |
| 10 | Renombrar cambia la identidad esperada de la consola SAFE (regla previa, ahora el nombre está a la vista); credencial enviada antes de verificar | Codex, Antigravity |
| 11 | Auditoría: lote auditado al final, el alta no registra la opción de monitoreo; rutas de lote sin control de propietario | Antigravity |
| 12 | Catálogo sin paginación y sondeo cada 2–5 s | Antigravity |

Cierre de estado (2026-12-05): suite y dictámenes recuperados (código 0); roadmap único en [ROADMAP](ROADMAP.md), «Estado
vigente». El límite de campos se volvió a comprobar con un caso mínimo (1001 campos → 400).

Observación propia: en móvil, la ficha de un nodo con muchas interfaces se desborda (tabla de interfaces).

## ENTREGA — candidata de PoC 0.19.0-rc.2 (2026-12-04)

Autorizada por el usuario desde `3c7e426`, aceptando las limitaciones de las consultas históricas. Paquete
`dist/zt-nms-0.19.0-rc.2-offline.tar.gz`, SHA-256 `e7b97ef7f32d0d30fc3869f806cfc281da9d2db72ee590a373038d9093c96161`.
Instalación limpia y actualización desde 0.18.0: PASS. Entorno de revisión en `192.168.0.222:8498` (`zt-test-poc2-*`,
sintético). Guía, dictámenes, enlaces, muestra y limitaciones: [POC-0.19.0-rc.2.md](POC-0.19.0-rc.2.md). rc.1 (`:8499`)
conservada. Sin tag, push, `:8480` ni equipos reales. **Espera la revisión web del usuario.**

## RONDA — alcance de las preguntas históricas (`56cd0cd` → `3c7e426`, 2026-12-04): sin rc.2

| Commit | Suite en base limpia | Codex | Antigravity |
|---|---|---|---|
| `56cd0cd` | 1699 pasadas, 0 fallidas | No cerrado (dos casos de historia) | Cerrado |
| `3c7e426` | 1710 pasadas, 0 fallidas, 7 omitidas | **No cerrado** | Cerrado, con observaciones |

**Ningún revisor encontró una sesión abierta sin confirmación.** Demostración en `dist/proofs/poc-rc2/demo-fin/`: escribir, 0
conexiones; doble clic en B, 1 sesión (puerto 7002). Los casos de `56cd0cd` (reproducidos en `casos56/`, 0 conexiones)
quedan cubiertos.

**Abiertos, sin corregir (todos de solo lectura):**

1. «¿Se intentó por consola en el SW antes?» (artículo + nombre de 1–2 letras) responde por el equipo seleccionado
   (Antigravity; **reproducido** en el intérprete).
2. «…en C2-07-YYY ni SW antes» pide precisión de más (**reproducido**). Igual «en este caso» (**reproducido**).
3. Con un equipo y sin alarma seleccionada, «ese episodio» usa su último episodio (Codex).
4. «alarma #antigua o en A» (A es su dueño) responde solo la alarma antigua (Codex).
5. Si una parte se contradice, no se responden las otras válidas (Codex).
6. Antigravity: motivo del conflicto sin tope ni redacción en la auditoría; observaciones bajas previas.

## RONDA — confirmación explícita desde el chat (ADR-105, `2b995ec`, 2026-12-04): sin rc.2

El chat ya no conecta por texto. Suite en base limpia **1695 pasadas, 0 fallidas, 7 omitidas**. **Antigravity: defecto
CERRADO** (laboratorio; candidata con observaciones; equipos reales no aprobada). **Codex: NO CERRADO** (candidata no
aprobada). Por la condición del usuario **no se generó 0.19.0-rc.2**; rc.1 intacta. Sin tag, push, `:8480` ni equipos reales.

**Demostración** (`dist/proofs/poc-rc2/demo105/`, sobre `2b995ec`, simulador): 16 consultas y órdenes escritas, 0 peticiones
de ejecución y registro de la consola idéntico; A seleccionado, se escribe B, cambio y doble clic: 1 petición, 1
diagnóstico, 7 líneas todas del puerto 7002 y auditoría `ai.diagnose_confirmed` + `console.read` en B. Los cinco hallazgos
de `f9cc346` quedan cerrados según Codex.

**Abiertos, sin corregir** (informes en `dist/proofs/poc-rc2/2b995ec/revision/`; el primer intento de Antigravity no produjo
informe porque quiso ejecutar un comando):

1. Alta (Codex, lectura de código): entre la comprobación de la IP en `home.py:213` y la relectura del nodo en
   `cli/diagnosis.py:571`, una edición de inventario puede cambiar la IP que se sondea.
2. Media (Codex, **reproducido**): «¿…en la alarma #N de B o en A?» responde solo por la alarma de B y no menciona A
   (`chat.py:148`).
3. Baja (Codex y antes Antigravity, **reproducido**): «¿Se intentó por consola por A antes?» no reconoce el nodo «A» y
   responde por el seleccionado (`destination.py:163`).
4. Bajas (Antigravity): nombre de equipo sin `safety.clean` en botones y alcance; el historial no pasa por `verify()`; si se
   cancela la primera petición HTTP se cancela el diagnóstico compartido; identificador de botón reutilizable por otro
   usuario autorizado y sin índice; topes de 5000 nodos y 8 candidatos. Siguen las observaciones previas ajenas.

## RONDA — selección del destino del diagnóstico (ADR-104, `f9cc346`, 2026-12-04): sin rc.2

**Resultado:** el recorrido pedido funciona (A seleccionado, «Diagnostica B ahora», cambio, confirmación, solo la línea de B),
pero **Codex no da el defecto por cerrado** y Antigravity sí. Como la condición era que ambos lo cerraran, **no se generó
0.19.0-rc.2**. La rc.1 y su evidencia se conservan. Sin tag, push, `:8480` ni equipos reales.

| Commit | Suite en base limpia | Codex | Antigravity |
|---|---|---|---|
| `b801c53` | 1641 pasadas, **2 fallidas** (`ntfy`: alarmas que dejaba la prueba nueva) | No aprobada | Con observaciones / equipos reales no |
| `f287ba7` | 1676 pasadas, 0 fallidas | **No cerrado** | Cerrado |
| `f9cc346` | 1683 pasadas, 0 fallidas | **No cerrado** | Cerrado |

**Hallazgos de Codex sobre `f9cc346`, sin corregir** (informe en `dist/proofs/poc-rc2/f9cc346/revision/`):

1. Alta — `destination.py:104`: si un alias del equipo seleccionado contiene la orden entera («Diagnostica Ahora») y otro se
   llama «AHORA», se ejecuta en el seleccionado.
2. Alta — `destination.py:29`: «¿Diagnosticar este equipo?» se toma como orden (**comprobado**; también «¿Diagnostica este
   equipo?»).
3. Alta — `destination.py:144`: «¿Se intentó por consola en B o A…?» responde solo por B (solo lectura).
4. Media — «¿Qué resultados tiene el diagnóstico de B?» no se reconoce como histórica: pide precisión, no ejecuta.
5. Media — un equipo llamado literalmente «este equipo» impide confirmar en otro (no ejecuta).

Antigravity (bajas): nombre de equipo sin `safety.quoted` en una nota; equipos llamados «A», «O», «Y» en preguntas
históricas; tope de 5000 en la unicidad. Siguen abiertas sus observaciones previas ajenas: `engine.ask` y
`topology_neighbors` sin `core.inventory.view`, `mib_lookup` sin `mibdb.view`, auditoría de `ai.mcp`, texto externo en
`source`, credencial SAFE antes de verificar el equipo.

**Demostración** (simulador, `dist/proofs/poc-rc2/demo104c/`, grabada antes del último ajuste de `confirmed`): 15 consultas y
casos ambiguos con el registro de la consola sin líneas nuevas, un solo diagnóstico guardado y 9 `ai.target_conflict`; al
confirmar B, 7 líneas, todas del puerto 7002, y `console.read` del nodo B.

**Decisión pendiente del usuario.** Cada ronda abre variantes nuevas de interpretar texto libre. Recomendación: que el chat
**nunca abra una sesión solo por el texto**: toda orden muestra «Confirmar diagnóstico de NOMBRE (IP)» y se conecta
únicamente con ese clic (id del nodo, sin interpretar la frase). Cuesta un clic en el caso correcto y deja los hallazgos 1, 2
y 5 sin efecto; 3 y 4 son de solo lectura.

## ENTREGA — candidata de PoC 0.19.0-rc.1 (2026-12-03)

Paquete construido desde `4d48c64`, instalación limpia y actualización desde 0.18.0 PASS, ensayo web en un servidor aislado.
**Codex: con observaciones para piloto sin equipos; no aprobada para equipos reales. Antigravity: aprobada con observaciones;
no aprobada para equipos reales.** Sin correcciones aplicadas, sin tag, sin push, sin `:8480`. Guía, enlaces, dictámenes y
pendientes: [POC-0.19.0-rc.1.md](POC-0.19.0-rc.1.md).

Dónde mirar, por orden: [ESTADO-HITOS.md](ESTADO-HITOS.md) (estado por hito) · [BLOQUEOS.md](BLOQUEOS.md) (lo que espera datos del
usuario) · [DECISIONS.md](DECISIONS.md) (ADR) · [ROADMAP.md](ROADMAP.md) · [REVISION-v0.15.0.md](REVISION-v0.15.0.md) (puertas de
revisión pendientes para Antigravity).

## Política permanente de colaboración (vigente desde 2026-11-26)

**Desde 2026-12-07 manda la regla de dos IA (`AGENTS.md`, `CLAUDE.md`)**: Claude Code implementa y prueba; Codex revisa funcionalidad y seguridad. Antigravity queda retirado (sus informes son historial). Reemplaza la regla de las tres IA del 2026-12-02; donde lo de abajo diga otra cosa, está reemplazado.

- **Claude (Claude Code) es el desarrollador principal:** coordina, implementa, integra, prueba, verifica en Chromium,
  despliega y documenta. Antes lo hacía Codex; el repo no distingue autores en git (todos los commits salen como `macjara`),
  solo los trailers `Co-Authored-By`.
- **Codex revisa en lectura** (antes Antigravity) los cambios de seguridad, credenciales, secretos, migraciones, persistencia, concurrencia,
  poller, empaquetado, actualización, arquitectura y diffs transversales de alto riesgo. Para CSS, textos y disposición basta
  la aceptación en Chromium con capturas reales.
- **Rastro para el revisor:** al cerrar cada bloque relevante, un commit descriptivo (qué, por qué, qué se probó) y, si cambia
  el estado de un hito, una nota en `ESTADO-HITOS.md`. Lo que requiera revisión se añade a `REVISION-*.md` con archivos,
  invariantes y evidencia mínima, para que el revisor no necesite contexto de la conversación.
- **Decisiones ya tomadas (ADR) no se reinterpretan** por cambiar quién las ejecuta. Lo que quedó ambiguo o a medias se
  escribe como tal (aquí o en `BLOQUEOS.md`), no se resuelve en silencio.
- **Un hito a la vez, con plan y aprobación** (CLAUDE.md). Una ronda amplia y autónoma solo existe si el usuario la
  autoriza explícitamente para esa sesión (así fue la «ronda de cierre» del 2026-11-25/26).
- Si la revisión de Codex expira o no responde, se registra y la puerta de seguridad queda **pendiente**; no se reintenta
  automáticamente. Sin push no hay revisión externa: ver «Repositorio» abajo.

## CIERRE — cuatro pendientes de `a08c0ab` (`d1f97d7`, 2026-12-03)

**Estado: cerrado y detenido en `:8497` para la revisión visual. Suite en verde; Codex y Antigravity aprueban con
observaciones el mismo commit.** Sin migración ni módulo nuevo. Sin `:8480`, equipos reales, empaquetado ni push.

| Punto | Resultado | Comprobación | Codex | Antigravity |
|---|---|---|---|---|
| 1. Cita por puerto paralelo | Resuelto | unitaria con dos puertos: dos citas de interfaces distintas y «tramo probable» | resuelto | resuelto |
| 2. `missing` de MCP | Resuelto | integración con el agente y modelo simulado: la instrucción no entra; los avisos legítimos, los id y «Use el id.» se conservan | resuelto | resuelto (salvedad: patrones) |
| 3. Método MCP desconocido | Resuelto | integración por HTTP y llamada real en `:8497`: `-32601` «método no soportado» | resuelto | resuelto |
| 4. Prueba MIB | Resuelto en la preparación de la prueba (la aplicación ya carga las MIB al migrar) | sola sobre base recién creada: 1 pasada (`mib-base-nueva-d1f97d7.log`) | resuelto | resuelto por lectura |

**Suite completa de `d1f97d7`, base de pruebas creada por la propia corrida:** 1627 pasadas, **0 fallidas**, 7 omitidas, 7
excluidas, 31:51, código 0 (`dist/proofs/ronda-104/suite-d1f97d7/`).

**Versiones intermedias** (informes en `dist/proofs/ronda-104/`):
- `45817ce`: suite 1624 pasadas, 0 fallidas. Codex **no aprobada** (un nombre como `reload` borraba el aviso con los id);
  Antigravity con observaciones.
- `25abe63`: Codex **no aprobada** (nombres `run` y `command`, inocuos por separado, juntos borraban el aviso); Antigravity con
  observaciones. Su suite se detuvo al cambiar el código (registro parcial conservado).
- `d1f97d7`: corrige ambos; los dos aprueban con observaciones.

**`:8497`** sirve `d1f97d7` (comparado archivo por archivo), `/health/ready` correcto, base 0043 con los mismos datos
(44 nodos, 33 alarmas, 19 servidores de consola). Imagen anterior: `zt-nms:corr-a08c0ab`.

**Observaciones pendientes (fuera de los cuatro puntos, sin corregir):**
- El título de un documento llega al modelo como fuente de la evidencia aunque su texto se omita (ambos).
- El chat antepone a la pregunta el título de una alarma o nombres de nodo, sitio o interfaz sin filtrarlos (ambos;
  Antigravity: media).
- La detección es por patrones: no reconoce toda instrucción y tiene falsos positivos (`reload`, que ya no borra la guía).
- Bajas (Antigravity): seguimiento del chat y `topology_neighbors` sin comprobar `core.inventory.view`; `mib_lookup` no exige
  `mibdb.view`; un cliente MCP distinto del propio no se revalida entero; `missing` del modelo y la métrica de anomalías sin
  limpiar.
- Si las citas juntas activan el filtro, el aviso muestra solo los id (decisión de presentación).
- Bases de pruebas conservadas, sin borrar: `ztnms_test_interrumpida` y las `ztnms_test_*` de esta ronda.

## CIERRE DE RONDA — verificación de `a08c0ab` (2026-12-03)

**Estado: detenido en `:8497` para decisión del usuario. Codex NO aprueba; Antigravity aprueba con observaciones; la suite
tiene 1 fallo. No se corrigió nada.** Sin `:8480`, equipos reales, empaquetado ni push. Sin migración ni módulo nuevo.

### Qué se probó en cada commit

| Prueba | `b88920d` | `a08c0ab` |
|---|---|---|
| Suite completa | 1617 pasadas, 0 fallidas, 7 omitidas, 7 excluidas (`dist/proofs/ronda-103/suite-final/`) | **1619 pasadas, 1 fallida**, 7 omitidas, 7 excluidas, 32:21, código 2 (`.../suite-cierre/`) |
| Corrida interrumpida | — | Primera, cortada al 9 % (Error 143), conservada en `.../suite-cierre-interrumpida/` |
| Pruebas relacionadas | — | 1031 pasadas, 5 omitidas, antes del commit; sin registro guardado |
| Demostración sintética | PASS | PASS (`.../demo-salida.txt`) y episodios (`.../episodios/`) |
| Revisión externa | Codex no / Antigravity no | Codex no / Antigravity con observaciones (`.../revision-cierre/`) |

**El fallo:** `test_ai_mcp.py::test_mib_lookup_resolves_names_and_oids_and_needs_its_module` (`assert []`). Para repetir la
suite se renombró la base `ztnms_test` (quedó como `ztnms_test_interrumpida`, sin borrar), así que partió sin MIB; la prueba
usa MIB que cargan pruebas posteriores. Sobre el mismo commit, con la base ya poblada, el archivo pasa 14/14
(`prueba-aislada-mib.log`). Es una dependencia de orden en la prueba; la suite completa no se repitió de nuevo.

### Cambios `b88920d` → `a08c0ab` y cierre

| Hallazgo | Cambio | Evidencia propia | Codex | Antigravity |
|---|---|---|---|---|
| A106-01 / AG106-01 | `correlation.py`: se conserva la última lectura | `test_a106_01_*` | resuelto | resuelto |
| A106-02 | `correlation.py`: la duda antigua pasa a nota | `test_a106_02_*` | resuelto | resuelto |
| A105-03 | `inventory.py`: registro sin método no es actual | sin prueba propia | resuelto | resuelto |
| AG104-03 | `import_jobs.py`: sin autor no se aplica | sin prueba propia del rechazo | resuelto | **en parte** |
| AG106-02 | `mcp.py`: limpieza y marca en la salida común | `test_ag106_02_*` | **en parte** | resuelto |

### Bloqueantes que persisten (para decidir)

| Caso | Impacto | Qué falta para cerrar | Quién |
|---|---|---|---|
| Dos puertos paralelos, ambos con caída vigente de inicio desconocido (`correlation.py:536-550`) | El dictamen es correcto, pero la justificación promete la lectura de cada puerto y cita solo una | Una lectura por puerto aunque no haya episodio, con prueba de dos puertos | Codex (bloqueante); Antigravity (menor) |
| Texto con forma de instrucción dentro de `missing` (p. ej. nombres de nodos ambiguos) (`mcp.py:159-171`) | Sale sin aviso y llega íntegro al modelo como `FALTA` | Detectarlo también en `missing` y omitirlo del contexto del modelo | Codex; Antigravity lo da por resuelto |
| Método MCP desconocido con caracteres de dirección (`mcp.py:125-132`) | `error.message` refleja el texto del llamador sin limpiar (no es dato de equipo) | Mensaje fijo o limpiado | Codex; Antigravity lo considera inocuo |

**Observaciones de Antigravity:** pruebas faltantes de A105-03 y AG104-03; `candidates._confirm_import` aún admite
`user_id=None` si se llama directo. Ambos revisaron la misma copia, en solo lectura; ninguno ejecutó la suite ni vio
`:8497`. Lo de hardware real (consolas, señales de cierre, traps, grafo) no se puede comprobar. Pendientes anteriores:
sección siguiente y «Estado vigente» del [ROADMAP](ROADMAP.md).

## INFORME — cierre de pendientes SAFE, importación, MCP y correlación (ADR-103, `a08c0ab`, 2026-12-02)

Sin migración ni módulo nuevo. Solo entorno aislado `:8497`, datos sintéticos. Sin `:8480`, equipos reales, empaquetado ni push.

**Versiones:** `91b1bbd` → `a418b59` → `b88920d` (última revisada) → `a08c0ab` (**final**; verificada después, ver «Cierre de ronda»: el usuario pidió
cerrar tras la revisión de `b88920d` y corregir solo lo grave).

**Suite completa:** `91b1bbd` 1604 pasadas, 3 fallidas (corregidas) · `a418b59` 1613, 0 · `b88920d` 1617, 0 ·
`a08c0ab` 1619 pasadas, 1 fallida (ver «Cierre de ronda» arriba) (`dist/proofs/ronda-103/suite-cierre/`).

**Dictámenes sobre `b88920d`:** Codex **no aprobada**; Antigravity **no aprobada**. Anteriores: `91b1bbd` Codex no / Antigravity
con observaciones; `a418b59` igual. Informes en `dist/proofs/ronda-103/revision{,-2,-final}/`.

### Resultado por hallazgo

«Rev.» = estado que dio el revisor sobre la última versión que vio. Las filas marcadas *sin revisión* se corrigieron en `a08c0ab`.

| Hallazgo | Resultado | Prueba / evidencia | Codex | Antigravity |
|---|---|---|---|---|
| A102-02 (nombre cortado) | corregido | demo, 254 caracteres; `test_review_round_103` | corregido | corregido |
| A103-01 (dirección cambiada) | corregido, también el protocolo | integración: dirección y protocolo → histórica | corregido | corregido |
| A103-02 (vistas previas antiguas) | corregido | integración: continúa o «Regenerar» | corregido | corregido |
| A103-03 (sesión identificada) | corregido | `sesiones.txt` de la demo | corregido | corregido |
| AG102-02 (aviso al renombrar) | en parte: avisa; renombrar sigue cambiando la identidad (ADR-102) | integración | en parte | en parte |
| AG102-03 (revisar líneas) | en parte: constancia informativa, no bloquea | integración, captura `4-consolas-safe` | en parte | en parte |
| AG103-01 (MCP) | corregido; limpieza en la salida común de todas las herramientas *sin revisión* | unitaria | corregido (diagnóstico) | en parte antes de `a08c0ab` |
| AG103-02 (invisibles) | en parte: explica la diferencia; un escape partido entre bloques puede dejar restos | unitaria | en parte | corregido en lo principal |
| AG103-03 / AG104-03 (permisos en segundo plano) | corregido: sin autor no se aplica nada *sin revisión* | `test_import_jobs`, integración | en parte antes | presente antes |
| A104-01…05, AG104-01, 02, 04 | corregidos | unitarias, integración, demo | corregidos | corregidos |
| A105-01, 02, 04; AG105-01…03 | corregidos | unitarias | corregidos (con la regresión de abajo) | corregidos |
| A105-03 / AG106-05 (registro sin protocolo) | corregido: no se presenta como actual *sin revisión* | — | en parte antes | menor |
| A106-01 / AG106-01 (**regresión**: se perdía la caída vigente) | corregido *sin revisión* | unitaria | grave | grave |
| A106-02 (duda antigua bloqueaba el dictamen) | corregido *sin revisión* | unitaria | grave | — |
| AG106-02 (texto externo en MCP) | corregido *sin revisión* | unitaria | — | grave |
| C2-01, C2-02/F-04, C2-03, F-01, F-02, F-06, F-07 | corregidos | `test_correlation*` | corregidos | corregidos |
| F-08 | en parte hasta `b88920d`; sus dos causas corregidas *sin revisión* | unitarias | en parte | en parte |
| A2-01 | en parte: la reserva se renueva (>600 s probado); tiempos CLI sin tope | integración | menor | en parte |
| A2-02 | en parte: fin de conexión sin `quit` enviado no confirma; EOF y «is now available» dependen del servidor | unitaria | en parte | límite de hardware |
| A2-03 | sigue: `run_keys` hace `commit` de la sesión del llamador (contrato documentado); fallo parcial queda «fallido» con auditoría | integración | presente | — |
| A2-04, A2-05, NEW-05, NEW-06, NEW-07, SEC-01, SEC-06 | corregidos | unitarias, integración | corregidos | corregidos |

### Pendientes menores y de decisión (no corregidos)

- A106-03 (baja, Codex): el editor de nombre puede mostrar un `given_name` heredado que el modelo descarta (`unknown`, `<private>`).
- AG106-03 (baja): la tarea que renueva la reserva se cancela sin esperarla; una cancelación antes de conectar audita «cancelled».
- AG106-04 (baja): sin tramo con caída, el informe no anota recuperación o duda en alarmas de ese puerto (no las asocia).
- AG106-06 (baja): «Marcar revisada» no revalida el sysName.
- Observaciones menores: enteros fuera de rango en algunos formularios CLI; tiempos CLI sin cota (A2-01).
- Decisión de producto, que los revisores marcan como **riesgo grave**: renombrar cambia la identidad que autoriza (SEC-04); la
  revisión de líneas no bloquea el primer diagnóstico (AG102-03); la credencial SAFE viaja antes de ver el prompt y Telnet va en
  claro (SEC-02); Enter inicial y paginación preceden a la verificación (SEC-05); alias DNS e IP no son la misma línea (NEW-04);
  sin liberación manual de la reserva (SEC-03); sin unicidad estricta de líneas (SEC-07).
- Cambio de comportamiento: verificaciones guardadas sin dirección o protocolo pasan a históricas.
- `tests/browser/{assistant,operator}_flow.py` se actualizaron al quitar «Preguntas listas» y **no se han ejecutado**.

### Demostración (`scripts/test_round_demo.sh`, repetible; datos propios por ejecución)

Alta manual Telnet con servidor nuevo, importación con servidor nuevo (con y sin consola), actualización repetida «Sin cambios»,
cero sesiones al guardar, línea correcta, otro equipo (0 comandos, cerrada), recuperación **por reasignación a otra línea** (no
por recablear la misma), nombres de 254 caracteres, asistente con preguntas libres y citas. Evidencia: `dist/proofs/ronda-103/demo/`.

### Solo se puede validar en terreno

Prompts y escapes reales por familia; señales de cierre de los servidores de consola y sesiones serie ajenas; recuperación en la
misma línea tras recablear; `ifIndex`, `ifAdminStatus` y traps reales; grafo Neo4j real; algoritmos SSH y latencias reales.

## INFORME — correcciones de ADR-101 y ADR-102 (`1979ab4`, 2026-12-02)

Suite sobre `1979ab4`: 1590 passed, 7 skipped, 7 deselected, 1 warning in 1994.95s (0:33:14). **Codex no aprobada** (A102-02 en parte; nuevos A103-01 a A103-03:
`dist/proofs/revision-correcciones/codex-informe.md`). **Antigravity aprobada con observaciones** (AG102-02 y AG102-03
en parte; nuevos AG103-01 a AG103-03: `.../agy-informe.md`). El usuario autorizó cerrar todo en una ronda (sección
siguiente).

## INFORME — identidad de la línea SAFE (ADR-102, `5000bb0`, 2026-12-02)

Suite: 1585 pasadas, 0 fallidas, 7 omitidas (`dist/proofs/consola-identidad-suite/`). Demostración en `:8497`:
`dist/proofs/consola-identidad/`. **Codex no aprobada** (`dist/proofs/revision-identidad/codex-informe.md`):
A102-01 evidencia del cierre, A102-02 nombre observado cortado, A102-03 aviso que no se limpia. **Antigravity aprobada con
observaciones, solo laboratorio** (`.../agy-informe.md`; aquí AG102-): 01 auditoría y permiso de renombrados masivos,
02 un operador cambia la identidad al renombrar, 03 inventario existente, 04 texto remoto hacia IA/MCP, 05 verificación
obsoleta en la ficha. El usuario pidió corregirlos junto con los de ADR-101: ver la sección siguiente cuando exista.

## INFORME — consola SAFE en los tres flujos (ADR-101, `87d629c`, migración 0043, 2026-12-02)

**Estado: detenido en `:8497` para la revisión visual del usuario. Codex NO aprueba; Antigravity aprueba con
observaciones. Hallazgos nuevos sin corregir.** Sin `:8480`, equipos reales, empaquetado ni push. Dev sin actualizar.

- **Suite** (`make test` sobre `87d629c`): 1584 pasadas, 0 fallidas, 7 omitidas, 32:54 (`dist/proofs/consola-flujos-suite/`).
- **Demostración** (`scripts/test_console_flows_demo.sh`, Chromium, sintético, `dist/proofs/consola-tres-flujos/`):
  conflicto anterior identificado y resuelto quitando la línea a `C1-24-XXX-ALTA` (nodo 11); alta manual con servidor nuevo
  (segunda dirección del mismo simulador), Telnet 2001, credencial pendiente; importación con un nodo con consola y otro
  sin; actualización por planilla y repetición «Sin cambios»; registro del simulador 74 → 74 y auditorías `console.*`
  71 → 71 (cero sesiones). La importación de la demo reutiliza el servidor; crearlo desde la importación solo está en
  pruebas automáticas.
- Enlaces (`http://192.168.0.222:8497`): `/m/discovery/nodes/new` · `/m/discovery/bulk` ·
  `/m/discovery/bulk/template.csv` · `/m/discovery/bulk?mode=update` · fichas `/inventory/nodes/12` (alta), `/13`
  (importado con), `/14` (importado sin), `/8` (actualizado).

### Hallazgos de ADR-100 (`6b562cc`)
Codex: A100-01 a A100-05 **corregidos** (02 y 05 por lectura). Antigravity: AG-01, AG-02, AG-04 **corregidos**; AG-03
**en parte**.

### Codex (funcional): no aprobada — `dist/proofs/revision-flujos/codex-informe.md`
| Id | Sev. | Dónde | Hallazgo |
|---|---|---|---|
| A101-01 | Alta | `core/node_update.py:417,1195,1210`; `core/console.py:315` | Si cambia la dirección del servidor entre vista previa y confirmación, se guarda la línea en un destino no aprobado (ejecutado con doble). |
| A101-02 | Alta | `core/candidates.py:904-962` | Una fila rechazada por consola deja en memoria el sitio nuevo revertido y arrastra a otra válida (lectura). |
| A101-03 | Media | `core/node_update.py:393,1024,1033` | Una fila ambigua bloquea otra válida del mismo nodo y oculta el motivo (ejecutado). |

### Antigravity (permisos, credenciales, auditoría): aprobada con observaciones — `.../agy-informe.md`
Sus identificadores repiten los de Codex; aquí van como AG101-.
| Id | Sev. | Hallazgo |
|---|---|---|
| AG101-01 | Media | Igual que A101-02: el `IntegrityError` hace fallar el trabajo de importación y revierte el bloque. |
| AG101-02 | Baja | Cancelar, probar muestra, ítems del lote y progreso no comprueban propiedad (resto de AG-03). |
| AG101-03 | Baja | `credencial_servidor_consola` sola se ignora sin aviso; una fila sin sitio no participa en el aviso de línea repetida. |

Sin comprobar por los revisores: ejecución de la migración y concurrencia en PostgreSQL (cubiertas en parte por la suite),
Excel y alta SSH en navegador, revocación de permisos entre vista previa y confirmación.

**Ronda aparte, abierta:** diagnóstico y correlación de `9b6049b` (sección más abajo).

## INFORME — consola SAFE desde el alta y desde planilla (ADR-100, `6b562cc`, 2026-12-02)

**Estado: detenido en `:8497` para la revisión del usuario. Codex NO aprueba; Antigravity aprueba con observaciones.
Hallazgos sin corregir.** Sin `:8480`, equipos reales, empaquetado ni push. Base `e54cea2`; sin migración.

- **Suite** (`make test` sobre `6b562cc`): 1579 pasadas, 0 fallidas, 7 omitidas, 32:26 (`dist/proofs/consola-asignacion-suite/`).
- **Demostración** (`scripts/test_console_assign_demo.sh`, Chromium, sintético, `dist/proofs/consola-asignacion/`): alta con
  «Sin CLI» y línea 2001; planilla con tres asignaciones nuevas; conflictos sin nada que aplicar; segunda carga «Sin cambios»;
  registro del simulador 74 → 74 líneas (cero sesiones). El primer intento falló por una espera del guion; se borró el nodo que
  creó y se repitió. El nodo de ejemplo es `C1-24-XXX-ALTA` en el servidor `demo-alta-telnet` (misma IP que
  `corr-consola-telnet`), porque `C1-24-XXX` ya existía con la línea 2001. Ese entorno contiene así el caso A100-02.
- Enlaces: `http://192.168.0.222:8497/m/discovery/nodes/new` · `/inventory/nodes/11` (alta) · `/inventory/nodes/1`
  (pendiente de credencial) · `/m/discovery/bulk?mode=update` (plantilla «Plantilla de consolas SAFE»).

### Codex (funcional): no aprobada — `dist/proofs/revision-asignacion/codex-informe.md`
| Id | Sev. | Dónde | Hallazgo |
|---|---|---|---|
| A100-01 | Alta | `core/node_update.py:368,467,981-989` | Dos filas del mismo nodo, una sin datos de consola, quedan ambas en conflicto (ejecutado). |
| A100-02 | Alta | `core/console.py:73-85,167-187`; `node_update.py:990-1007` | Dos servidores con distinto nombre y misma IP permiten el mismo puerto a dos nodos (ejecutado en lógica pura). |
| A100-03 | Media | `core/node_update.py:813-819` | En «su nombre actual» la consola se asigna sin distinguir mayúsculas (lectura). |
| A100-04 | Media | `core/node_update.py:378-395,463-465` | Con servidor desconocido, «Propuesta» combina el servidor actual con el puerto nuevo (lectura y captura). |
| A100-05 | Media | `node_update.py:1284-1298`; `console.py:164` | Dos confirmaciones simultáneas podrían interbloquearse (lectura, sin reproducir). |

Sin comprobar por Codex: `.xlsx` de punta a punta, reemplazo persistido, valores del formulario tras un error, concurrencia.

### Antigravity (permisos, credenciales, auditoría): aprobada con observaciones — `.../agy-informe.md`
Solo lectura y evidencia guardada. Sin hallazgos altos, secretos expuestos ni aperturas de consola. Sus identificadores
repiten los de Codex; aquí van como AG-.
| Id | Sev. | Hallazgo |
|---|---|---|
| AG-01 | Media | Interbloqueo posible entre carga masiva y guardado desde la ficha (relacionado con A100-05). |
| AG-02 | Baja | `update_routes.update_confirm` no revisa que el módulo `cli` siga activo. |
| AG-03 | Baja | Vista previa no ligada a quien la creó: otro editor con el identificador puede confirmarla o descartarla. |
| AG-04 | Baja | Sin restricción única (SEC-07); carrera con borrado de servidor o POST malformado dan error 500. |

**Siguen abiertos** los hallazgos de `9b6049b` (sección siguiente).

## INFORME FINAL — segunda ronda de correcciones (ADR-099, `9b6049b`, 2026-12-02)

**Estado: NO CERRADA. Codex (correlación): NO APROBADA. Antigravity (SAFE): APROBADA CON OBSERVACIONES, no apta para equipos reales. Nada de lo hallado en esta revisión está corregido; espera la decisión del usuario.** Sin `:8480` (desarrollo sigue en 0040), sin equipos reales, empaquetado ni push.

- **Desarrolló y probó:** Claude Code (`claude-sonnet-5-5`), commit `9b6049b`, migración 0042.
- **Suite completa sobre `9b6049b`:** PASS, 1576 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas, salida 0 (19:36:41–20:09:25 UTC). `dist/proofs/ronda2-suite/`.
- **Copia revisada (la misma para ambos, intacta):** `~/.local/share/codex-gemini-pilot/reviews/current.zCTZfii2`, con `profiles/` y evidencia web. Codex 20:15–20:17 UTC; Antigravity (`gemini-4-hydrogen-high`) hasta 20:21 UTC. Solo lectura; ninguno vio `:8497` en vivo ni ejecutó la suite. Informes completos: `dist/proofs/revision-ronda2/`.
- **Episodio nuevo para revisión visual:** http://192.168.0.222:8497/m/alerting/alert/32 (Telnet, línea 2001, sintético).

### Demostración en `:8497` (repetida sobre `9b6049b`; `dist/proofs/consola-acceso/`)

| Caso | Conexiones a la línea | Envíos de credencial | Comandos | Resultado |
|---|---|---|---|---|
| Sin identidad esperada | 0 | 0 | 0 | no configurado |
| Sin credencial SAFE | 0 | 0 | 0 | «Falta asignar credencial SAFE» |
| Línea a otro equipo (2002) | 1 | 1 (aceptado por el otro equipo) | 0 | identidad incorrecta |
| Segunda petición a esa línea | 0 | 0 | 0 | reservada |
| Credencial rechazada | 1 | 1 | 0 | rechazada |
| Alarma y chat a la vez | 2, una tras otra | 2 | 8 | ambas ok |
| Cancelación, cierre confirmado (extremo lento) | 2 | 2 | 7 | la segunda esperó su turno |
| Cancelación, cierre sin confirmar | 1 | 1 | 3 | reservada; la segunda no abre |
| C1-24-XXX, Telnet 2001 | 1 | 1 | 4 | ok, «tramo probable»; dos caídas del puerto, dos episodios |

Navegador (Chromium): lector y administrador ven separados el episodio vigente y el anterior; solo el administrador ve el campo del nombre esperado y las auditorías.

### Resultado por hallazgo

| Id | Revisor | Dictamen sobre `9b6049b` |
|---|---|---|
| F-01 | Codex | En parte: si el trap trae un `ifDescr`/`ifName` que no coincide literalmente con el mapa, se descarta sin mirar el `ifIndex` |
| F-02 | Codex | En parte: el objetivo ya se juzga por su chequeo, pero puede rotular «alarma abierta» una alarma resuelta |
| F-04 | Codex | En parte: ver C2-02 |
| F-09 | Codex | Corregido |
| Episodios (F-10) | Codex | En parte: ver C2-01 y C2-03 |
| F-03, F-05, F-11 | Codex | Corregidos |
| F-08 | Codex | En parte |
| F-06, F-07 | Codex | Sin corregir (no se pidió) |
| NEW-01, NEW-02, NEW-03 | Antigravity | Corregidos (con A2-01 a A2-04) |
| SEC-02 | Antigravity | En parte, por límite: la credencial llega antes de conocer el nombre; Telnet en claro |
| SEC-03 | Antigravity | En parte: alias, sesiones ajenas a zt-nms, sin liberación manual, A2-01 y A2-02 |
| NEW-07, SEC-05 | Antigravity | En parte |
| NEW-04, NEW-05, NEW-06, SEC-07, SEC-08 | Antigravity | Sin corregir (no se pidió) |

### Hallazgos nuevos, introducidos por estas correcciones

| Id | Sev. | Archivo (bajo `src/ztnms/modules/`) | Impacto | Contraste de Claude Code |
|---|---|---|---|---|
| C2-02 (Codex) | **Alta** | `datasources/queries.py:194-201`, `alerting/correlation.py:190-196` | Un puerto repetido (`p`,`p` o `p`,`P`) cuenta como dos líneas: «tramo probable» con una sola caída observada | Reproducido |
| C2-01 (Codex) | Media | `alerting/correlation.py:90-123` | Dos caídas en el mismo segundo quedan como un solo episodio vigente | Reproducido |
| C2-03 (Codex) | Media | `alerting/correlation_gather.py:298-309` | Una alarma abierta tras la recuperación se asigna al episodio ya cerrado | Por lectura |
| A2-01 (Antigravity) | Media | `cli/console.py:179-201` | La reserva no se renueva: una sesión de más de 600 s permite una segunda | Por lectura; los tiempos configurables no tienen tope |
| A2-02 | Media | `cli/session.py:22-24,143-166` | Cierre dado por confirmado sin serlo: «is now available» en una salida, o conexión caída entre comandos | Por lectura; sin hardware |
| A2-03 | Media | `cli/console.py:417` | El `commit` dentro de `run_keys` parte la escritura del llamador | Por lectura. Hoy `read_metric` no tiene llamadores en `src/` y el diagnóstico sí hace commit |
| A2-04 | Baja-media | `cli/diagnosis.py:466-500` | Diagnóstico de alarma cancelado queda `running` hasta 600 s; la auditoría no dice si la credencial llegó | Por lectura |
| A2-05 | Baja | plantillas `node.html` | Un `sysName` de 1–2 caracteres se muestra como esperado y luego se rechaza | Por lectura |

### Límites y decisiones pendientes

- La identidad ahora exige mayúsculas y minúsculas exactas.
- Una línea reservada no se puede liberar desde la web antes de los 600 s; tras conectar a un equipo equivocado, corregir el cableado obliga a esperar.
- Las señales de cierre de servidores de consola reales no están verificadas.
- Las líneas ya configuradas siguen sin lectura hasta asignarles credencial SAFE (0041).
- Decide el usuario qué corregir. Toda corrección crea otra versión, que vuelve a las dos revisiones.

## Correcciones de la revisión de `d69c4fd` (ADR-098, `9cbe826`): resultado y dictámenes (2026-12-02)

**Estado: NO CERRADA. Codex: NO APROBADA. Antigravity: aprobada con observaciones. Nada de lo hallado en esta revisión está corregido; espera la decisión del usuario. Sin push, empaquetado ni equipos reales; desarrollo sin actualizar (sigue en 0040).**

- **Desarrolló y probó:** Claude Code (`claude-sonnet-5-5`), commit `9cbe826`, migración 0041.
- **Suite completa sobre `9cbe826`:** PASS, 1561 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas, salida 0 (18:39:13–19:11:41 UTC). Evidencia `dist/proofs/correcciones-suite/`.
- **Copia revisada (la misma para ambos, intacta):** `~/.local/share/codex-gemini-pilot/reviews/current.WVk3jDxI`, con `profiles/` y evidencia web. Codex `gpt-6.2-sol` (18:39–18:41 UTC); Antigravity `gemini-4-hydrogen-high` (18:39–18:44 UTC). Ninguno vio `:8497` en vivo ni ejecutó la suite. Informes completos: `dist/proofs/revision-correcciones/`.
- **Demostración en `:8497`** (`scripts/test_console_access_demo.sh`, sintético; `dist/proofs/consola-acceso/`):

| Caso | Sesiones | Intentos de autenticación | Comandos | Resultado |
|---|---|---|---|---|
| Línea a otro equipo (2002) | 1 | 1 (aceptado por el otro equipo) | 0 | identidad incorrecta |
| Credencial rechazada | 1 | 1 | 0 | autenticación rechazada |
| Alarma y chat a la vez | 2, una tras otra | 2 | 8 | ambas ok |
| Válido, Telnet 2001 | 1 | 1 | 4 (paginación, 2 lecturas, salida) | ok, «tramo probable»: http://192.168.0.222:8497/m/alerting/alert/21 |

  Navegador (Chromium): el lector no recibe auditorías en pantalla ni en el HTML; el administrador sí. Alarmas con informe anterior (#2, #3, #5, #6): ídem. En la #21 el incidente reúne 16 registros porque el recorrido se repitió varias veces dentro de la ventana. La primera corrida mostró que la línea se soltaba antes de cerrarse la sesión; se corrigió antes de `9cbe826`.

### Resultado por hallazgo

| Id | Revisor | Dictamen sobre `9cbe826` |
|---|---|---|
| SEC-01 | Antigravity | Corregido |
| SEC-02 | Antigravity | En parte: una sola credencial y un intento; sigue viajando antes de conocer el nombre (límite) y Telnet en claro |
| SEC-03 | Antigravity | En parte: ver NEW-02, NEW-03, NEW-04 |
| SEC-04 | Antigravity | Corregido, con NEW-01 y NEW-06 |
| SEC-06 | Antigravity | Corregido (queda sin auditar el rechazo por perfil sin lecturas) |
| F-01 | Codex | **En parte:** un `linkUp` que solo trae `ifIndex` se descarta y la caída sigue vigente (reproducido) |
| F-02 | Codex | **En parte:** el nodo objetivo se fuerza a silencioso por la alarma aunque su chequeo diga otra cosa |
| F-03 | Codex | Corregido |
| F-04 | Codex | **En parte:** se pierde `line_count`: una relación con varias líneas cuenta como una |
| F-05 | Codex | Corregido |
| Mismo incidente (F-08) | Codex | En parte: agrupa por puerto, no por episodio |
| SEC-05, SEC-07, SEC-08, F-06, F-07 | ambos | Sin corregir (no se pidió) |

### Hallazgos nuevos, introducidos por las correcciones

| Id | Sev. | Archivo (bajo `src/ztnms/`) | Impacto | Contraste de Claude Code |
|---|---|---|---|---|
| F-09 (Codex) | Alta | `modules/alerting/correlation_gather.py:210-230` | `down` seguido de `notPresent`/`unknown`/`testing` sigue dando la caída por vigente | Reproducido |
| F-10 (Codex) | Media | `correlation_gather.py:181`, `correlation.py:70` | Dos caídas separadas por una recuperación aparecen como una sola | Por lectura |
| F-11 (Codex) | Media | `correlation_gather.py:264-286` | Cualquier alarma del mismo puerto (p. ej. errores) se rotula «derivada de las muestras» y va a favor | Por lectura |
| NEW-01 (Antigravity) | Media-alta | `modules/cli/console.py:227-264` | Sin `sysName`, la credencial SAFE viaja y recién después se rechaza | Confirmado por lectura |
| NEW-02 | Media | `modules/cli/console.py:253-289`, `session.py:135-145` | Cancelación u otra excepción deja la conexión abierta y suelta el bloqueo | Por lectura |
| NEW-03 | Media | `modules/cli/console.py:136-151,252` | La espera retiene un cupo global y conexiones del pool hasta 60 s | Por lectura; agotamiento supuesto |
| NEW-04 | Baja-media | `console.py:142`, `core/console.py:129-146` | Alias del mismo servidor evaden el bloqueo (límite anotado) | Por lectura |
| NEW-05 | Baja | `modules/cli/access.py:153-166` | Borrar una credencial usada solo en SAFE no avisa y deja líneas sin lectura | Por lectura |
| NEW-06 | Baja | `modules/cli/console.py:98` | Un prompt IOS-XR admitido por el perfil puede no reconocerse | Por lectura |
| NEW-07 | Baja | `session.py:141-144`, `cli/routes.py:43` | Espera del cierre sin filtrar ANSI; valor no numérico en el formulario da 500 | Por lectura |

**Decisiones pendientes del usuario:** (1) `sysName` con dominio y prompt sin él queda sin lectura por consola; (2) las líneas existentes quedan sin lectura hasta asignarles credencial SAFE; (3) qué corregir: toda corrección crea otra versión que vuelve a las dos revisiones.

## Informe de las tres IA: correlación de transporte y consola SAFE Telnet (2026-12-02)

**Estado: dos revisiones hechas, hallazgos SIN corregir, a la espera de la decisión del usuario. No empaquetar.**

| IA | Papel | Versión | Resultado |
|---|---|---|---|
| Claude Code (`claude-sonnet-5-5`) | Desarrolló (`057adac`; consola SAFE `c0ce7d3..88d7c87`), probó, contrastó hallazgos | `d69c4fd` | Este informe |
| Codex (`gpt-6.2-sol`, `--sandbox read-only`, 17:35–17:37 UTC) | Funcional | `d69c4fd`, base `88d7c87` | Escenarios respaldados; **observaciones bloqueantes** |
| Antigravity (`gemini-4-hydrogen-high`, `--sandbox --mode plan`, 17:35–17:42 UTC) | Seguridad y operación | `d69c4fd`, bases `88d7c87` y `c0ce7d3` | **Aprobado con observaciones; no apto para equipos reales sin corregir los altos** |

**Copia común:** `~/.local/share/codex-gemini-pilot/reviews/current.uf6a1ihv` (archivos versionados de `d69c4fd`, dos diffs, manifiesto, `SHA256SUMS` y evidencia sintética; intacta al terminar). Encargos, informes completos y registros: `dist/proofs/revision-correlacion/` (fuera de git).
**Límites de la revisión:** ninguno vio la interfaz de `:8497`; la copia no incluyó `profiles/` (omisión de Claude Code: Antigravity no leyó las expresiones de prompt) ni la exportación de la base de la demo; sin hardware ni Neo4j real.

**Suite:** `make test` PASS, 1550 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas, salida 0 (16:50:54–17:22:52 UTC), sobre `88d7c87` + correlación sin confirmar (mismo `src/` que `057adac`/`d69c4fd`). **No incluye el cambio del escenario Telnet** (scripts de `tests/browser/`, fuera de pytest; su recorrido: 8 PASS). No se repitió.

**Respuestas:** escenario 1, «tramo probable» justificado como hipótesis en el caso sintético; muestra, trap y alarma derivada se listan como tres evidencias a favor sin decir que son un mismo origen (la regla no suma votos). Escenario 2, «causa no determinada». Solo mapa: «causa no determinada» (o «dependencia compartida» con dos silencios). SAFE: la sesión Telnet en 2001 y la separación de `cli_method` constan en la evidencia; con la línea mal conectada el otro equipo puede recibir **todos los usuarios y contraseñas de la cadena del nodo** (hasta 5) y, si la consola es SSH, antes el servidor de consolas su propio login; ante hostname distinto no se envía ningún comando de diagnóstico.

### Hallazgos de Codex (funcional). Rutas bajo `src/ztnms/`

| Id | Sev. | Archivo:línea | Impacto | Contraste de Claude Code |
|---|---|---|---|---|
| F-01 | Alta | `modules/alerting/correlation_gather.py:180`, `correlation.py:176` | Un `down` ya recuperado (`up` posterior) sigue dando «tramo probable» | Reproducido |
| F-02 | Alta | `correlation_gather.py:108-122`, `modules/discovery/status.py:81` | `warning` (incluye reinicio reciente) o estado viejo cuenta como silencio; una alarma resuelta se llama «abierta» | Por lectura |
| F-03 | Media | `correlation.py:176,259` | «Tramo probable» sin saber nada de otros equipos detrás | Reproducido |
| F-04 | Alta | `correlation.py:75,107`, `correlation_gather.py:168` | Con enlaces paralelos, un puerto caído y otro arriba dan «tramo probable» | Reproducido |
| F-05 | Alta | `modules/datasources/queries.py:287-304`, `correlation_gather.py:383` | Se ignora `truncated`: una ruta alternativa fuera del subgrafo no se ve | Por lectura (`truncated` no se usa) |
| F-06 | Media | `correlation_gather.py:165,180` | No distingue puerto deshabilitado administrativamente de avería | Por lectura |
| F-07 | Media | `correlation.py:97,148` | Mapa desconectado se informa como «caminos alternativos» | Reproducido |
| F-08 | Media | `correlation_gather.py:214,440`, `_correlation.html:13` | Evidencias de un mismo origen y alarmas ajenas al puerto parecen corroboración | Por lectura |

### Hallazgos de Antigravity (seguridad y operación)

| Id | Sev. | Archivo:línea | Impacto | Contraste de Claude Code |
|---|---|---|---|---|
| SEC-01 | Alta | `modules/alerting/correlation_gather.py:233-266`, `modules/alerting/manifest.py:59`, `web/state.py:26` | Un `VIEWER` ve en la alarma usuarios y acciones de la auditoría, que es solo de `ADMIN` | Confirmado por lectura; **introducido en esta entrega** |
| SEC-02 | Alta | `modules/cli/console.py:170-218` | Telnet en claro y toda la cadena de credenciales antes de conocer la identidad | Confirmado; el envío antes de verificar ya era límite documentado (ADR-095) |
| SEC-03 | Alta | `modules/cli/console.py:152-238` frente a `cli/service.py:159-162` | Sin límite ni bloqueo por línea: sesiones simultáneas; contradice ADR-096 | Confirmado (no hay semáforo) |
| SEC-04 | Media | `modules/cli/console.py:69-107`, `web/routes/inventory.py:634-647` | La identidad acepta `display_name` editable, su prefijo antes del punto y `/` o `:` como separadores | Confirmado por lectura |
| SEC-05 | Media | `modules/cli/session.py:59-138`, `console.py:86,222-236` | Sesión ya abierta en la línea: Enter y espacio antes de verificar, `quit` la expulsa; salida sin confirmar | Código leído; efecto en hardware es supuesto |
| SEC-06 | Media | `modules/cli/diagnosis.py:251,503` (y rechazos previos sin auditoría) | Diagnóstico de chat/MCP por IP de gestión queda auditado como «sistema» | Confirmado (no pasa `actor`) |
| SEC-07 | Media | migración 0039, `core/console.py`, `modules/cli/routes.py:120-138` | Sin `UNIQUE` por línea; cualquier puerto TCP; editar host/método no revisa líneas asignadas | Falta de `UNIQUE` confirmada; resto por revisor |
| SEC-08 | Baja | `alerting/templates/alert.html:41`, `console.py:105`, `correlation_gather.py:453` | «consola SAFE» repetido; 80 caracteres del prompt ajeno visibles; ruta SAFE no ubicable si el servidor es un nombre DNS | Repetición confirmada en la plantilla (en dos líneas) |

## Correlación de transporte en el diagnóstico (ADR-097), en desarrollo y en revisión (2026-12-02)

Etapa 2 MCP aprobada por el usuario (`88d7c87`). Esta entrega: la alarma de un nodo sin gestión muestra un informe con topología Neo4j (solo lectura), vecinos, alarmas, traps, estados de interfaz, auditorías y un pasaje de guía. Sin migración, versión ni empaquetado. El stack de desarrollo **no se actualizó** (sigue en la imagen anterior).

- **Demostración (entorno aislado, datos sintéticos):** `KEEP=1 scripts/test_correlation_isolated.sh` (base `ztnms_iso_corr`, `zt-test-corr-neo4j`, worker y web en el puerto **8497**; bajar con `scripts/test_correlation_isolated.sh --down`). **36 PASS, 0 FAIL.** Usuario `revisor`; contraseña en `dist/proofs/correlacion-aislada/acceso-revision.txt` (fuera de git).
  - Escenario 1: `/m/alerting/alert/2` (C1-24-XXX, SAFE respondió; también 3 y 4): tramo probable zd-acc1 ↔ C1-24-XXX.
  - Escenario 2: `/m/alerting/alert/5` (ZD-X1): causa no determinada.
  - Respuestas literales: `respuesta-*.txt` en la misma carpeta.
- **Qué es real y qué sintético:** reales contra el simulador: caída SNMP/ICMP, consola SAFE, respuesta SNMP de los vecinos, alarmas y consulta Neo4j. Insertados por la semilla: grafo, estado de puerto, trap `linkDown`, auditorías del operador y la guía. La alarma de interfaz de zd-acc1 la abrió el evaluador **a partir de la muestra insertada**: no es evidencia independiente.
- **No probado:** grafo real, traps por UDP en este recorrido, poller escribiendo los estados, actualización tardía del informe (las cuatro alarmas coincidieron: una versión por alarma), diseño en móvil, redacción con LLM (no implementada).
- **Pendiente menor:** el detalle de una línea SAFE que rechaza la conexión dice «no se pudo leer la clave del equipo: ConnectionRefusedError» (texto anterior del ejecutor, confuso).
- **Detenido para la revisión del usuario.** **Suite completa: PASS**, 1550 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas, salida 0 (16:50:54–17:22:52 UTC), sobre `88d7c87` más los cambios de esta entrega sin confirmar; después de empezar solo cambiaron scripts de `tests/browser/` que pytest no recoge. Evidencia `dist/proofs/correlacion-suite/`.
- **Revisión independiente del diff: hecha después** (informe arriba); al cerrar la entrega estaba pendiente (incluida la de Antigravity: consulta nueva a Neo4j, datos que llegan al informe de la alarma, scripts del entorno aislado). Escrito y comprobado solo por Claude Code, sin lectura completa del diff como revisión.

### Consola SAFE por Telnet en el entorno de :8497 (2026-12-02)

- `scripts/test_correlation_telnet.sh` actúa sobre el entorno conservado: C1-24-XXX pasa a `corr-consola-telnet` (172.31.10.140, **Telnet, puerto 2001**), guardado en su ficha; el acceso por la IP de gestión sigue aparte (`cli_method = none`). El protocolo de consola es del **servidor de consolas** al que apunta cada nodo; los otros tres nodos siguen en su servidor SSH. `zt-lab-console` no se tocó. **Sin cambios de producto.**
- Episodio nuevo: **alarma #6** (la #2 se cerró a mano y conserva diagnóstico e informe). 8 PASS, 0 FAIL; el simulador registra una sesión Telnet en 2001 y el prompt `<C1-24-XXX>` antes del primer comando. Evidencia: `dist/proofs/correlacion-telnet/`.
- En el informe de la #6 ya no figuran el trap ni la alarma de interfaz (quedaron fuera de la ventana de 15 min); la muestra de puerto caído se renovó **de forma sintética** (aquí no corre poller).
- **Espacio (solo lectura):** 16,9 GiB libres en `/`; no se retiró nada. `scripts/test_correlation_isolated.sh` dejaba un volumen anónimo de Neo4j por pasada (corregido con `rm -v`); queda uno huérfano de 541 MB, pendiente de autorización.

## Consola SAFE, Etapa 2: herramienta MCP `diagnosticar_nodo` (ADR-096), en desarrollo y en revisión (2026-12-02)

Aprobada la demostración de SAFE, se hizo la Etapa 2. **Sin migración, sin empaquetar, sin versión.** Commit `ab69cfe`. Retorno: imagen `zt-nms:dev-aa39a3b` (anterior; sin cambios de base, se vuelve sin migrar).

- **Qué es:** `diagnosticar_nodo {node, objetivo: completo|cpu}` en `POST /api/v1/ai/mcp`. Llama a `ai/live.run_for_node`, la misma función del chat, que llama a `modules/cli/diagnosis.run`, el ejecutor del worker para las alarmas. No reimplementa nada.
- **Criterio de aceptación, cumplido:**
  - *Un cliente MCP autorizado pide el diagnóstico de un nodo de ensayo:* `scripts/test_mcp_diagnosis.py` (cliente HTTP real contra `:8480`, sesión y CSRF) diagnosticó C1-24-XXX por la línea SAFE 2001 → operativo, `reached_by=safe`, cuatro intentos citados. Respuesta literal y resultado en `dist/proofs/etapa2-mcp/mcp-dev.txt`.
  - *Respeta los permisos del operador:* exige `cli.run` y el módulo `cli` (más `core.inventory.view`). Un lector no la ve en `tools/list` y su llamada se rechaza («herramienta desconocida o no permitida»). Auditoría `ai.mcp` y la sesión de consola (`console.read`) nombran a quien la pidió.
  - *Misma evidencia que el chat y la alarma:* la evidencia sale de `live.from_row` sobre la fila guardada; la prueba de integración compara, texto por texto, la del MCP con la del chat, y `conclusion` e `attempts` con lo que imprime la ficha de la alarma. El simulador confirma que por la línea solo llegaron `screen-length 0 temporary`, `display version`, `display ip interface brief` y `quit`.
- **Añadidos de seguridad (ADR-096):** anuncia `openWorldHint: true` (campo `McpTool.live`; el resto sigue en `false`); el **agente con modelo nunca la recibe** salvo que se la nombre (`only`): probado también para un admin con el módulo `cli`; un diagnóstico del mismo nodo y objetivo de menos de 30 s se **reutiliza** (`reused: true`, advertencia en `missing`) para que un bucle no reabra líneas.
- **Pruebas nuevas:** 3 de integración sobre el endpoint HTTP real (`test_mcp_diagnosis.py`) y 1 del agente (`test_ai_agent.py`). Los listados de herramientas existentes no cambian para un lector.
- **Pendiente de hardware real y límite del login previo a la verificación del hostname:** igual que en ADR-094/095; esta herramienta no añade comandos (solo las claves `live` del perfil).
- **Protocolo de la línea 2001: SSH**, no Telnet. Lo demuestran la conclusión guardada en `mcp-dev.txt` («lab-consola-ssh» · línea 2001 (ssh)), el intento `safe` del diagnóstico #9 y `2001 ssh login` en el log del simulador (`lab/cli-sim/console-lines.conf` la define como `ssh`).
- **Llamada explícita por SAFE Telnet: PASS** (2026-12-02 16:22:23 UTC). `diagnosticar_nodo {node: C2-07-YYY}` por `POST /api/v1/ai/mcp` con un operador temporal (eliminado al terminar). Diagnóstico **#10 nuevo** (`reused: false`), nodo «C2-07-YYY (172.31.10.105)», vía «consola SAFE «lab-consola-telnet» · línea 7002 (telnet)», con hora en la conclusión y en cada intento; identidad verificada; operativo, `reached_by=safe`. Sesión nueva en el simulador: `7002 telnet wake` → `login` → `terminal length 0`, `show version`, `show ip interface brief`, `exit` → `logout`. Auditoría `ai.mcp` (id 1892) y `console.read` (id 1891) con el mismo usuario. El código de `zt-api` coincide con `ab69cfe` en los seis archivos comparados (MCP, `live`, diagnóstico, consola, transporte y sesión). Evidencia: `dist/proofs/etapa2-mcp/` (`mcp-telnet.json`, `telnet-simulador.log`, `telnet-bd.txt`, `telnet-codigo.txt`, `mcp_telnet.py`).
- **Suite completa de la Etapa 2: PASS**, 1543 pasadas, 0 fallidas, 7 omitidas (4 sin clave de Anthropic, 1 sin nodo interno, 1 de volumen, 1 sin walks reales), 7 deseleccionadas, salida 0, 31 min (05:31:09–06:02:18 UTC) sobre `ab69cfe` (`base-commit`; ningún archivo de código o pruebas se modificó después de empezar). Evidencia: `make-test.log`, `exit-code`. No se repitió.
- **Detenido para la revisión del usuario:** sin empaquetar y sin empezar la correlación con Neo4j, auditorías ni RAG.

## Consola SAFE, Etapa 1: diagnóstico por nodo con respaldo SAFE (ADR-095), en desarrollo y en revisión (2026-12-02)

Vigente para la revisión de desarrollo; **sin empaquetar, sin versión, sin tag**. Migración **0040** (`make migrate`; baja a 0039 sin pérdida, ver «Retorno»). `ZTNMS_MODULES` no cambia (`cli` y `alerting` ya están).
Completa ADR-094. **Etapa 2 pendiente de su aprobación de esta demostración** (más abajo).

- **Enlaces de revisión (desarrollo, `http://192.168.0.222:8480`; requieren sesión):**
  - ficha donde se configura SAFE: `/inventory/nodes/868#consola` (C1-24-XXX: IP de gestión, `172.31.10.120:2001`, protocolo ssh, última verificación de identidad, y el formulario de servidor y puerto);
  - alarma con su diagnóstico automático: `/m/alerting/alert/387#diagnostico` (también `388` ping falla/SSH funciona, `389` línea de otro equipo, `390` sin vías);
  - la consola de servidores: `/m/cli/consoles`.
- **Respuesta literal del chat** (Inicio → «Preguntar a la IA», motor «Reglas», alcance toda la red), tomada en Chromium en `:8480`:
  - «CPU actual de C1-24-XXX» → *2026-12-02 04:55:30 UTC · C1-24-XXX respondió por consola SAFE «lab-consola-ssh» · línea 2001 (ssh). CPU 17%. Solo se comprobó el equipo por la consola serie: su gestión habitual no respondió. Intentos: SNMP: no configurado; SSH en la IP de gestión: no configurado; consola SAFE: respondió.* (confianza Confirmado; «lo medido no pasó por el monitoreo ni se guardó como muestra»)
  - «Diagnostica C1-24-XXX ahora» → *… respondió por consola SAFE «lab-consola-ssh» · línea 2001 (ssh). Tiempo en servicio 1 day, 12 hours, 0 minute; interfaz de gestión GigabitEthernet0/0/1 up. Solo se comprobó el equipo por la consola serie… Intentos: ICMP: sin respuesta (tiempo agotado); SNMP: sin respuesta (tiempo agotado); SSH en la IP de gestión: no configurado; consola SAFE: respondió.*
  - Texto completo en `dist/proofs/etapa1-diagnostico/capturas-chromium/chat-respuestas.txt`.
- **Qué hace** (decisiones en ADR-095): el evaluador, al **abrir** una alarma de nodo sin respuesta, encola un diagnóstico ligado a ese episodio (único por alarma); un worker aparte lo ejecuta con la web cerrada. Registra el origen (hoy siempre SNMP: **no existe un detector ICMP**; el diagnóstico prueba ICMP como intento propio), recorre ICMP → SNMP → SSH/Telnet en la IP de gestión → línea SAFE solo si las anteriores no dan las lecturas, verifica la identidad de la línea antes de enviar comandos, y adjunta a la alarma una conclusión con hora, vía, intentos y evidencia. No cierra la alarma. El chat usa el mismo ejecutor.
- **Demostración en entorno aislado** (`scripts/test_diagnosis_isolated.sh`: base `ztnms_iso_diag`, **solo un contenedor worker**: no hay api, web ni chat; 17 comprobaciones PASS; evidencia `dist/proofs/etapa1-diagnostico/aislado/`):
  - **Ping falla y SSH funciona** (D1-PING-SSH): ICMP y SNMP sin respuesta, SSH ok → `reached_by=ssh`; **el simulador no vio nada en la línea 2002** (existe y no se abrió).
  - **Gestión inaccesible y SAFE disponible** (C1-24-XXX, línea 2001): con la web cerrada la alarma abre la línea, se verifica el prompt, se guarda el diagnóstico; el simulador recibió solo `screen-length 0 temporary`, `display version`, `display ip interface brief`, `quit`; **la línea se abrió una sola vez** tras varias reevaluaciones y no hay segundo diagnóstico.
  - **Línea de otro equipo** (D3-OTRO-EQUIPO, línea 2004): `identity_mismatch` (mostró «<C5-30-VVV>»), estado desconocido; **el simulador no recibió ningún comando**.
  - **Todas las vías caídas** (D4-SIN-VIAS): ICMP, SNMP, CLI deshabilitada y `no_console`; conclusión «Estado actual del nodo: desconocido» con los intentos.
  - **Chat sin alarma:** probado en integración (`test_console_safe.py`, `test_diagnosis.py`) y en Chromium sobre desarrollo (arriba).
  - **Nueva caída tras recuperar** tiene su propio diagnóstico: probado en integración (`test_the_alarm_queues_one_diagnosis_per_episode…`), no en el entorno aislado.
- **Pruebas nuevas:** 12 unitarias, 6 de integración del ejecutor (5 escenarios + el episodio de alarma), 3 de chat reescritas, 1 web (ficha y alarma). Chromium en `:8480` a 1440 y 390 px: 32 comprobaciones PASS, 0 errores de consola (`scripts/test_browser_diagnosis.sh`). `test_cli_uses` se ajustó (el uso `live`).
- **Se corrigió por el camino:** la FK de `node.console_server_id` borraba el servidor dejando el puerto sin servidor (la restricción de ADR-094 lo rechazaba con un error de base): ahora es `RESTRICT` (0040).
- **Pendiente de hardware real** (lista completa en ADR-094 y ADR-095): servidor de consolas y equipos reales, salidas reales de `display/show version` e `ip interface brief` (las regex se escribieron contra salidas sintéticas), ICMP desde el servidor de producción, tiempos reales.
- **El login previo a la verificación del hostname (límite decidido, no resuelto):** la consola serie no muestra el nombre hasta después del login. Si la línea no está ya en un prompt, **las credenciales CLI del nodo llegan al login del equipo que esté tras la línea** y solo entonces se compara el prompt con el nombre del nodo. En la línea equivocada del ensayo el simulador registró `login C5-30-VVV` y ningún `cmd`. Cada intento lo dice («pero las credenciales del nodo sí llegaron al login de esa línea»). Con las mismas credenciales en equipos distintos las recibe; con credenciales distintas solo hay rechazo. Para cerrarlo haría falta un banner con el hostname antes del login o verificar la línea por otra vía (dato del servidor de consolas real).
- **Retorno:** imagen `zt-nms:dev-fa6eac0` (anterior). Antes de volver hay que bajar 0040 (`alembic downgrade 0039`): borra `node_diagnosis` y devuelve la FK a `SET NULL`.
- **Suite completa de la Etapa 1: PASS**, 1539 pasadas, 0 fallidas, 7 omitidas (31 min; empezó sobre el árbol de `aa39a3b`, antes de las ediciones de la Etapa 2; la corrida de la Etapa 2 la sustituye). Evidencia `dist/proofs/etapa1-diagnostico/`.

### Etapa 2: ver la sección siguiente (hecha el mismo día tras su aprobación de la demostración de SAFE).

## Consola SAFE (ADR-094), en desarrollo y en revisión (2026-12-02)

Vigente para la revisión de desarrollo; **sin empaquetar, sin versión, sin tag**. Migración **0039** (aditiva): `make migrate`. `ZTNMS_MODULES` no cambia.

- **Lo que se pidió:** escribir «CPU del nodo C1-24-XXX» en el chat general, incluso con cero alarmas; si la gestión habitual no responde, leer por la consola
  SAFE habilitada para ese nodo, verificar la identidad y mostrar valor, hora y vía.
- **Lo que había:** nada de SAFE (solo `safe_ip`, informativa). Se construyó: servidores de consola + línea por nodo, lectura `live` del perfil,
  verificación de identidad (huella SSH por nodo y línea + prompt con el nombre del nodo), intención del chat y simulador. Diseño y límites: ADR-094.
- **Se eligió** (aprobado): puerto TCP por línea, SSH con huella verificada y Telnet.
- **Desarrollo:** `make up` con 0039 aplicada; datos del laboratorio con `lab/scripts/seed_lab_console.py` (servidores `lab-consola-ssh` y `lab-consola-telnet`, nodos
  `C1-24-XXX`, `C2-07-YYY`, `C3-99-ZZZ`). Retorno: imagen `zt-nms:dev-c0ce7d3`; para volver hay que **bajar 0039 antes** (`alembic downgrade 0038`) o dejar la base: la
  imagen anterior ignora las columnas nuevas pero sus pruebas de migración fallarían.
- **Demostrado en Chromium (1440 y 390 px, `:8480`, 23 comprobaciones, 0 fallos, `scripts/test_browser_console.sh`):** «CPU del nodo C1-24-XXX» → 17 % por consola SAFE
  `lab-consola-ssh` línea 7001, con hora UTC y comando; `C2-07-YYY` → 7 % por Telnet, línea 7002; `C3-99-ZZZ` (línea cableada a otro equipo) → **sin valor**: «no respondió como ese
  equipo» y el prompt visto. `forbidden.log` del simulador vacío; `console.log` muestra «wake» sin «logout» en la línea equivocada (no se envió ni «quit»).
- **Pruebas:** 21 unitarias nuevas, 8 de integración contra el simulador (Telnet, SSH sin y con huella aceptada, línea equivocada, chat con gestión caída, con gestión viva y sin línea) y 1 web.
  Ajustada `test_cli_uses` (el uso `live` existe pero no se concede por defecto). Suite completa: ver el último punto de esta sección.
- **Falta validar en hardware real** (detalle en ADR-094): el servidor de consolas de la red y cómo presenta la línea, cómo se despierta y se cierra una línea real, el login del equipo
  por consola, la **salida real** de `display cpu-usage`/`show processes cpu`, el hostname del prompt frente al `sysName`, y los tiempos con una línea serie lenta. **Riesgo
  decidido:** las credenciales del nodo llegan al login del equipo que esté tras la línea antes de poder comprobar su nombre.
- **Fuera de esta ronda:** otras magnitudes (memoria, temperatura), lectura por consola desde el MCP o desde la ficha del nodo, alta de líneas por importación CSV, alerta cuando una línea
  falla, empaquetado y autodiagnóstico.
- **Suite completa: PASS**, `make test` código 0 sobre el árbol de este commit (2026-12-02, 30 min 15 s): **1521 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas**. Evidencia `dist/proofs/safe-console/` (`make-test.log`, `exit-code`, tiempos).

## Importar nodos sin PRTG, en desarrollo y en revisión (2026-12-01, `1f98aea`)

Vigente para la revisión de desarrollo; sin empaquetar. Solo interfaz y una prueba; sin migración.

- **Fuentes de alta:** CSV/Excel o lista pegada, y Zabbix (`/m/discovery/legacy`): archivo JSON `zabbix_export.hosts` o conexión a su
  API (solo administradores). **Ninguna de las dos vías de Zabbix se ha probado contra un Zabbix real** (BLOQUEOS, M14). Neo4j y SQL no
  dan de alta nodos; la pantalla lo dice.
- **PRTG:** retirado de la interfaz. El backend (parser, `legacy-fetch`, importaciones guardadas) no cambió y sigue admitiéndolo si se
  pide a mano.
- **Pruebas** afectadas: 51 pasadas, 1 omitida; la suite completa no se repitió. Chromium en `:8480` (1440 y 390), 0 fallos: sin «PRTG»
  y CSV sintético hasta la vista previa, directo y con asignación de columnas; ambas descartadas, sin nodos ni sitios nuevos.
- **Desarrollo:** imagen `sha256:ffd45a46…`, 452 archivos iguales a `1f98aea`, `/health/ready` 200. Retorno: `zt-nms:dev-7e8cc25`.
- Evidencia `dist/proofs/import-sin-prtg/`.

## Salud de la recolección (ADR-093), en desarrollo y en revisión (2026-12-01, `7e8cc25`)

Vigente; sustituye a la sección siguiente en lo que toca a la revisión de desarrollo. Sin empaquetar.

- **Causa del «Degradado · el poller no completa ciclos»: falso positivo.** Saltaba con el último ciclo de más de 180 s y solo hay ciclo
  cuando hubo algo que leer. Con el ítem cada 300 s: 288 lecturas en 24 h, entre 4:59 y 5:03, ninguna perdida.
- **Cambio:** una decisión para pantalla, API y aviso ([ADR-093](DECISIONS.md)); columna «Ítems» corregida; el incidente separa última
  señal recibida, lectura que debía ejecutarse y detección, y dice «desde» solo cuando un dato guardado lo fecha. Sin migración.
- **Pruebas:** suite completa **1487 pasadas, 0 fallidas** (`make-test.log`) sobre el árbol **anterior** a la corrección de la columna y
  los textos; sobre `7e8cc25`, **200 pruebas afectadas pasadas** (lista en `afectadas.txt`). La suite completa no se repitió.
- **Demostración aislada** (`scripts/test_poller_stall.sh`, árbol anterior; la detección no cambió, solo textos y datos del incidente):
  lecturas 05:21:30 y 05:26:31 sin avisos; poller detenido 05:27:54; aviso 05:33:07 (`Alertas activas: 1 críticas.`), uno solo mientras
  duró; restablecido 05:40:23; muestra 05:41:31; recuperación confirmada 05:42:06. 0 fallos. Sus textos de pantalla son los anteriores.
- **Desarrollo:** `:8480` con la imagen `sha256:7beb7974…`; 452 archivos y `alerts/default.yaml` iguales a `7e8cc25`. Entre dos
  sondeos (05:58:57 y 06:03:41 UTC), web y API: «Sano», SNMP «esperando el próximo sondeo», 1 ítem, SSH/Telnet 0; próximo vencimiento
  previsto 06:02:18 (leído 06:02:19) y luego 06:07:18. #382 y #383 sin diferencias. Usuario temporal borrado.
- **No probado:** el texto nuevo de un incidente en desarrollo (no se detuvo su poller; lo cubren las pruebas); ntfy real (dev no lo tiene
  configurado); carril CLI y varios recolectores en la demostración. La lista de nodos y el chequeo alternativo: ver ADR-093, punto 5.
- **Evidencia** `dist/proofs/health-stall/`. **Retorno** sin migrar: imagen `zt-nms:dev-dfde98d`.

## Asistente: buscador de equipos y respuesta explicada, en desarrollo y en revisión (2026-12-01, `dfde98d`)

Vigente; sustituye a la sección siguiente. Autorizado solo para desarrollo, sin empaquetar.

- **Cambios (ADR-092):** buscador de equipos por nombre parcial o IP; pregunta a la vista al entrar; la consulta detallada sale de la
  pantalla (queda en `/m/ai/assistant/detalle`, sin enlace); «Cómo se obtuvo esta respuesta». Sin migración ni cambio en la
  recuperación, que es **textual**: [RECUPERACION-RAG](RECUPERACION-RAG.md).
- **Suite: PASS**, `make test` código 0: **1479 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas** (29 min 51 s), sobre el árbol
  guardado en `dfde98d`. Evidencia `dist/proofs/dev-asistente/` (`make-test.log` `1d6fad53…`).
- **Desarrollo** (`make up`): imagen `sha256:a3ef5f36…` en api, worker, poller y trapd; 451 archivos iguales a `dfde98d`;
  `/health/ready` HTTP 200. #380–#383 no se tocaron: #382 y #383 sin diferencias frente a la referencia, antes y después.
- **Chromium en `:8480`** (1440 y 390), `tests/browser/assistant_flow.py` con «Reglas» y con **Ollama real** `llama3.1:8b`: 234
  comprobaciones, 0 fallos. #381 (sin guía) responde con reglas aunque se elija modelo: no hay pasos que ordenar. En #383 el modelo
  propuso otro orden y el servidor conservó el de la guía. Antes, el mismo recorrido con **modelo simulado** en una API local.
  «Analizar con IA» no se probó en `:8480`. Usuario temporal `revision-tmp`, borrado.
- **Pendiente:** validar la recuperación con documentación real antes del grafo visual; limitaciones en el documento (corte de 20
  páginas antes de la aplicabilidad, «sin confirmar» detrás de «otro modelo», preguntas de equipo o red sin filtrar por equipo).
- **Retorno** sin migrar: imagen `zt-nms:dev-cb6ba89`.

## Desarrollo actualizado a `cb6ba89`, en revisión del usuario (2026-11-30)

Autorizado solo para desarrollo. Sustituye al «desarrollo sigue en `2bd9823`» de las secciones siguientes.

- **Actualizado** con `make up` desde `dde9eab` (sobre `cb6ba89` solo cambia documentación). La suite no se repitió: vale la registrada
  abajo sobre `cb6ba89` (1477 pasadas, 0 fallidas). Sin migración (esquema 0038), versión, bundle ni despliegue. Demo sin cambios.
- **Revisión en `:8480`:** `zt-api`, `zt-worker`, `zt-poller` y `zt-trapd` con la imagen `sha256:d369e9cd…`, `healthy`; sus 448 archivos
  `.py`, `.html`, `.js` y `.css` coinciden con `cb6ba89`. `/health/ready` HTTP 200, base y migraciones `ok`. Sin errores en sus
  registros en los primeros minutos.
- **#382 y #383 sin diferencias** antes, después de actualizar y después de Chromium: filas de alarma, 2 eventos de alarma, regla de
  traps con sus 4 coincidencias y 4 eventos, ítem 36361 y su monitoreo (sin muestras retenidas en `sample`).
- **Chromium (1440 y 390):** asistente (#382, #383), anomalías (red e internas), turno (12 h y 7 días), documentos y página citada:
  HTTP 200, sin desbordamiento ni errores de consola. Funcionan «Volver a la alerta #383» y el botón desde la alarma. Ninguna petición
  distinta de GET tras iniciar sesión: **no se hicieron preguntas ni se llamó al modelo**. Usuario temporal `revision-tmp`, ya borrado.
- **Observado en desarrollo:**
  - El motor del chat viene en «Con modelo (ollama:llama3.1:8b)» (`.env`: `ollama-general`); para respuestas sin modelo hay que
    elegir «Reglas (sin modelo)». Las respuestas con modelo real siguen sin evaluar.
  - Solo hay una serie de red activa (tiempo en servicio de `zt-atn-sim`, ítem 36363): los casos sintéticos con y sin historia se
    sembraron en la copia aislada, no aquí. En esa serie, que solo crece, el aislamiento «ve desviación» y los otros dos no.
- **Evidencia** `dist/proofs/dev-cb6ba89/` (`antes.json`, `despues*.json`, `referencia.sql`, hashes, `health.txt`, `capturas/`).
- **Retorno** sin migrar: imagen `zt-nms:dev-2bd9823` (`sha256:9ee8192a…`).
- Fuera de esta ronda: empaquetado, autodiagnóstico y consola SAFE.

## Ronda de turno de operación: suite en verde sobre `cb6ba89`, desarrollo sin actualizar (2026-11-30)

Sustituye al resultado de la sección siguiente.

- **`cb6ba89`** solo cambia una aserción de `tests/integration/test_web_home_failures.py` (espera «Equipo <nombre>»). Ningún archivo del
  producto cambió desde `30f9de9`.
- **Archivo completo:** 14 de 14, incluidas las comprobaciones que antes no se ejecutaron (interfaz, ruta OSPF, 404/422/403 y auditoría).
  Evidencia `dist/proofs/test-home-failures/`.
- **Suite: PASS**, `make test` código 0 (16:06:31Z → 16:36:12Z, 29 min 36 s): **1477 pasadas, 0 fallidas, 7 omitidas, 7
  deseleccionadas**. Evidencia `dist/proofs/suite-cb6ba89/` (`make-test.log` `fd03c0c2…`, `junit.xml` `00923ec8…`).
- **Desarrollo sigue en `2bd9823`**: actualizarlo, comparar #382 y #383 y comprobar las cuatro pantallas en `:8480` espera autorización.
  Sin empaquetar.

## Ronda de turno de operación (2026-11-30, `30f9de9`) — suite con 1 fallo, desarrollo sin actualizar

Detalle de la ronda: [RONDA-OPERADOR](RONDA-OPERADOR.md). Commits `8887522` (producto) y `30f9de9` (recorridos).

- **Suite: FALLA**, `make test` código 2, sobre `30f9de9c471e…` (07:39:31Z → 08:09:40Z, 30 min 4 s): **1476 pasadas, 1 fallida**, 7
  omitidas, 7 deseleccionadas. La corrida terminó completa; no se repitió. Evidencia `dist/proofs/suite-30f9de9/` (`make-test.log`
  `cdae81db…`, `junit.xml` `08f90b63…`, `commit`, `inicio`, `fin`, `exit-code`).
- **Primera y única fallida:** `tests/integration/test_web_home_failures.py::test_chat_scope_asks_only_for_what_is_missing_and_cites`,
  línea 323: `assert 'equipo' in 'Equipo tw-ai-hfa'`.
- **Causa:** `8887522` cambió el rótulo del alcance de «Toda la red · equipo X» a «Equipo X»; la prueba busca «equipo» en minúscula. El
  cambio se hizo después de la última corrida de las pruebas web (380 pasadas) y no se repitieron. **Las comprobaciones de las líneas
  324 a 334 y la de auditoría posterior no llegaron a ejecutarse** (interfaz, ruta OSPF, errores 404/422/403). Sin corregir.
- **Desarrollo sigue en `2bd9823`** (imagen `sha256:9ee8192a…`, `/health/ready` ok). No se actualizó, ni se compararon #382 y #383, ni se
  comprobaron las cuatro pantallas en `:8480`. Demo sin cambios.
- Siguen en marcha los contenedores temporales `zt-test-web-{api,llm,browser}` y la base copia `ztnms_iso_web`.
- Pendiente de otra instrucción: corregir la prueba, autodiagnóstico, consola SAFE y empaquetado.

## Prueba del poller corregida, suite en verde y desarrollo en `2bd9823` (2026-11-30)

Desarrollo sigue en este estado; la sección anterior es posterior.

- **Commit `2bd9823`:** solo cambia `tests/integration/test_poller.py`. `test_counter_wrap_reset_and_reboot_over_polls` fija el reloj con el
  que se calcula la tasa y compara valores exactos (250 y 300 octetos/s), sin esperas ni márgenes. Conserva desbordamiento, reinicio del
  contador y reinicio del equipo.
- **Archivos del producto:** `2bd9823` no cambia ninguno. Desde la imagen anterior de desarrollo (`82bbc27`) cambian 7, todos de G1 a G4:
  `ai/brief.py`, `ai/diagnosis.py`, `alerting/{condition,evaluator,holding,trap_engine,trapd}.py`. Sin migración, dependencias ni
  despliegue.
- **Prueba focal:** 30 de 30; pasa con un equipo simulado 1,5 s más lento; `test_poller.py` 12 de 12. Con defectos temporales en
  `interpret.py` (restaurados) falla ante desbordamiento mal sumado, reinicio del equipo ignorado y reinicio del contador que guarda un
  valor. Tratar el descenso de 64 bits como vuelta no la hace fallar: el tope `MAX_RATE` descarta igual ese valor. Evidencia
  `dist/proofs/suite-poller-focal/`.
- **Suite: PASS**, `make test` código 0: **1463 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas** (29 min 9 s). Evidencia
  `dist/proofs/suite-2bd9823/` (`make-test.log` `25487e81…`, `junit.xml` `bdc17cee…`).
- **Desarrollo actualizado** (`make up`, imagen `sha256:9ee8192a…`, antes `e8a9e912…`). `/health/ready` HTTP 200, base y migraciones `ok`
  (esquema 0038). Los 429 `.py`/`.html` de api, worker, poller y trapd coinciden con el árbol. Sin errores en sus registros tras arrancar
  (unos dos minutos observados).
- **#382 idéntica antes y después** e igual a la referencia anterior (`10c6d970…`: fila de la alerta, número de eventos y sus dos ítems).
  Abiertas #380 a #383 sin cambios. Demo sin cambios. Evidencia `dist/proofs/dev-2bd9823/`.
- **Abiertos:** G5 a G8, E, F y 8 a 10. G1 a G4 sin revisión de Antigravity; el recorrido `scripts/test_alarm_cycle.sh` no se repitió.
  Cambios de comportamiento de G1 por aceptar. Datos sintéticos; nada probado con equipos reales. **No empaquetar sin autorización.**

## Corrección de G1 a G4 (2026-11-30, `f013dae`) — solo en el repositorio, suite con 1 fallo

Commits: `11e31e5` (G1), `04e5e93` (G2 y G4), `f013dae` (G3). Sin migración, versión, bundle ni despliegue. Detalle, cambios de
comportamiento y límites: [REVISION-ADR-091](REVISION-ADR-091.md).

- **Suite: FALLA** (`make test` código 2): 1462 pasadas, 1 fallida, 7 omitidas, 7 deseleccionadas. La fallida es
  `test_counter_wrap_reset_and_reboot_over_polls`, dependiente de tiempos y ajena a estos cambios (falla 3 de 15 veces aislada).
  Evidencia `dist/proofs/suite-f013dae/`.
- **Desarrollo sigue en `82bbc27`.** Demo sin cambios. **No empaquetar sin autorización.**
- **Abiertos:** G5 a G8, E, F y 8 a 10. G1 a G4 sin revisión de Antigravity.

## Corrección de A a D de la revisión de ADR-091 (2026-11-30, `82bbc27`) — en desarrollo, para revisión

Commits: `2c470e5` (B, interbloqueo), `c1276ca` (A, linkDown anterior al catálogo), `1ac8b26` (C, alarmas antiguas), `50fef9c` (D, texto
sin reglas), `82bbc27` (prueba del interbloqueo). Sin migración, versión, bundle ni despliegue. Demo sin cambios. Detalle:
[REVISION-ADR-091](REVISION-ADR-091.md).

| Corrida de la suite completa | Commit | Resultado |
|---|---|---|
| 2026-11-29 06:28 | `50fef9c` | **Falló:** 1448 pasadas, 1 fallida (`a_batch_in_the_opposite_order…`: suponía que el evaluador llegaba en 0,5 s) |
| 2026-11-29 07:31 | `82bbc27` | **Incompleta:** el registro se corta a las 07:34:16 (fin de la sesión), sin resumen ni código; sin fallos hasta ahí. `suite-82bbc27-interrumpida/` |
| 2026-11-29 23:58 → 00:27 | `82bbc27` | **PASS**, `make test` código 0: **1449 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas** (29 min 11 s). `suite-82bbc27-repeticion/` (`make-test.log` `c16aae11…`, `junit.xml` `a99561fd…`) |

- La corrida interrumpida dejó el contenedor temporal `zt-lab-bulk`; se guardaron sus datos y se eliminó antes de repetir.
- **Prueba corregida:** espera, con tope de 20 s, a que PostgreSQL muestre otro proceso bloqueado por el receptor; no cambia alertas
  ajenas y cuenta los traps guardados por puerto. Antes del commit se comprobó que pasa con el evaluador retrasado 1 y 5 s, que falla si
  no espera el bloqueo y que con el producto anterior a B da `deadlock detected`.
- **Recorrido aislado** sobre `50fef9c` (36 comprobaciones, 0 fallos) sigue válido: después solo cambiaron pruebas y documentación. No
  fuerza el cruce receptor/evaluador.
- **Desarrollo actualizado** con `82bbc27` (`make up`, imagen `sha256:e8a9e912…`, antes `a5e19ce5…`; los 429 `.py`/`.html` del contenedor
  coinciden con el árbol). `/health/ready` 200, base y migraciones `ok` (esquema 0038). **#382 idéntica** a la referencia
  (`dist/proofs/dev-82bbc27/382.referencia`); abiertas #380–#383 sin cambios; sin errores en api, worker, poller y trapd.
- **Cambios de comportamiento a aceptar:** una alarma numérica anterior a ADR-091 que cambió de regla se cierra como «no consta el
  criterio»; un linkDown abierto sin conocer la interfaz solo lo cierra el linkUp (aviso) o una persona.
- **Abiertos:** E y F de esta revisión; 8 a 10 de la anterior. **A–D sin revisión de Antigravity.** Datos sintéticos; nada probado con
  equipos reales.

## Corrección de los hallazgos 1 a 7 de la revisión (2026-11-29, ADR-091) — en desarrollo, para revisión

Commits: `d2ff9e4` (motivo de cierre), `4fd9667` (linkDown), `389019d` (óptica), `56b18c3` (ajuste del recorrido), `54b580b`
(prueba). Sin migración, versión, bundle ni despliegue. Demo sin cambios. Desarrollo actualizado (`make up`). Estado por hallazgo:
[REVISION-ADR-090](REVISION-ADR-090.md).

- **Recorrido aislado** (`scripts/test_alarm_cycle.sh` sobre `56b18c3`; el producto no cambió después): 36 comprobaciones, **0 fallos**,
  sin errores en los registros. Evidencia local `dist/proofs/alarm-cycle-091/`.
- **Ejemplo 1, cierre por configuración:** RX en −24,3 dBm, se relajan sus límites y se cierra como «Cierre por configuración»
  ([resumen](capturas/ciclo-alarmas-091/13-cierre-configuracion.png), [ficha](capturas/ciclo-alarmas-091/13-cierre-configuracion-ficha.png),
  [actividad](capturas/ciclo-alarmas-091/13-cierre-configuracion-actividad.png)). La regla relajada la inserta el guion en la base
  aislada, no el formulario web.
- **Ejemplo 2, recuperación confirmada y segunda caída** (11,6 s entre traps):
  [primera, recuperada](capturas/ciclo-alarmas-091/8-primera-caida.png), [segunda, abierta](capturas/ciclo-alarmas-091/9-segunda-caida.png),
  [actividad](capturas/ciclo-alarmas-091/9-segunda-caida-actividad.png). El poller abre además su propia «Interfaz caída» del mismo
  puerto (la exclusión entre ambas solo se mira al llegar el trap).
- **Suite completa:** sobre `6f995c3`, **1 fallida** y 1422 pasadas: `test_recent_activity_names_each_thing_by_its_stored_type`
  esperaba el rótulo del hallazgo 2 (no se había corrido en las focales); corregida la prueba. Sobre `54b580b`: **PASS**, código 0,
  **1438 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas** (28 min 44 s). Evidencia local `dist/proofs/suite-54b580b/`
  (`make-test.log` `aef48b70…`, `junit.xml` `51ec9022…`) y `suite-6f995c3/` (la fallida).
- **#382:** idéntica a la foto previa (fila, 0 eventos, ítems). Las abiertas de dev (#380 a #383) sin cambios.
- **Cambios de comportamiento a aceptar:** sin ninguna regla vigente la alarma ahora **se cierra** como cambio de configuración (antes
  quedaba abierta); los cierres antiguos «volvió a su rango normal» se muestran como «Cierre automático», sin afirmar recuperación;
  `last_at` y las muestras se fechan al iniciar la consulta.
- **Límites:** un cambio de reglas que deja otras vigentes espera una lectura válida para cerrar; las alarmas abiertas antes de este
  cambio pueden cerrarse como «no consta el criterio»; la identidad del puerto es la del catálogo (un ifIndex reasignado que el
  discovery no vio no se detecta); «Última lectura» y la ficha siguen con punto decimal. Datos sintéticos; nada probado con equipos
  reales. Hallazgos 8 a 10 abiertos. Sin revisión de Antigravity de esta corrección.

## Ciclo de las alarmas: apertura, reevaluación y recuperación (2026-11-28, ADR-090) — en desarrollo, para revisión

Posterior a `v0.18.0`; commit `9caf10a`, sin migración, versión, bundle ni despliegue. Demo sin cambios. Desarrollo actualizado
(`make up`).

### Por qué la #382 sigue abierta (comprobado en solo lectura sobre la base de dev)

| Hora UTC | Qué consta |
|---|---|
| 11-27 16:01:40 | Se crean sitio, nodo 866 (sin credencial) e ítems 36361 (RX) y 36362 (TX), **desactivados desde su creación** (evento `node_added`). |
| 11-27 13:01:40 | Hora **escrita** en `last_at` (RX −24,3 dBm) por el fixture: «ahora − 3 h». No fue una lectura: `last_polled_at` vacío y 0 filas en `sample` y `sample_status`. |
| 11-27 12:01:40 | Hora **escrita** en `opened_at` («ahora − 4 h»). La alarma la insertó `lab/diag/synthetic_optics.py` directo en `alert`. |

- **La creó el fixture, no el evaluador:** clave `synthetic:optic:rx` (la del evaluador sería `item:36361:optic.rx_power`), `detail`
  vacío y **ningún** registro en `alert_event`.
- **Nunca se evaluó para recuperación**, tampoco la RX de −24,3: el evaluador solo recorre ítems activados y solo cierra por «ya no se
  monitorea» claves `item:…`. El nodo figura `unmonitored`. No hay ninguna decisión registrada sobre ella (el evaluador solo anota
  cambios: apertura, severidad, cierre; las pasadas sin cambio no dejan rastro).
- Si la hubiera evaluado, −24,3 **no** la cerraba: `default:optic-rx-low` abre bajo −20 y cierra con −19 o más; el ítem no tiene límites
  del transceptor, ni hay perfil ni reglas del operador.
- **No consta** quién ni cuándo ejecutó el fixture más allá de `created_at`.
- Se conserva sin cambios (comparada antes y después de actualizar dev). Para quitarla: `synthetic_optics.py remove` (no ejecutado).

### Familias que existen

| Familia (origen) | La abre | La reevalúa | La cierra sola | Puede quedar abierta |
|---|---|---|---|---|
| Métrica por regla (`item:…`) | lectura que cruza el límite (con duración mínima: dos lecturas) | cada lectura nueva y reciente | lectura pasada el límite de recuperación; ítem que deja de monitorearse (no es recuperación) | sin lecturas válidas; sin ninguna regla vigente |
| Nodo sin respuesta (`node:…:status`) | 2 consultas sin respuesta | cada pasada, sobre el estado del nodo | última consulta **respondida** tras la apertura | nodo sin monitorear; consultas rechazadas o erróneas |
| Trap linkDown (`trap:…:link:…`) | trap linkDown | trap linkUp; lectura del puerto | linkUp, o lectura «up» posterior al último linkDown | puerto no monitoreado y linkUp perdido |
| Regla de trap del operador (`traprule:…`) | recepciones que cumplen la regla | cada trap vigilado | trap de recuperación con los mismos campos | regla sin recuperación, desactivada o borrada; trap perdido |
| Loop L2 (`trap:loop:…`) | señales correlacionadas | traps y reloj de `zt-trapd` | recuperación o 2 × 120 s de silencio | «insuficiente» tras perder traps o reiniciar el receptor |
| Clave SSH cambiada (`system`) | clave distinta en la conexión | aprobación | un administrador acepta la clave | hasta entonces |
| Atraso del poller (`system.poller.lag`) | ítem interno, como una métrica | como una métrica | como una métrica | como una métrica |

Cualquiera se puede cerrar a mano; borrar un nodo borra sus alarmas. Una alarma que el evaluador no abrió (como la #382) no se revisa.

### Defectos reproducidos (5 pruebas fallaron antes de corregir) y corregidos

1. «Nodo sin respuesta» se cerraba como «volvió a su rango normal» con una consulta rechazada o errónea.
2. La banda de recuperación de «Rx alta» mantenía abierta una «Rx baja» ya recuperada.
3. Una duración mínima se cumplía con una sola lectura.
4. Un hueco sin lecturas contaba como duración de la infracción.
5. La alarma de linkDown seguía abierta con el puerto leído arriba.

Al recorrer la ruta real aparecieron dos de texto, corregidos: con la alarma crítica decía «cierra con −22» (cierra con −19) y, tras
bajar de severidad, «por qué se abrió» mezclaba la regla actual con los umbrales de la de apertura.

### Evidencia

- **Recorrido aislado** `scripts/test_alarm_cycle.sh` (agente SNMP simulado, discovery, poller, evaluador, trapd y web reales; base
  propia, borrada al terminar): **0 fallos**. Una óptica abre (dos lecturas), empeora, mejora, queda sobre −20 sin cumplir −19, se queda
  sin muestras (sigue abierta; la del nodo abre y se cierra sola al responder) y **se cierra sola** con −18 dBm
  ([captura](capturas/ciclo-alarmas/7-se-recupera.png)); además trap cerrado por lectura e ítem desactivado. Textos literales en
  [`recorrido.json`](capturas/ciclo-alarmas/recorrido.json). Las reglas fueron los límites del transceptor simulado (−20/−23).
  La primera corrida dio 1 fallo (una expectativa del recorrido que no admitía la bajada de severidad).
- **`make test` sobre `9caf10a`: PASS**, código 0; **1410 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas** (28 min 57 s); las 6 de
  `test_ntfy.py` pasaron. Evidencia local: `dist/proofs/suite-9caf10a/` (`make-test.log` `2c1e9294…`, `junit.xml` `00a85c71…`).

### Límites y pendientes de decisión

- El título de una alarma no cambia cuando pasa a sostenerla otra regla (sigue diciendo «alarm-low»).
- Un fallo de acceso SNMP (credencial rechazada) **no abre** «Nodo sin respuesta»: solo el silencio repetido. Sin cambios.
- **Corregido en la revisión (era falso):** una alarma cuya regla se desactiva o cambia **sí puede cerrarse como recuperada** si quedan
  reglas del otro sentido o valores por defecto más holgados; solo queda abierta si no queda ninguna ([REVISION-ADR-090](REVISION-ADR-090.md), nº 1).
- Las esperas de duración mínima viven en memoria: un reinicio del worker las reinicia.
- Cierres de nodo anteriores a este cambio pueden haber sido falsos; el historial no permite distinguirlos.
- Datos sintéticos; nada probado con equipos reales.
- **Revisión de Antigravity hecha (2026-11-28):** diez hallazgos, cuatro altos, **sin corregir** ([REVISION-ADR-090](REVISION-ADR-090.md)).

## «Analizar con IA» desde Inicio (2026-11-28, ADR-089) — en desarrollo, para revisión

Posterior a `v0.18.0`; sin versión, bundle ni despliegue. Demo sin cambios. Sin migración.

- **Defecto corregido (introducido en ADR-088):** en la #381 el resumen decía «lo más reciente que consta es de hace 6 s»: era la hora del
  evaluador de alarmas, no una lectura del equipo.
- **Capturas** en `capturas/analisis-ia/`: [en `:8480`](capturas/analisis-ia/dev-381.png) (texto en
  [`dev-381.txt`](capturas/analisis-ia/dev-381.txt)), [fallo y reintento](capturas/analisis-ia/2-fallo-381.png),
  [progreso](capturas/analisis-ia/3-progreso-381.png), [#383](capturas/analisis-ia/5-analisis-383.png),
  [sin modelo](capturas/analisis-ia/7-sin-modelo-381.png), [móvil](capturas/analisis-ia/6-movil-381.png).
- **Recorrido** `tests/browser/analyze_flow.py` (copia aislada de la web sobre la base de dev, con un relé `zt-test-*` hacia Ollama que
  cuenta y corta llamadas): 0 fallos. Llamadas efectivas: elegir fila 0; analizar con el modelo caído 0 (1 rechazada); reintento 1;
  refresco, recarga y misma fila 0; «¿qué reviso primero?» sin guía 0; repregunta libre 1; elegir #383 0; analizar #383 1; «¿qué reviso
  primero?» con guía 1; volver a #381 0; análisis en móvil 1. Sin modelo configurado: no hay botón ni llamadas.
- **`make test`:** 1397 pasadas, **2 fallidas**, 7 omitidas. Las dos (`test_ntfy.py`) fallaron porque una prueba nueva dejaba abierta
  una alarma de nodo en `ztnms_test`; se corrigió la limpieza, se borró esa fila y `test_alarm_diagnosis`, `test_ntfy`,
  `test_alarm_brief` y `test_alarm_analysis` pasan juntas (36). Esa corrida fue anterior al commit.
- **`make test` completo sobre `33d6f6b` (2026-11-28, 07:32:35–08:01:05 UTC): PASS**, código de salida 0; **1399 pasadas, 0 fallidas,
  7 omitidas, 7 deseleccionadas**, 1 aviso (28 min 25 s). Las 6 pruebas de `test_ntfy.py` pasaron, incluidas las dos que habían
  fallado. Árbol sin cambios al empezar y al terminar. Evidencia local (fuera de git): `dist/proofs/suite-33d6f6b/make-test.log`
  (SHA-256 `544869a2…`) y `junit.xml` (`b6fca47f…`). Omitidas: 4 de la API de Anthropic en vivo (sin clave), 1 sin nodo interno,
  volumen de 10.000 filas y grabaciones reales.
- **Falta guía** de «Nodo sin respuesta» en dev: el análisis lo dice y no propone pasos. La cita con guía está probada con una sintética en
  la base de pruebas.
- **Límite observado:** `llama3.1:8b` redacta dudas poco útiles («si el equipo responde a traps»); en una prueba intermedia pasó una frase
  sin sentido. La verificación no lo cubre todo. Datos sintéticos; nada probado contra equipos reales.

## «Preguntar a la IA» responde en el mismo clic (2026-11-28, ADR-088) — en desarrollo, para revisión visual

Posterior a `v0.18.0`; sin versión, bundle ni despliegue. Demo sin cambios. Sin migración.

- **Antes:** el clic seleccionaba la alarma y enfocaba la caja; el chat quedaba vacío ([captura](capturas/inicio-preguntar/antes-383.png)).
- **Ahora:** aparece «¿Qué pasó?» con datos guardados, sin modelo ([#383](capturas/inicio-preguntar/clic-383.png),
  [#380](capturas/inicio-preguntar/clic-380.png), [#382](capturas/inicio-preguntar/clic-382.png),
  [móvil](capturas/inicio-preguntar/movil-383.png)); respuestas literales en
  [`respuestas.json`](capturas/inicio-preguntar/respuestas.json). Código: `modules/ai/brief.py`.
- **Recorrido** `tests/browser/ask_flow.py` en `:8480`: 0 fallos (tres alarmas, refresco de 30 s, recarga, misma fila, vuelta a cada
  fila, «¿qué reviso primero?» con `llama3.1:8b` y cita abierta, móvil).
- **Modelo apagado:** probado en `tests/integration/test_alarm_brief.py` con un motor que falla si se usa; no se apagó `ollama-general`.
- **`make test`:** 1375 pasadas, **1 fallida**, 7 omitidas. La fallida,
  `test_poller.py::test_counter_wrap_reset_and_reboot_over_polls`, es intermitente (aislada: 2 de 9 fallos): exige una tasa > 1900 y
  midió ≈1807, o sea ≈1,11 s entre lecturas en vez de ≈1,05. Ni el poller ni esa prueba cambian aquí; **sin corregir**. Una corrida
  anterior falló en `test_trap_rules_web.py` por un error de las pruebas nuevas (dos limpiezas en un archivo dejaban traps
  huérfanos en `ztnms_test`): corregido y las 33 filas de prueba borradas.
- **Límites:** #380 y #382 no guardaron su umbral y la respuesta lo dice. Datos, MIB y guías sintéticos. `web_round_flow.py` se ajustó
  al filtrado por alarma y **no se volvió a ejecutar** (necesita un escenario con una alerta reconocida).

## Primer sitio de la POC (2026-11-28) — preparado, sin autorización de instalar

- El usuario dio por cerrada la certificación de `v0.18.0`. Procedimiento, decisión de camino, validación con un equipo, traps y puntos
  de retorno: [`POC-SITIO-1.md`](POC-SITIO-1.md).
- **No consta el servidor de la POC, ni su versión ni su esquema.** Sin eso no se decide entre instalación limpia, actualización desde
  0.17.0 o ensayo previo.
- **Hallazgo:** el `.sha256` de los bundles nombra `dist/…`, así que `sha256sum -c` (como dice `INSTALL.md` §2) falla en el servidor;
  en `POC-SITIO-1.md` §3 hay una verificación que funciona. Sin corregir: cambiarlo pide un bundle nuevo.

## v0.18.0 certificada (2026-11-28) — candidato para revisión, sin desplegar

- **Versión 0.18.0, tag `v0.18.0`** sobre `4549364293b616f5e2cf8e1e0e166ffce232e9c2`. Producto igual a `736ba13` salvo el número de
  versión (los otros commits son pruebas y la nota de `INSTALL.md`). **`v0.17.0` se conserva como referencia de retorno.**
- **Bundle** `dist/zt-nms-0.18.0-offline.tar.gz` (1 102 162 222 bytes), **SHA-256**
  `b97e8a66d2d31a224cafe4a12534a5ab9e0ae4c090717a407a313631b6adfe76`; `MANIFEST.json`: commit `4549364293b6…`; **imagen**
  `sha256:60bdae22b657dc170bd0cf96e931f88872f411fdd20c32089377b6ddad598da2` (etiqueta de revisión = el commit); `SHA256SUMS` interno OK.
  El mismo tar se usó en todas las pruebas de instalación (SHA verificado al empezar y al terminar).
- **Resultados** (ninguna prueba falló en esta certificación):
  | Prueba | Sobre | Resultado |
  |---|---|---|
  | `make lint` y `make test` completo | commit `4549364` | en verde: 1374 pasadas, 7 omitidas, 7 `e2e` excluidas, 28 min 03 s |
  | Instalación limpia, respaldo programado y restauración en servidor borrado (`e2e` `fresh` y `restored`, incluye OCR) | bundle `b97e8a66…` | PASS |
  | Actualización desde 0.17.0 (`765280f7…`; `e2e` `seed` y `after_upgrade`) | bundle `b97e8a66…` | PASS: respaldo previo, datos y credenciales conservados, resumen al ingresar `False` antes y después |
  | Retorno a 0.17.0 (instalador de 0.17.0) | servidor actualizado con `b97e8a66…` | sano, imagen `sha256:e65b5004…`, mismos conteos (4 usuarios, 2 SNMP, 1 CLI, 2 nodos, 1 documento, 26 de auditoría, esquema 0038), credenciales descifran en api, worker, poller y trapd |
  | `--https-proxy` (`e2e` `https_proxy`) | bundle `b97e8a66…` | PASS: solo loopback, cookie `Secure` |
  | `--web-bind` (`e2e` `web_bind`) | bundle `b97e8a66…` | PASS: solo esa dirección, cookie sin `Secure` |
  | Caso MAC flapping desde Inicio en instalación nueva (`tuning_flow.py`: `raw`, `mib`, `create`, `guide`, `below`, `opened`, `alarm`, `rest`, `chat`) | bundle `b97e8a66…`, Ollama `llama3.1:8b` | 0 fallos en las nueve fases |
- **Cómo fue el caso:** traps SINTÉTICOS por **UDP real** al `zt-trapd` instalado desde un contenedor temporal registrado como nodo
  (5 recibidos, 5 aceptados, 0 rechazados). El mismo trap guardado se vio sin definición y, tras subir la MIB por la web (compilada por
  `zt-worker`), explicado. Regla creada desde ese trap (3 en 5 min por equipo, VLAN y MAC): dos recepciones sin alarma, la tercera la
  abre, la cuarta la actualiza. Guía subida por la web e indexada por `zt-worker`. «¿Qué reviso primero?» y «¿y las demás?» conservan la
  alarma y muestran las cuatro comprobaciones; cada cita abre su frase. El modelo propuso otro orden y se conservó el de la guía.
  Ollama se alcanzó con un reenvío temporal de un solo puerto; el servidor de prueba no tiene internet. Sin errores en los registros de
  api, worker, poller y trapd. Capturas: `docs/capturas/v0.18.0/`.
- **Evidencia local** (fuera de git): `dist/proofs/v0.18.0/` (registros de cada prueba, manifiesto, guiones y capturas).
- **Sin probar:** equipos, MIB, traps y guías reales; actualización directa desde 0.16.0 o anteriores; `--web-bind`/proxy sobre una
  actualización. Instalar en la POC espera autorización.

## Verificación de `ba22308` (2026-11-27/28) — antes de empaquetar o desplegar, para revisión

- **Commit probado:** `ba22308b7986871f5ba2ff8ba6627c0d97e57c62`. `make test` completo: **1374 pasadas, 7 omitidas, 7 `e2e`
  excluidas, código 0**, 28 min 17 s (omitidas, entre ellas: 10.000 filas de importación y recorridos reales sin datos).
- **Chromium en entorno aislado:** copia de la base de dev (`ztnms_iso_walks`) con una instancia web temporal sin puertos publicados;
  los 446 archivos de `src/ztnms` del commit coinciden con los instalados; Ollama `llama3.1:8b`; datos SINTÉTICOS.
  | Recorrido | Sobre | Resultado |
  |---|---|---|
  | `diagnosis_flow.py with` (óptica re-sembrada, alarma #384 de la copia; escritorio y móvil) | `ba22308` | 0 fallos |
  | `diagnosis_flow.py without` | `ba22308` | 0 fallos |
  | `tuning_flow.py guide` | `ba22308` | **1 fallo** la primera vez (entorno, abajo); 0 al repetir |
  | `tuning_flow.py rule`, `below`, `alarm`, `chat`, `noguide` (VLAN 320, alarma #385 de la copia) | `ba22308` | 0 fallos cada uno |
  | `tuning_flow.py rest` (fase nueva: «¿qué reviso primero?» → «¿y las demás?», modelo y reglas; misma alarma, 4 comprobaciones, 4 citas abiertas) | `4631e5c` (solo cambia la prueba; producto = `ba22308`) | 0 fallos |
- **Primer fallo:** `tuning_flow.py guide`, «synthetic guide uploaded by the web and extracted». **Datos/entorno de prueba, no
  producto ni selector:** la instancia aislada no tiene `zt-worker`, así que el documento quedó `pending`. Se repitió ejecutando en la
  copia solo la tarea de documentos (`doc_index.drain`). Sin corrección en el repositorio: quien monte una copia necesita esa tarea.
- **Correcciones del producto:** ninguna. `4631e5c` añade la fase `rest` al recorrido.
- **Observación:** la comprobación «the model ordered the checks» de la fase `chat` solo verifica que respondió el modelo; con esta guía
  su orden propuesto se rechaza (ADR-087).
- La copia y la instancia se eliminaron; dev, la demo, `v0.17.0` y su bundle sin cambios. Sin empaquetar ni desplegar.

## «Revisa primero» en el chat (2026-11-27, ADR-087) — en desarrollo, para revisión

- **Lista completa:** todas las comprobaciones recuperadas se muestran con su cita. Ollama solo propone el orden de **todas**; si omite,
  repite o inventa un identificador, mueve un paso antes de su prerrequisito o no hay prioridad que lo justifique, rige el orden de la guía
  y se dice. Cambiar el orden exige que la guía dé prioridad a ese paso («primero», «prioridad»…) y, si la condiciona («si…»), un dato
  guardado que cumpla la condición.
- **Pantalla:** «Revisa primero» (acción, motivo de la guía, fuente y razón del orden), «Ver las otras N comprobaciones» plegado (un toque
  en móvil) y «¿y las demás?» las abre con la misma alarma. Sin guía aplicable queda la evidencia y se dice qué orientación falta.
- **#383:** las cuatro comprobaciones, incluidas spanning tree y broadcast. El modelo propuso otro orden y **se rechazó** porque la guía
  no da prioridades. Respuesta literal: `docs/capturas/tuning/revisa-primero.md`; captura: `revisa-primero.png`.
- **Probado:** `make lint`; focales `test_check_priority.py`, `test_diagnosis.py`, `test_zero_template.py` (unitarias) y
  `test_alarm_diagnosis.py`, `test_trap_meaning.py`, `test_alarm_chat.py` (base `ztnms_test`); Chromium
  `tests/browser/priority_flow.py` sobre una **copia aislada** de la base de dev (0 fallos con guía y sin guía, escritorio y móvil);
  en :8480, comprobación de solo lectura de #383 con reglas y modelo.
- `test_trap_rules_web.py` y `test_ai_assistant.py` sobre `0cc4d8a` (base `ztnms_test`, autorizadas por el usuario): **17 pasadas**.
- **No ejecutado:** `make test` completo; `diagnosis_flow.py` y `tuning_flow.py` con sus selectores actualizados.
- **Límites:** los prerrequisitos y prioridades se reconocen por la redacción («antes de continuar», «primero», «esos…», «paso 2»); una
  guía que los exprese de otra forma no se detecta. La explicación del modelo solo aparece cuando hay prioridad justificada: con la guía
  de #383 no aparece. Como mucho 20 comprobaciones de 4 páginas; si hay más, se avisa.

## Preparación del tuning de la POC (2026-11-27, ADR-086) — en desarrollo, SIN versión ni despliegue

**Decisión:** **Bloqueado por la entrega, no por un defecto local conocido.** (1) `v0.17.0` no incluye estas correcciones: hace falta
publicar y certificar una versión posterior; (2) instalarla en el servidor de la POC y conectar equipos reales necesita tu autorización.
En laboratorio el recorrido completo funciona.

### Corregido
| Defecto (reproducido en :8480) | Commit |
|---|---|
| Las notificaciones no se resolvían aunque su MIB estuviera cargada (`linkDown` salía como `SNMPv2-MIB::snmpTraps.3`) | `470e57e` |
| El trap se mostraba como `RFC1155-SMI::enterprises.99999.7.0.1`, sin significado; la lista usaba la IP o el sysName y no el nombre del equipo; desde el trap no se podía abrir la regla existente; la alarma no decía qué recepciones la abrieron | `178484f` |
| «¿Por qué se abrió?» no entraba en el diagnóstico; el chat no separaba trap, MIB, regla y documento | `f0e592c`, `dc5d30e` |
| Aviso inexacto en alarmas anteriores | `1cfdade` |

### Causa del nombre y el evento #386
- El #386 es de **SINTETICO-SW-1** (198.18.99.1). No existe ningún «SINTETICO-SW-15» en las bases de desarrollo.
- El receptor guardó bien OID, tipos y valores (`…99999.7.1`=Integer 100, `…7.2`=OctetString `0011223344aa`, `…7.3`=Integer 7). No había
  MIB para `1.3.6.1.4.1.99999.7`, así que el nombre salió del prefijo `enterprises`. Además, el índice de nombres ignoraba las notificaciones.
- Ahora los nombres y significados se calculan **al mostrar**: el registro #386 no se reescribió (su `message` sigue con el nombre antiguo)
  y se ve `ZT-SINTETICO-TRAPS-MIB::sztMacFlapping`.
- **El valor 7** es un número que el emisor sintético envía siempre (`lab/traps/synthetic_fixture.py`). No es un ifIndex ni un nombre de
  interfaz y no se correlaciona con el inventario.

### Referencia reproducible (todo SINTÉTICO)
| Elemento | Valor |
|---|---|
| Nodo | SINTETICO-SW-1, `198.18.99.1`, sitio SINTETICO-traps |
| OID de la notificación | `1.3.6.1.4.1.99999.7.0.1` (recuperación `…7.0.2`) |
| MIB | `lab/traps/ZT-SINTETICO-TRAPS-MIB`, importada por MIBs → Importar (módulo #62 en dev) |
| Regla | #1 «MAC flapping recurrente», activa, crítica; agrupa por equipo + VLAN (`…7.1`) + MAC (`…7.2`) |
| Umbral | **3 recepciones en 5 minutos** (sin cambios; se guardó igual y se reactivó, queda «activada por tmp-tuning») |
| Eventos | VLAN 300 / MAC `00:11:22:33:44:cc`: #389 y #390 sin alarma; #391 abre; #393 actualiza |
| Contados aparte | #395 (VLAN 301) y #396 (SINTETICO-SW-2, VLAN 300): una recepción cada uno, sin alarma |
| Alarma | **#383**, 4 ocurrencias, abierta |
| Guía | «SINTÉTICO — Guía de MAC flapping» (#77), `lab/diag/sintetico-guia-mac-flapping.txt` |
| Capturas | `docs/capturas/tuning/trap-interpretado.png` (el #386) y `alarma-evidencia.png` (#383) |

**Menú:** Monitoreo → Alertas → «Eventos y reglas de traps» → Traps recibidos → «Abrir» → «Abrir la regla»; la alarma está en Inicio
(fila de la tabla) y «Preguntar a la IA» fija el contexto del chat. Documentos: IA / ML → Documentos. MIB: Operación → MIBs.

**Repetir** (otra VLAN para contar desde cero; el fixture alimenta la lógica del receptor dentro de `zt-trapd`, sin enviar UDP):
```bash
docker exec -i zt-trapd python - send --count 2 --vlan 310 --mac 0011223344cc < lab/traps/synthetic_fixture.py
docker exec -i zt-trapd python - send --count 1 --vlan 310 --mac 0011223344cc < lab/traps/synthetic_fixture.py   # abre
```
Recorridos Chromium: `tests/browser/tuning_flow.py` (fases `guide`, `rule`, `below`, `alarm`, `chat`, `noguide`) y
`tests/browser/first_node_flow.py`. Alerta antigua #380 (VLAN 100): sigue abierta y muestra la regla actual como tal.

### Primer sitio: lo comprobado y lo que falta
- **Importar → descubrir → activar → primera muestra** (:8480, 23:39–23:42 UTC, nodo de laboratorio `172.31.10.22`, sitio
  «ENSAYO-tuning», nodo #867, credencial `lab-huawei`): 92 elementos descubiertos, `sys.uptime` activado, primera muestra a las 23:42:19
  (intervalo 300 s). Sin errores en api, worker, poller y trapd. El nodo queda en dev. **No se encontró un defecto en este recorrido.**
- `scripts/test_browser_excel.sh` **no debe ejecutarse sobre una base con configuración que se quiera conservar**: su limpieza borra
  umbrales globales y por rol y la configuración del motor de IA (`tests/integration/webtools.py`). No se ejecutó.
- **Configurar en el servidor del sitio:** `ZTNMS_TRAP_HOST_PORT=162` (de fábrica 1162), un perfil SNMP «para traps», los nodos
  registrados con su IP de origen, importar las MIB del fabricante, motor Ollama si se quiere el modelo, y cargar las guías.
- **Falta evidencia real:** MIB del fabricante (nombres y significado de sus traps), un trap UDP autorizado desde un equipo (v2c), la
  primera muestra de un equipo real, huellas SSH si hay CLI, y guías reales.
- Diferido y sin cambios: traps v1/v3, mantenimiento, canales adicionales y disponibilidad (M7b); PRTG fuera de la POC; Zabbix opcional;
  M11 en pausa; ensayo M16 de 24 h pendiente de ventana.
- **Límites observados:** (el modelo elegía 2 de 4 comprobaciones: **corregido**, ver «Revisa primero» abajo.) Las respuestas repiten
  una línea por cada recepción y son largas. La guía y la MIB son sintéticas.

### Pruebas
- Focales por corrección: `test_trap_meaning.py` (mismo trap antes y después de la MIB, regla desde el trap, 3 en 5 min, chat con y sin guía),
  trap, MIB, alertas y diagnóstico. `make lint` en verde.
- `make test` completo sobre `1cfdade`: **1342 pasadas, 7 omitidas, 7 `e2e` excluidas, código 0**, 28 min 11 s.
- No repetidas: instalación limpia y actualización (no hay versión nueva).

<details><summary>Respuestas literales del chat y sus fuentes</summary>

## ¿Qué pasó?

```text
¿Qué pasó?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué recomienda la documentación
Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»
Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Selección y orden propuestos por llama3.1:8b; el texto es literal del documento y el porqué es el que dé la cita. Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
El resultado de las comprobaciones citadas: zt-nms no las ejecutó ni tocó el equipo.
Abrir el registro de la alerta #383
Referencias (13)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-27 23:37:32 UTC
```

#### ¿Por qué se abrió?

```text
¿Por qué se abrió?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Qué recomienda la documentación
Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»
Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Selección y orden propuestos por llama3.1:8b; el texto es literal del documento y el porqué es el que dé la cita. Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
El resultado de las comprobaciones citadas: zt-nms no las ejecutó ni tocó el equipo.
Abrir el registro de la alerta #383
Referencias (13)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-27 23:37:34 UTC
```

#### ¿Qué reviso primero y por qué?

```text
¿Qué reviso primero y por qué?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué recomienda la documentación
Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»
Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Selección y orden propuestos por llama3.1:8b; el texto es literal del documento y el porqué es el que dé la cita. Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
El resultado de las comprobaciones citadas: zt-nms no las ejecutó ni tocó el equipo.
Abrir el registro de la alerta #383
Referencias (13)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-27 23:37:35 UTC
```

#### Fuentes abiertas desde la tercera respuesta (todas contenían lo dicho)

##### Trap y registro (valores observados)

- Registro de la alerta #383 — `/m/alerting/alert/383`
- Trap recibido — `/m/alerting/traps/event?id=389&at=2026-11-27T23%3A35%3A04.601222%2B00%3A00`
- Trap recibido — `/m/alerting/traps/event?id=390&at=2026-11-27T23%3A35%3A06.769650%2B00%3A00`
- Trap recibido — `/m/alerting/traps/event?id=391&at=2026-11-27T23%3A35%3A15.654455%2B00%3A00`
- Trap recibido — `/m/alerting/traps/event?id=393&at=2026-11-27T23%3A35%3A18.165857%2B00%3A00`

##### MIB (significado)

- ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. — `/m/mibdb/notifications/76`
- sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. — `/m/mibdb/objects/3896`
- sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. — `/m/mibdb/objects/3893`
- sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. — `/m/mibdb/objects/3895`

##### Regla (umbral)

- Abrir la regla «MAC flapping recurrente» — `/m/alerting/trap-rules/1`

##### Documento (procedimiento sugerido)

- Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces. — `/documents/76/pages/1?q=direcciones+or+identifica+or+interfaces+or+direcci%C3%B3n`
- Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle. — `/documents/76/pages/1?q=Identifique+or+agregaci%C3%B3n+or+conectado+or+servidor`

#### Sin guía pertinente (guía borrada por la web; «¿Qué reviso primero y por qué?»)

```text
¿Qué reviso primero y por qué?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué recomienda la documentación

No hay documentación incorporada con comprobaciones pertinentes para MAC flapping en este equipo. Quedan los datos observados.

Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
Un procedimiento documentado para distinguir las causas posibles.
Abrir el registro de la alerta #383
Referencias (11)

Motor: rules · confianza: Datos insuficientes · 2026-11-27 23:37:50 UTC
```

</details>

## v0.17.0 certificada (2026-11-27) — sin desplegar

- **Tag `v0.17.0`** sobre `c302507` (el commit que sube la versión). Bundle `dist/zt-nms-0.17.0-offline.tar.gz` (1 102 119 660 bytes,
  SHA-256 `765280f7146ae1ece88557cb290a1001119b652ef345c05cac87155e14d61c0a`; `MANIFEST.json`: commit `c302507b4fd4…`, imagen
  `sha256:e65b50044522…`). Agrega sobre `v0.16.0` el diagnóstico documental (ADR-085); sin migraciones, módulos ni variables nuevas.
  El usuario aceptó el diagnóstico probado en dev (2026-11-27). **La instalación en el servidor de la POC espera su autorización.**
  `v0.16.0` y su bundle se conservan como referencia; la demo sigue en `zt-nms:ronda4-472e247`.
- **Qué cubre cada prueba:**
  | Prueba | Sobre | Resultado |
  |---|---|---|
  | `make lint` y `make test` completo | commit `c302507` | en verde: 1339 pasadas, 7 omitidas, 6 `e2e` excluidas, 27 min 55 s |
  | Instalación limpia, respaldo y restauración | bundle `765280f7…` | PASS en el segundo intento (ver abajo); resumen al ingresar `False` |
  | Actualización desde 0.16.0 (`b125385d…`) | bundle `765280f7…` | PASS; datos y credenciales conservados, resumen al ingresar `False` antes y después |
  | Retorno a 0.16.0 (instalador de 0.16.0) | servidor actualizado con `765280f7…` | sano, 0038, mismos conteos (4 usuarios, 2 SNMP, 1 documento, 2 nodos), credenciales descifran |
  | Diagnóstico desde Inicio con `llama3.1:8b`, Chromium escritorio y móvil | instalación nueva del bundle `765280f7…` | 0 fallos con y sin documento sintético; la cita abre la sección que contiene la frase |
  | Actualización desde 0.15.4 (`86939e58…`) | bundle `765280f7…`; pruebas del checkout `52ebd3d` (desde `c302507` solo cambió documentación) | PASS; respaldo previo, datos y credenciales conservados, `ZTNMS_AI_BRIEFING_ON_LOGIN` `True` antes y después, login al resumen |
  | Retorno a 0.15.4 (bajar 0038 y reinstalar) | servidor actualizado de 0.15.4 a `765280f7…` | sano, 0037, mismos conteos (4 usuarios, 2 SNMP, 1 documento, 2 nodos), credenciales descifran |
- **Primer intento de instalación limpia, fallido:** la prueba `e2e` genera al azar la etiqueta de un PDF escaneado; `ZTSCANWBKB` se lee
  como `ZTSCANWBKEB` (reproducido igual en las imágenes 0.17.0 y 0.16.0). Se repitió sobre el mismo bundle sin cambiar código ni prueba.
  **Corregido después del tag** en `c0f176e` (solo `tests/e2e/test_installed.py`).
- **Prueba de OCR corregida (`c0f176e`, 2026-11-27):** PDF escaneado con una frase fija («Revise la fibra del enlace antes de reemplazar
  el equipo»), comprobado sin texto extraíble antes de subirlo; antes de la carga la frase no devuelve nada y después solo el documento
  nuevo, por su ID y página 2, también con filtros. Sobre el bundle `765280f7…`, con `make lint` en verde:
  | Prueba | Resultado |
  |---|---|
  | `-k test_scanned_pdf_ocr`, tres ejecuciones separadas en una instalación nueva, cada una con un archivo distinto que se borra al final | PASS las tres: documentos #1, #2 y #3 |
  | `make test-install` completo (instalación limpia y restauración; la restauración busca el mismo documento por ID) | PASS a la primera |
- **Cómo se llegó a Ollama:** el servidor de prueba no tiene internet; un contenedor temporal `zt-test-ollama-relay` reenvió solo
  `ollama-general:11434` y se eliminó al terminar. Se configuró con `ZTNMS_AI_*` en el `.env` de la instalación de prueba.
- Capturas de la instalación del bundle: `docs/capturas/diagnostico-documental/bundle-0.17.0/`.
- **Sin probar en este bundle:** actualización desde versiones anteriores a 0.15.4; manuales reales de óptica; equipos reales.

## Diagnóstico con documentación en el chat (2026-11-27, ADR-085) — incluido en v0.17.0

- **No está en `v0.16.0`** ni en su bundle, ni en la demo; sí en `v0.17.0`. Sin migraciones ni variables nuevas.
- `make test` completo sobre `18eedb5` (2026-11-27): **1339 pasadas, 7 omitidas, 6 `e2e` excluidas**, 27 min 45 s.
- «¿Qué pasó?» y «¿qué reviso primero y por qué?» sobre una alerta elegida responden «Qué se observó», «Qué recomienda la documentación»
  (frases literales con cita) y «Qué falta verificar». Código: `modules/ai/diagnosis.py`.
- **Probado en :8480** con `llama3.1:8b`, Chromium escritorio y móvil, con y sin documento: `tests/browser/diagnosis_flow.py`; respuestas
  literales y capturas en `docs/capturas/diagnostico-documental/`.
- **Datos sintéticos, dejados en dev para revisar:** `lab/diag/synthetic_optics.py` (sitio «SINTETICO-optica», `198.18.98.1`, ítems
  desactivados, alerta abierta y un documento marcado como sintético). Quitar: `docker exec -i zt-api python - remove < ese archivo`.
- El modelo eligió las cuatro comprobaciones en el mismo orden del documento: no se ha visto que aporte un orden distinto.
- **Pendiente:** probar con manuales reales de óptica (el manual Huawei cargado en dev no tiene páginas sobre potencia óptica).

## v0.16.0 certificada (2026-11-27) — sin desplegar

- **Tag `v0.16.0`** sobre `ba8f3ca`. Bundle `dist/zt-nms-0.16.0-offline.tar.gz` (1 102 093 521 bytes, SHA-256
  `b125385dea524e9c2787b03139f75f4c406b7bee095380174b4e98a7b7a847c9`; `MANIFEST.json`: commit `ba8f3ca2f054…`, imagen
  `sha256:ccf8be38c6b6…`). **Ni dev ni la demo lo ejecutan**; desplegarlo en la POC espera decisión del usuario.
- **Qué cubre cada prueba:**
  | Prueba | Sobre | Resultado |
  |---|---|---|
  | `make test` completo | commit `a0a6a16` | 1321 pasadas, 7 omitidas, 6 `e2e` excluidas (la pasada anterior tuvo 1 fallo de temporización en `test_counter_wrap_reset_and_reboot_over_polls`; no se corrigió) |
  | `make lint` | `ba8f3ca` | en verde |
  | Instalación limpia, respaldo y restauración | bundle `b125385d…` | PASS; resumen al ingresar `False`, login a Inicio |
  | Actualización desde 0.15.4 (`86939e58…`) | bundle `b125385d…` | PASS; `ZTNMS_AI_BRIEFING_ON_LOGIN` `True` antes y después, login al resumen |
  | Retorno a 0.15.4 (bajar 0038 y reinstalar) | servidor actualizado con `b125385d…` | sano, 0037, mismos conteos (4 usuarios, 2 SNMP, 1 documento, 2 nodos), credenciales descifran |
- De `a0a6a16` a `ba8f3ca` solo cambian `docs/INSTALL.md`, `scripts/test*.sh` y `tests/e2e/test_installed.py` (nada del producto).
- Descartados en `dist/descartados/`: bundle de `a0a6a16` (la prueba de actualización exigía Inicio tras el login) y de `9af4295`
  (actualización interrumpida por el límite de tiempo de la herramienta, código 137).
- La actualización necesita unos 10 GB libres mientras corre (quedaron 4,5 de 14 GB).
- El tag no está sobre el commit que sube la versión (`a0a6a16`) porque las correcciones de prueba y de `INSTALL.md` van después.
- **Pendiente:** revisión de Antigravity de la migración 0038 y del receptor; traps reales; actualización desde 0.14.0 no probada
  con este bundle.

## Inicio ajustado y cero LLDP (2026-11-27, ADR-084 adenda) — aceptado en la demo el 2026-11-27

- **Aceptación visual (2026-11-27):** el usuario **aceptó la demo ronda4** (`zt-nms:ronda4-472e247`). Es la versión aceptada en la demo:
  no se actualiza sin su orden. Reemplaza como referencia visual a `v0.15.4`, que sigue siendo el último **bundle certificado**; ronda4
  no tiene tag, bundle, instalación limpia ni actualización probados. Alcance: lo visto en la demo, que no tiene receptor de traps, reglas
  ni traps guardados; el recorrido con traps (en dev, con fixtures) no consta como aceptado por separado.

- Commits `d21682a` y `472e247`. Un solo encabezado (alcance, nodos UP, abiertas, pendientes, hora); tabla de cinco filas sin scroll
  interno con las pestañas «Fallas abiertas» y «Actividad reciente»; «Preguntar a la IA» fija el contexto del chat; «¿desde cuándo y qué
  evidencia hay?» responde con lo guardado de esa alerta; «Ver todas las alertas» con filtros, fechas y páginas. Se retiraron el resumen
  aparte (`/m/ai/home/summary`) y el historial desplegable en las filas (está en la página de la alerta).
- `make test` sobre `472e247`: **1321 pasadas, 7 omitidas, 6 `e2e` excluidas**, 27 min 27 s (sobre `d21682a` fallaron 2, corregidas).
- **Demo:** `zt-nms:ronda4-472e247` (`sha256:048f9cb6dff8…`, no certificada) en api, worker y poller; esquema 0038, módulos y datos
  propios sin diferencias; sin traps ni reglas. Chromium escritorio y móvil: 0 fallos; total del chat = encabezado = «Ver todas las
  alertas» en toda la red (61), TXL01 (6), TXL02 (52) y TXL03 (3). Usuario temporal borrado. Capturas: `docs/capturas/ronda-4-demo/`.
  Respaldo previo: `backups/zt-demo-pre-ronda4-20261127-015528.dump`.
- **Volver a la imagen anterior (mismo esquema):** `up -d --no-build --no-deps --wait demo-api demo-poller demo-worker` con
  `ZTNMS_RELEASE_IMAGE=zt-nms:ronda3-70d5aed`. Para volver a `0.15.4` sigue haciendo falta bajar la migración 0038 (abajo).
- **Dev:** el usuario `admin` editó el nodo sintético 198.18.99.1 (credencial `lab-cisco`, redescubrimiento) y por eso hay una alerta
  «Nodo sin respuesta» sobre él; no se tocó.

## Fallas, chat y reglas de traps (2026-11-26, ADR-084) — en dev y demo (Inicio y chat aceptados con ronda4)

Commits: `a10b40c` (chat de alarmas por tipo), `54dcc86` (panel único en Inicio), `503b613` (reglas de traps, migración 0038),
`d713989` y `70d5aed` (ajustes tras la revisión). Sin versión ni bundle. Punto de retorno aceptado: `v0.15.4`.

- `make test` completo sobre `70d5aed`: **1319 pasadas, 7 omitidas, 6 `e2e` excluidas, código 0**, 27 min 29 s.
- **Demo (:8496) desplegada con esta ronda (2026-11-27 00:25 UTC, pedida por el usuario; después reemplazada por ronda4):**
  `zt-nms:ronda3-70d5aed` (`sha256:10810db1082b…`, imagen de desarrollo, **no certificada**) en `demo-api`, `demo-worker` y
  `demo-poller`; migración 0037 → 0038. Usuarios (21), credenciales, nodos, sitios, ítems, catálogo, alertas (64; 61 abiertas) y eventos
  sin diferencias; solo crecieron las muestras del poller y se añadieron `trap_rule`/`trap_rule_hit` vacías. Chromium escritorio y móvil:
  0 fallos, con un usuario temporal ya borrado (quedan sus entradas de auditoría). Capturas: `docs/capturas/ronda-3-demo/`.
  Respaldo previo: `backups/zt-demo-pre-ronda3-20261127-002324.dump` (fuera de git). **La demo no tiene servicio `trapd` ni traps guardados:** allí las reglas se pueden
  abrir y guardar, pero no reciben nada; el recorrido con traps se revisa en dev.
  **Volver atrás (ensayado sobre una copia del respaldo):** las imágenes anteriores **no arrancan sobre 0038**. 1) bajar la migración
  con la imagen nueva: `alembic downgrade 0037` (con `ztnms.core.migrations.alembic_config`, dentro de un contenedor de
  `zt-nms:ronda3-70d5aed` conectado a la base; borra solo las dos tablas de reglas, las alarmas ya creadas quedan); 2) `up -d --no-build
  --no-deps --wait demo-api demo-poller demo-worker` con `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.4` (o `zt-nms:ronda2-093d0b3`).
- **Causa del error LLDP:** no existía filtro por tipo en ninguna capa (interpretación, herramienta y consulta), así que «¿Hay fallas
  LLDP?» devolvía las 61 alarmas; y «¿Pero son solo LLDP?», sin la palabra «falla» ni contexto, caía en la ruta general («Datos
  insuficientes»).
- **Comprobado contra la demo en solo lectura** (contenedor de un solo uso con el código nuevo y `SET TRANSACTION READ ONLY`, modelo
  `llama3.1:8b`, rol administrador, toda la red, 2026-11-26 23:25 y 23:32 UTC): 61 abiertas; LLDP = «Datos insuficientes» (0 registradas
  y ninguna regla puede generarlas), con el desglose BGP 50, Interfaz 9, Pseudowire 1, Óptica 1; «¿Y las de BGP?» = 50. SQL
  independiente (23:26 UTC): `default:bgp-down` 50, `default:if-down` 9, `device:alarm-low` 1, `default:pw-down` 1; 0 LLDP.
- **Dev preparada para la revisión:** fixture sintético sembrado, regla «MAC flapping recurrente» **activa** (creada y activada desde la
  web con un usuario temporal, ya borrado) y una alarma abierta (SINTETICO-SW-1, VLAN 100, 4 ocurrencias). Capturas de :8480 en
  `docs/capturas/ronda-3/`. Para limpiar: desactivar y eliminar la regla en la web y `... python - remove < lab/traps/synthetic_fixture.py`.
- **Menú:** Monitoreo → Alertas → pestaña «Eventos y reglas de traps» (Traps recibidos · Reglas de traps · Correlación de loops L2).
- **Fixture sintético:** `lab/traps/synthetic_fixture.py` (`seed`, `send`, `recover`, `remove`; sitio «SINTETICO-traps», equipos
  `198.18.99.1/.2`, OID inventados bajo `1.3.6.1.4.1.99999.7`). Alimenta el receptor real sin red:
  `docker exec -i zt-trapd python - send --count 1 < lab/traps/synthetic_fixture.py`.
- **Recorridos Chromium:** `tests/browser/trap_rules_flow.py` (fases `create`, `below`, `alarm`, `recovered`) y
  `tests/browser/web_round_flow.py`.
- **Pendiente:** validar con capturas autorizadas los OID y varbinds reales de Huawei (MAC flapping); traps v1/v3; permisos por sitio
  (hoy el alcance lo elige quien pregunta, el permiso es por rol); revisión de Antigravity de la migración 0038 y del receptor.
- **Volver atrás en dev:** igual que en la demo: primero `alembic downgrade 0037` con la imagen nueva y luego la imagen anterior.
  `0.15.4` sobre 0038 informa «the database schema is newer than this image» y su migrador falla (comprobado en el ensayo).

## Repositorio

- Rama `main`, **sin remoto configurado** (el usuario lo agregará). Cuando exista: `git remote add origin <url>`,
  `git push -u origin main` y `git push origin --tags`. Nunca `git push` sin que el usuario lo pida.
- Versión vigente: tag **`v0.15.4`** (ver «Desplegada» abajo); antes **`v0.15.3`** sobre `8068375`. Cadena de parches de seguridad: 0.15.1 (la lectura Zabbix/PRTG y el motor del
  asistente no siguen redirecciones), 0.15.2 (ntfy tampoco) y 0.15.3 (la lectura Zabbix/PRTG valida la IP a la que resuelve un nombre y
  fija la conexión a ella; hallazgo alto de la revisión de Antigravity, `REVISION-v0.15.0.md` §8). Las versiones anteriores no se re-etiquetan.
- **(Anterior) Demo (:8496) con la ronda web corregida, sin versión (2026-11-26):** `zt-nms:ronda2-093d0b3` (`sha256:d2c8459d43f2…`, imagen de
  desarrollo del commit `093d0b3`, **no certificada** como bundle) en `demo-api`, `demo-worker` y `demo-poller`; base, volumen,
  usuarios (21), nodos (4), credenciales (3 SNMP, 1 CLI), alertas (64) y módulos intactos. Dev usa la misma imagen como `zt-nms:dev`.
  **Volver a la versión aceptada:** `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.4 docker compose --env-file lab/.env.operator-demo -f
  lab/docker-compose.demo.yml -f lab/docker-compose.demo-release.yml -p zt-operator-demo up -d --no-build --no-deps --wait demo-api
  demo-poller demo-worker` (sin migraciones nuevas: el esquema sigue en 0037).
- **Dev ejecuta la ronda web sin versión (2026-11-26, `4138f18`, ADR-083):** `make up` → `zt-nms:dev` (`sha256:2acacc4ed4c9…`) en
  `zt-api`, `zt-worker`, `zt-poller` y `zt-trapd`; ya **no** corre `zt-nms:0.15.4` (para volver: el `up --no-build` con
  `docker-compose.release.yml` y `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.4`). La demo sigue en `0.15.4`. **(Superado por la aceptación de ronda4, 2026-11-27.)** Entonces: aceptación visual pendiente del
  usuario.** La base de escenario `ztnms_ui` (datos sintéticos de las capturas) queda en `zt-db`.
- **Aceptación (2026-11-26):** el usuario revisó la demo y **aceptó `v0.15.4` para la POC**. Se conserva en la demo como versión aceptada (no se actualiza sin su orden). Alcance fijado por él: PRTG fuera de la POC (hallazgo pendiente), Zabbix opcional, M11 en pausa.
- **Desplegada `v0.15.4` (2026-11-26, certificada) en dev y demo:** tag `v0.15.4` sobre `240dcf5`. Bundle `dist/zt-nms-0.15.4-offline.tar.gz`
  (1 101 928 880 bytes, SHA-256 `86939e58c8d5f3b013a8f439b5e13bdd65edb1530d0ab49901167bcf30652947`, verificado antes de desplegar;
  `MANIFEST.json`: commit `240dcf559fb9…` = el del tag; imagen `sha256:957ff66d25711f01913cffb4efcea7837af8309b92f6039bdfaf3d4dedfd19f1`,
  igual a la cargada con `docker load`). `make test-install` PASS y `make test-upgrade` desde `0.15.3` PASS. Contenido: la clave del asistente
  sigue al destino efectivo y el log de ntfy trae el código HTTP. **PRTG quedó fuera de la POC y sin tocar** (hallazgo pendiente; el trabajo
  hecho está en la rama `wip/prtg-cabecera-fuera-de-alcance`). Una primera línea de `v0.15.4` con PRTG se descartó antes de entregarse (tag
  local recreado; su bundle apartado en `dist/descartados/`).
  - **Despliegue:** con el procedimiento de abajo y `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.4`, `--no-build`. Dev primero y, al pasar, demo.
  - **Dev (:8480):** `zt-api`, `zt-worker`, `zt-poller` y `zt-trapd` con `Config.Image = zt-nms:0.15.4` e ID `sha256:957ff66d2571…`, `healthy`,
    sin reinicios; `/health/ready` 200 y versión `0.15.4`; módulos intactos (con `datasources` y `ai`); Alembic 0037; 18 usuarios, 1 nodo, 6 credenciales
    SNMP (iguales). Asistente con usuario temporal administrador (borrado): pantalla, pregunta con motor de reglas, resumen y motor en 200.
    **Límite de la prueba:** el único nodo guardado en dev es el interno `zt-nms-self`, que el asistente excluye por diseño (`origin != internal`),
    así que la respuesta es «datos insuficientes» (igual que en 0.15.3); la consulta con datos guardados se hizo en la demo.
  - **Demo (:8496):** `demo-api`, `demo-worker` y `demo-poller` con `zt-nms:0.15.4` e ID `sha256:957ff66d2571…`, `healthy`, sin reinicios;
    `/health/ready` 200 y versión `0.15.4`; módulos sin `datasources` (como antes) y con `ai`; 21 usuarios, 4 nodos, 3 credenciales SNMP (iguales).
    Asistente con usuario temporal (borrado): consulta del nodo guardado `PE-RAN-LAB1` por la pantalla (lo nombra y cita evidencia) y por la API
    (`confidence: confirmed`, 16 elementos de evidencia, «responde al chequeo de alcanzabilidad»); resumen y motor en 200.
  - **Volver a `0.15.3`:** `zt-nms:0.15.3` (`sha256:b0db7edf6e72…`) sigue cargada: repetir los `up -d --no-build` de dev y demo con
    `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.3`. `zt-nms:dev` no se tocó (`sha256:103afc09928f…`, = `zt-nms:dev-rollback-0.15.2`).
- Bundle certificado: `dist/zt-nms-0.15.3-offline.tar.gz` (1 101 926 316 bytes, SHA-256
  `4d9de853713419b1656167fc1bfb269b5646aca4d52a21e18c125227ec79920c`; coincide con su `.sha256`), construido desde el commit del tag
  (`MANIFEST.json`: commit `8068375d…`). `make test-install` PASS y `make test-upgrade` PASS desde `0.15.2` y desde `0.14.0` (las tres con
  código 0). **Sin certificar:** actualización desde 0.12.0, rollback de versión, interrupción abrupta durante la restauración.
- `ZTNMS_MODULES` de fábrica: `about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting,ai`
  (`make check-env` compara con el `.env`). Cadena Alembic del núcleo hasta `0037` en `v0.15.4` (`0038` en `main`, ADR-084).

## Entornos (2026-11-26)

- **Dev** (`zt-api` :8480, `zt-worker`, `zt-poller`, `zt-trapd`) y **demo** (:8496, proyecto `zt-operator-demo`: `demo-api`, `demo-poller`,
  `demo-worker`) ejecutaron el 2026-11-26 **la imagen incluida en el bundle `0.15.3`** (desde la misma fecha, `0.15.4`: ver arriba), sin reconstruir y con la referencia explícita `zt-nms:0.15.3`: `sha256:b0db7edf6e72f29e59b59188d5a64789a9edf6c39054b8f5785e11645625fa37`
  (`MANIFEST.json` `app_image_id`; el tar de la imagen se verificó contra `SHA256SUMS` antes de `docker load`). `/health/ready` informa
  `0.15.3` (ya no «dev (…)»).
  - **Procedimiento en uso (2026-11-26):** `docker load` del `images/zt-nms.tar.gz` del bundle (tras verificar su hash contra `SHA256SUMS`)
    → etiqueta `zt-nms:0.15.3`, comprobada contra el `app_image_id` del manifiesto → **las instancias se levantan con una referencia explícita
    de release**, mediante dos overlays de Compose que no construyen:
    - Dev: `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.3 docker compose -p zt-nms -f docker-compose.yml -f docker-compose.dev.yml <los demás -f de
      `make -n up`> -f docker-compose.release.yml up -d --no-build --wait zt-db zt-migrate zt-api zt-worker zt-poller zt-trapd zt-backup`.
    - Demo: `ZTNMS_RELEASE_IMAGE=zt-nms:0.15.3 docker compose --env-file lab/.env.operator-demo -f lab/docker-compose.demo.yml
      -f lab/docker-compose.demo-release.yml -p zt-operator-demo up -d --no-build --no-deps --wait demo-api demo-poller demo-worker`.
    - **`zt-nms:dev` volvió a la imagen de desarrollo anterior** (`sha256:103afc09928f…`, verificada igual a `zt-nms:dev-rollback-0.15.2`,
      que se conserva). Los contenedores en ejecución llevan `Config.Image = zt-nms:0.15.3` e ID `sha256:b0db7edf…`; no dependen de la
      etiqueta `dev`.
    - **Ojo:** `make up` y `lab/scripts/operator_demo.sh up` **no** incluyen los overlays: reconstruyen/usan `zt-nms:dev` y, al recrear, dejarían
      las instancias en la imagen de desarrollo. Para mantener el release, repetir los comandos de arriba. Un reinicio simple de un contenedor
      conserva su imagen.
  - **Volver atrás a la imagen de desarrollo de 0.15.2:** `make up` (reconstruye desde el árbol) o, sin reconstruir, el mismo `up --no-build`
    de dev y demo **sin** los overlays `*-release.yml` (usarán `zt-nms:dev`, ya apuntando a `zt-nms:dev-rollback-0.15.2`).
  - **Resultado dev (repetido tras el cambio de referencia y tras devolver `zt-nms:dev`):** `zt-api`, `zt-worker`, `zt-poller` y `zt-trapd` con ese ID, todos `healthy` y sin reinicios; `/health/ready` 200;
    módulos `…,alerting,ai` (con `datasources`); Alembic 0037; usuario temporal administrador: login, asistente (pregunta con motor de reglas,
    respuesta con evidencia), resumen de inicio y pantalla del motor, todo 200; usuario borrado.
  - **Resultado demo:** `demo-api`, `demo-worker` y `demo-poller` con ese ID, `healthy`, sin reinicios; `/health/ready` 200; módulos sin
    `datasources` (como antes) y con `ai`; Alembic 0037; 21 usuarios, 4 nodos, 3 credenciales SNMP (iguales que antes); mismas cuatro
    comprobaciones del asistente en 200; usuario temporal borrado.
  - `zt-db`, `zt-backup` y `demo-db` siguen con la imagen de base de datos (`sha256:98f88217…`).
  Laboratorio: `zt-lab-snmpsim`, `zt-lab-cli`, `zt-lab-snmpd-v3`, `zt-lab-neo4j`, `zt-lab-topo` (+ `zt-lab-bulk`).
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
- **Pruebas (2026-11-26):** `make test` completo y `make test-volume` pasan; causas de los errores de Neo4j y de `test_cli_collect[ssh]`
  corregidas (`92f7c14`, `64c9b08`). Sin reproducir: el cuelgue antiguo de `test_discovery_catalog`. El mensaje engañoso de `check-ready`
  ya estaba corregido (`73748bb`). Detalle en `ESTADO-HITOS.md`.
- **Revisión de Antigravity:** hecha sobre `v0.15.2` (§8 de [REVISION-v0.15.0.md](REVISION-v0.15.0.md)); alto corregido en `v0.15.3`, medio
  y bajo en `v0.15.4` salvo PRTG. Los cambios posteriores a `v0.15.3` no se han vuelto a revisar.
- **Límites conocidos del asistente:** la cita se verifica, la redacción no (el guard de afirmaciones rechaza pero no reescribe);
  ninguna llamada a la API real de Anthropic se ha hecho (transporte simulado en los tests).
- Otros pendientes históricos (benchmark de 1 h, trap UDP real, ntfy real, M16 a 1.000 nodos y 24 h) siguen en `ROADMAP.md`.

## Novena revisión de Codex (ADR-115, 2026-12-23, `f1d7980`, base `4c10012`)

**Dictamen: laboratorio aprobado con observaciones; producción pendiente.** Solo lectura, sin ejecutar nada.

- **R9-01 a R9-03 (altas) — error mío al preparar la revisión:** adjunté `recorrido8.md` (guiones de la octava ronda) en vez de los de P1, P2 y P3. Codex no pudo ver la evidencia nueva y no certifica lo que no ve; **no dice que falle**. Los guiones y salidas existen fuera del repositorio (`upgrade_purga.sh`, `ret_restore.sh`, `campana5.py`, `campana5.jsonl`) y hay que adjuntarlos.
- **R9-04 (media):** «arrancan en el mismo segundo» no prueba solapamiento; hace falta inicio y fin con precisión. La causa del `XX000` y el bloqueo de 72,5 s de la ingesta piden registro temporal.
- **R9-05 (media):** atribuir al poller de 0.18.0 la recreación de políticas no está demostrado (cambian los ids, pero no se identificó el proceso). Recomendación operativa vigente: tras el retorno, fijar la retención y comprobar las políticas efectivas.
- **R9-06 (media, `docker-compose.yml`):** `retries: 60` también retrasa la detección de una caída en operación normal (~300 s frente a ~100 s). Sugiere `start_period: 300s` con `retries: 20`. El healthcheck sí actúa sobre `up --wait`, y las dependencias están bien. **Límite:** en una actualización, la espera previa a la copia usa el compose viejo instalado, que conserva el healthcheck antiguo.
- **R8-05:** Codex ve que el guion antiguo no valida la convergencia; los guiones nuevos deben acompañar la evidencia.
- **Falta para producción:** P1, P2 y P3 con guiones y salidas crudas adjuntos; moderar solapamiento, causa y atribución al poller; P5, una instalación limpia con el healthcheck nuevo (idealmente en la VM de AlmaLinux) con duración medida.
- Los límites declarados (copia pre-downgrade sin restaurar, sample_status solo con G25, Salud por funciones directas, `XX000` sin frecuencia) no bloquean por sí solos.

Sin cambios de código. Decisión pendiente del usuario.

## Décima revisión de Codex (ADR-115, 2026-12-23, `0531fe0`, base `4c10012`)

**Dictamen: laboratorio aprobado; producción pendiente de correcciones acotadas.** Solo lectura. Con el adjunto correcto verificó P1, P2, P3 y P5 desde la salida cruda: ocho ciclos con atraso real y solape recalculado (seis con solape, N2 y N3 sin él), retorno 30→14→30, restauración real e instalación limpia. **Cerrados:** R8-01..R8-04, R8-06, R9-01..R9-03, R9-06; R9-05 cerrado en su conclusión operativa. **No exige** repetir ciclos, retorno ni restauración, ni reproducir los 117 s de AlmaLinux para aceptar P5. Sin cambios de código tras este dictamen.

Abiertos:
- **R10-01 (media):** los guiones aún tienen rutas de fallo silencioso (recuentos con `echo` que ocultan errores SQL, `probe()` que sigue tras un fallo, esperas que se agotan sin abortar, hilos de ingesta o muestreo muertos sin invalidar la corrida, `settle()` sin exigir éxito de ambos trabajos). R8-05 sigue parcial: moderar «cada operación fallida aborta» o endurecerlos.
- **R10-02 (media, producto):** `install.sh` crea la copia previa a la actualización (`ztnms-<ver>-<fecha>.dump`, línea ~199) con permisos `0644` (sin `umask 077`), y la copia manual del ensayo igual; el servicio `zt-backup` sí usa `umask 077`. El directorio `backups` es `0750`, pero el archivo contiene hashes y secretos cifrados.
- **R10-03 (media):** las 239 observaciones de bloqueo no se pueden atribuir todas a la carga masiva; solo se conservaron 40 (todas de esa sentencia). Limitar la afirmación a esas 40.
- **R10-04 (baja):** S2b solo consultó políticas (los recuentos son de S2 y S2c); el agregado horario conserva el id 1000 y solo cambia su retención; tras restaurar hay seis contenedores sanos contando `zt-db`; «0 errores» es 0 coincidencias de `traceback`; la sonda no registra `current_user`.
- **R10-05 (baja):** N1 se programó explícitamente 45 s después; solo N2 y N3 son recurrencias autónomas; el intervalo de 2 min lo fijó el ensayo; el margen de 75 s no se probó en las tres.
- **R10-06 (baja):** HANDOFF aún presenta la intervención del guion en el `XX000` como probada (es hipótesis); falta el registro del primer intento descartado.
- **R10-07 (baja):** no se muestran los siete contenedores individualmente (`zt-migrate` termina con código 0) ni hay manifiesto que ligue el paquete ensayado con `55eb5b7`.
- **Trazabilidad:** la copia de Codex no trae `.git` y `cambio.diff` solo tenía el test nuevo; adjuntar hash y diferencial completo o un manifiesto.

Recomendación de Codex (no obligatoria): repetir la instalación en la VM de AlmaLinux antes de afirmar que su incidente está resuelto.

**Decisión del usuario tras la décima revisión (2026-12-23):** se corrige solo R10-02 y no se pide una undécima revisión por ahora. **R10-02 corregido** en `packaging/install.sh`: la copia previa a la actualización se crea dentro de `( umask 077; … )`, es decir, con permisos `0600`; prueba en `tests/unit/test_install_dump_mode.py` (estática, sintaxis y creación de un archivo `0600`). Sin ensayo con paquete: falta comprobar el modo real de la copia en `make test-upgrade`.

**Deuda documentada (sin corregir, de redacción y guiones de prueba, no del producto):**
- R10-01: endurecer los guiones (recuentos con `echo` que ocultan errores SQL, `probe()` que sigue tras un fallo, esperas que se agotan sin abortar, hilos de ingesta o muestreo muertos sin invalidar la corrida, `settle()` sin exigir éxito de ambos trabajos) o dejar de afirmar que cada operación fallida aborta; R8-05 sigue parcial.
- R10-03: atribuir al bloqueador solo las 40 observaciones conservadas de las 239.
- R10-04: S2b solo consultó políticas; el agregado horario conserva el id 1000; seis contenedores sanos contando `zt-db`; «0 errores» = 0 coincidencias de `traceback`; la sonda no registra `current_user`.
- R10-05: N1 se programó explícitamente a 45 s; solo N2 y N3 son recurrencias autónomas; el intervalo de 2 min lo fijó el ensayo.
- R10-06: presentar la intervención del guion en el `XX000` como hipótesis también en HANDOFF; falta el registro del primer intento descartado.
- R10-07: manifiesto que ligue el paquete ensayado con `55eb5b7` y evidencia de los siete contenedores individuales.
- Trazabilidad para Codex: hash revisado y diferencial completo.
- Pendiente recomendado: repetir la instalación limpia en la VM de AlmaLinux.

**Estado de ADR-115:** cerrado para laboratorio con observaciones. Siguiente (sin iniciar): redesplegar `:8480` con este lote y decidir si se publica como 0.19.2.

**Confirmación en la VM real (2026-12-23, informada por el usuario, sin registro adjunto):** instalación limpia de 0.19.2 en la VM de AlmaLinux (3,57 GB, 4 CPU): `zt-db` sano a los 192,2 s sin caerse (con 0.19.1 fallaba `unhealthy` a los 117 s), siete servicios sanos o terminados con código 0, `/health/ready` correcto y administrador creado. Cierra el último pendiente de 0.19.2 (el fix del healthcheck, `55eb5b7`). Sigue vigente que en una **actualización** la espera previa a la copia usa el healthcheck del compose ya instalado. El flujo `publish-image` corrió con éxito para `v0.19.1` y `v0.19.2` (confirmado por el usuario en Actions).
