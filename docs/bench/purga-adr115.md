# Evidencia de la purga automática (ADR-115, 2026-12-22)

Base desechable en el PostgreSQL de desarrollo (TimescaleDB 2.31, PG16), con el `cmd_migrate` real de `ztnms` (el mismo código de
`ztnms migrate`; sin rol de servicios). Es laboratorio: no es una actualización desde un paquete instalado ni datos de producción.
Pasos: 1 migración nueva · 2 repetir (mismos trabajos) · 3 y 4 cambio de retención 30/365 → 60/730 → 30/365 · 5 plazo «1 mes» ·
6 trabajos borrados y reparados · 7 trabajo pausado · 8 el planificador purga solo.

Resultado: pasos 1 a 7 como se esperaba. **Paso 8:** en una primera corrida el planificador no purgó en 240 s (causa no
aclarada); en dos corridas posteriores purgó en 5 s y en menos de 15 s. Un trabajo nuevo no se ejecuta hasta que TimescaleDB lo
recoge: no se midió cuánto tarda en una base recién creada.

```
1. ztnms migrate on a new database
-- jobs
   policy_compression sample                               id=1003 7|days
   policy_refresh_continuous_aggregate sample_1h           id=1000 3|days
   policy_retention alert_event                            id=1005 365|days
   policy_retention sample                                 id=1001 30|days
   policy_retention sample_1h                              id=1004 365|days
   policy_retention sample_status                          id=1002 30|days
   Salud: {'retention_lag_d': 0.0, 'policy_idle_h': 0.001368, 'policy_missing': 0.0, 'policy_altered': 0.0, 'retention_readable': 1.0}
2. migrate again, same values: no job changes identity
   same ids: True
3. retention 30/365 -> 60/730
-- jobs
   policy_compression sample                               id=1003 7|days
   policy_refresh_continuous_aggregate sample_1h           id=1000 3|days
   policy_retention alert_event                            id=1005 365|days
   policy_retention sample                                 id=1006 60|days
   policy_retention sample_1h                              id=1008 730|days
   policy_retention sample_status                          id=1007 60|days
   replaced: ['policy_retention sample', 'policy_retention sample_1h', 'policy_retention sample_status']
   kept: ['policy_compression sample', 'policy_refresh_continuous_aggregate sample_1h', 'policy_retention alert_event']
4. back to 30/365
-- jobs
   policy_compression sample                               id=1003 7|days
   policy_refresh_continuous_aggregate sample_1h           id=1000 3|days
   policy_retention alert_event                            id=1005 365|days
   policy_retention sample                                 id=1009 30|days
   policy_retention sample_1h                              id=1011 365|days
   policy_retention sample_status                          id=1010 30|days
5. one month written by hand -> migrate replaces it by 30 days
   sample_status: ['1013', 'true', '30', 'days']
6. compression and refresh deleted -> Salud says 2 missing -> migrate repairs
   Salud: {'retention_lag_d': 0.0, 'policy_idle_h': 0.002969, 'policy_missing': 2.0, 'policy_altered': 0.0, 'retention_readable': 1.0}
   Salud after: {'retention_lag_d': 0.0, 'policy_idle_h': 0.003728, 'policy_missing': 0.0, 'policy_altered': 0.0, 'retention_readable': 1.0}
7. a paused job is told and left alone
   Salud: {'retention_lag_d': 0.0, 'policy_idle_h': 0.004469, 'policy_missing': 0.0, 'policy_altered': 1.0, 'retention_readable': 1.0} | 1 trabajo(s) de retención, compresión o refresco de la base están pausados o con otra ventana que la original; si no es deliberado, reactívelos en la base (zt-nms no los cambia)
   still paused: false
8. the scheduler purges by itself
   before: 2 rows, 69.748752 d expired
   after: 1 rows (5 s) {'retention_lag_d': 0.0, 'policy_idle_h': 0.004931, 'policy_missing': 0.0, 'policy_altered': 0.0, 'retention_readable': 1.0}
```

## Campaña instrumentada del paso 8 (2026-12-22)

Bases desechables `ztnms_camp_*`; valores efectivos: `timescaledb.max_background_workers` 16, `max_worker_processes` 51,
`timescaledb.bgw_launcher_poll_time` 60000 ms. Se registró cada 5 s el estado del trabajo, los procesos de TimescaleDB y los errores.

- **A, base nueva, purga debida desde el inicio:** 2 de 3 purgaron en 0,1 s; una **no purgó en 300 s** (el episodio original,
  reproducido). En el caso atascado el planificador estaba vivo y el trabajo sí arrancó: terminó como `Failed`, con un
  error en `job_errors`.
- **B, misma base, tres purgas más tras una ejecución buena:** 5,2 s las tres.
- **C, 8 bases nuevas a la vez:** las 8 purgaron entre 6,7 y 12,8 s. No es falta de trabajadores.
- **Repetición solo de A (15 intentos como máximo):** el tercer intento se atascó y quedó capturado:
  `40P01 deadlock detected` del trabajo `policy_retention`, un segundo después de empezar; el otro proceso del bloqueo
  mutuo era otro trabajo de la misma base. Tras un fallo el trabajo se reintenta pasados unos 5 minutos
  (`next_start` quedó ~5 min después del fallo), lo que explica los 240 s sin purga.

**Lectura:** al crearse, los trabajos de una base nueva arrancan casi a la vez y dos de ellos pueden chocar por los mismos
fragmentos (el otro trabajo no quedó identificado en el registro). El perdedor falla y se reintenta solo. No es un fallo de
arranque del planificador ni de trabajadores. Pendiente de medir: si con trabajos ya viejos (ejecución diaria) el choque vuelve
a ocurrir y cuántos reintentos hacen falta; Salud lo vería como inactividad (> 48 h) o datos vencidos (> 2 días).

## Captura completa del deadlock y de su recuperación (2026-12-22, tercera campaña)

Muestreo cada 0,2 s en una base nueva; se repitió con bases desechables hasta capturarlo (tercer intento).

- **Quién chocó:** el registro de PostgreSQL lo dice sin ambigüedad: proceso 533915 `CALL _timescaledb_functions.policy_retention()`
  (trabajo 1001, retención de `sample`) contra proceso 533912 `CALL _timescaledb_functions.policy_compression()` (trabajo 1003,
  compresión de `sample`, aplicación «Columnstore Policy [1003]»). El 533915 esperaba un `ExclusiveLock` sobre una relación
  que tenía el 533912; el 533912 esperaba un `ShareLock` sobre la transacción del 533915. PostgreSQL abortó el 533915
  (`40P01`) un segundo después (`deadlock_timeout` = 1000 ms). Confirma la sospecha de Codex: compresión contra retención.
- **Recuperación sin intervención:** el trabajo 1001 quedó `Failed` (1 fallo) y se reintentó solo: a los 00:46:07 terminó
  `Success` (total 2 ejecuciones, 1 éxito, 1 fallo; los demás trabajos, 1 ejecución y 1 éxito). El fragmento vencido se purgó
  **261,9 s** después de provocar la purga (unos 4 min 30 s tras el fallo), con una sola fila restante.
- **Ventana del choque:** los dos trabajos corren a la vez porque la base es nueva y los dos están debidos desde el inicio, y el
  fragmento de 100 días cumple a la vez la compresión (7 días) y la retención (30 días).
- **No medido:** si el choque se repite con trabajos viejos de ejecución diaria y compresión atrasada (pendiente, junto con la
  actualización desde un paquete instalado).

## Evidencia de producción (2026-12-23, rehecha tras la octava revisión)

Las tres secciones anteriores de esta fecha (commits 50df9af, c1a349b, 51ce649) tenían cifras y afirmaciones que la salida no sostenía (R8-01 a R8-06): la carga de los ciclos posteriores era unas 9.640 filas y no 170 mil, el retorno tras cambiar la retención no se había probado, los recuentos globales no probaban conservación de grupos concretos, y la copia atribuida al retorno se hizo después de bajar el esquema. Se reemplazan por las siguientes. Los guiones están fuera del repositorio y validan cada operación (una operación fallida o un trabajo sin converger aborta la corrida; la base de prueba se borra al final).

### A. Actualización 30 → 14 días, retorno y restauración (P2 y P3)

Paquete `0.19.2-dev.1` (construido del código de `4c10012`, no oficial) y paquete 0.18.0, en el servidor aislado `zt-test-dind` (sin internet). Grupos identificables, con una cantidad conocida de filas: en `sample`, `item_id` 9025 (hace 25 días), 9010 (10 días), 9002 (2 días), 100 filas cada uno; en `sample_status`, los textos `G25`, `G10`, `G2`, 50 filas cada uno; tras actualizar, `9100`/`POST` (10 filas, hace 1 hora). Credenciales SNMP y CLI sintéticas del ensayo de aceptación (`check-secrets`).

| Paso | `sample` | `sample_status` | Políticas de retención |
|---|---|---|---|
| S0 en 0.18.0, `.env` en 30 (y 20 s después) | 9025=100, 9010=100, 9002=100 | G25=50, G10=50, G2=50 | 30 d |
| S1 tras actualizar con `.env` en 14 (migración 0050) | 9025 purgado; 9010=100, 9002=100 | G25 purgado; G10=50, G2=50 | trabajos nuevos 1006 y 1007, 14 d |
| Escritura posterior | + 9100=10 | + POST=10 | |
| Copia previa al retorno | `pg_dump -Fc` del estado 0050 hecho **antes** de bajar el esquema (`pre-downgrade-0050.dump`, 558 KB) | | |
| S2 tras bajar a 0038 y reinstalar 0.18.0, `.env` aún en 14 | 9010, 9002, 9100 intactos; 9025 no vuelve | G10, G2, POST intactos; G25 no vuelve | **14 d** (trabajos nuevos al arrancar 0.18.0; ver la nota sobre quién los crea) |
| S2b 150 s después | igual | igual | 14 d |
| S2c con `.env` de nuevo en 30 y `docker compose up -d` | 9010, 9002, 9100 | G10, G2, POST | **30 d** (trabajos nuevos otra vez) |
| S3 `zt-restore.sh --yes` con la copia previa a la actualización (`ztnms-0.18.0-*.dump`, hecha por el instalador) | 9025=100, 9010=100, 9002=100; 9100 ausente | G25=50, G10=50, G2=50; POST ausente | 30 d |

- Actualización: el grupo de 25 días estaba intacto con la política de 30 días y desapareció con la de 14 (ya ausente en la primera lectura tras actualizar; no se midió el momento exacto). Los de 10 y 2 días se conservaron. Salud, leída con el rol de servicio dentro de `zt-api`: `retention_lag_d` 0, `policy_missing` 0, `policy_altered` 0, `retention_readable` 1, sin problema; `job_errors` 0; `check-secrets` correcto.
- Retorno: **bajar el esquema no devuelve la retención.** Con el `.env` en 14, las políticas quedan recreadas en 14 días con identificadores nuevos tras reinstalar 0.18.0 (el ensayo no aisló qué proceso las crea; por el código de `v0.18.0`, `series.apply_policies` solo se llama desde el arranque del poller, `modules/poller/worker.py:352`, a partir de `ZTNMS_RETENTION_*`); hay que devolver el `.env` a 30 y aplicar con `docker compose -p zt-nms up -d`. Los días purgados (grupo de 25) **no** vuelven con el retorno; solo con una copia que los contenga. Las escrituras posteriores a la actualización (POST, 9100) sí se conservan en el retorno. Tras el retorno 0.18.0 recrea todas las políticas de series (también `alert_event` y la agregación horaria): los identificadores de trabajo cambian.
- Restauración: con `zt-restore.sh` la base vuelve al estado de la copia (esquema 0038, grupos 25/10/2 días presentes, escrituras posteriores ausentes como se esperaba), `check-secrets` correcto, los cinco servicios sanos, `/health/ready` ok, 0 errores en los registros tras 60 s.
- Límites: no se restauró `pre-downgrade-0050.dump` (solo se comprobó que existe y no está vacío); no se probó la purga de `sample_status` más allá del grupo G25; la sonda de Salud llama directamente a `gather_retention` y `retention_problem`, no recorre la interfaz ni el ciclo de una alerta.

### B. Ciclos representativos de retención y compresión (P1)

Base desechable en la instancia de desarrollo (política de 14 días de retención y 7 de compresión; trabajos con historial: 2 ejecuciones exitosas de cada uno antes de empezar, 0 fallos). Carga: 2.000 ítems cada 5 minutos (≈576 mil filas por día, escala de una red de unos 2.000 ítems), no la de un despliegue concreto. Ingesta concurrente durante toda la campaña: 2.000 filas cada 2 s (≈1.000 filas/s, mucho más que la ingesta equivalente de 6,7 filas/s). Antes de cada ciclo el guion comprueba que el atraso existe (trozos vencidos y trozos comprimibles sin comprimir).

- C0: atraso inicial de 14,98 millones de filas (26 trozos, 12 vencidos, 7 comprimibles pendientes). C1 a C4: antes de cada ciclo se borran los trozos de 8 a 13 días y se cargan de nuevo 5,76 millones de filas (5 días comprimibles y 5 vencidos), con 6 trozos vencidos y 5 comprimibles sin comprimir verificados; trabajos disparados con `alter_job`.
- Tres ciclos con la programación ordinaria (cada 2 minutos, sin disparar; N1 a N3), con el atraso cargado cuando faltaban más de 75 s para el siguiente arranque.
- Resultado: los 8 ciclos terminaron en el estado esperado (15 trozos, 7 comprimidos, 0 vencidos, 0 comprimibles pendientes) en 4 a 8 s (disparados) y 48 a 96 s (programación ordinaria, limitada por el intervalo de 2 minutos). Cada trabajo: 10 ejecuciones exitosas, 0 fallos; `job_errors` vacío; 0 interbloqueos en el registro del servidor (el guion cuenta `deadlock detected` con `docker logs`; comprobé después que el registro de esa ventana se lee: 354 líneas entre 03:13:16 y 03:25:30, 0 con `deadlock detected`). La retención dura 0,09 a 0,18 s y la compresión 2,7 a 3,4 s.
- Simultaneidad, con las marcas de `job_stats` (último arranque y fin de cada trabajo, `campana5.jsonl`): en C0 a C4 y en N1 la retención empieza 3 a 5 ms después de la compresión y termina (0,09 a 0,18 s después) mucho antes que ella (2,7 a 3,4 s), así que **se solapan en el tiempo** en esas seis tandas. En N2 y N3 no: la retención terminó ~3 y ~6 s antes de que empezara la compresión. El muestreo de `pg_stat_activity` cada 0,3 s vio ambos trabajos activos a la vez solo una vez (C3, 03:18:50); esa observación es de un solo ciclo y por sí sola no sustituye a las marcas. No se registró en ningún ciclo una espera por bloqueo entre los dos trabajos.
- Ingesta: 297 inserciones, 0 fallos, mediana 21 ms, p99 88 ms, tasa nominal de 1.000 filas/s (la efectiva es menor: 297 inserciones en unos 12 min por la pausa de abajo). **Una sola inserción tardó 72,5 s** (terminó a las 03:15:29, es decir, empezó ~03:14:16). El muestreador registró 239 observaciones de la ingesta bloqueada, todas atribuidas a la sentencia `INSERT INTO sample SELECT … generate_series` de la carga masiva inicial de 15 millones de filas del propio guion; solo se conservaron las primeras 40 (03:14:16 a 03:14:28), el resto del intervalo queda sin detalle. En las cargas posteriores de 5,76 millones no hubo ninguna inserción de más de 1 s. Las ejecuciones de retención y compresión de C0 empezaron a las 03:15:31, después de que terminara la pausa.
- Campañas descartadas (se conservan como hallazgos): (1) un error de mi guion (contador sin valor) la detuvo antes de empezar; (2) en otra corrida, el trabajo de compresión 1003 falló con `XX000` («relkind for chunk (null)… Assertion 'chunk->relkind > 0' failed», `job_errors`, 06:01:51 UTC) y su siguiente ejecución exitosa empezó a las 06:11:19 (`campana5-run2-abortada.jsonl`; el atraso de compresión persistió hasta entonces, N1 convergió a los 583 s). Atribuyo la causa a que ese guion borraba con `drop_chunks` trozos mientras ambos trabajos estaban programados; es una **hipótesis**: no se capturó el registro del servidor en el instante del fallo, y la hora del error y la del siguiente arranque son lo único medido. No apareció en los 8 ciclos de la corrida final ni en los demás ciclos reales de las campañas anteriores (13 en total); no se sabe con qué frecuencia podría darse en producción.
- Límites: una sola base y un solo tamaño de trozo; la carga es sintética y mayor en ingesta que la real; no se probaron semanas de funcionamiento natural.

### C. Instalación limpia con el healthcheck nuevo (P5)

Paquete `0.19.2-dev.2` (código de `55eb5b7`, no oficial: `zt-db` con `start_period: 300s` y `retries: 20`), `make test-install` en `zt-test-dind` sin internet: **PASS** en 4 min 21 s totales (carga de imágenes, `up --wait` con los siete contenedores sanos, copia programada y restauración sobre un servidor vacío, `check-secrets` por servicio). **Límite:** este servidor no es lento, no se midió cuánto tarda `zt-db` en quedar sano y no se reprodujo la inicialización de más de 117 s de la VM de AlmaLinux; la prueba solo muestra que el compose nuevo instala y no regresa. **Confirmado después en esa VM** (AlmaLinux, 3,57 GB de RAM y 4 CPU; resultado comunicado por el usuario, sin registro adjunto): instalación limpia de 0.19.2 con `zt-db` sano a los 192,2 s, sin el fallo `unhealthy` de los 117 s que daba 0.19.1, siete servicios sanos o terminados con código 0 y `/health/ready` correcto. En una actualización la espera previa a la copia usa el compose ya instalado, que conserva el healthcheck viejo.
