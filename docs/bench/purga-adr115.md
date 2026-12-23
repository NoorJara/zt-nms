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

## Actualización desde un paquete instalado (2026-12-23)

Paquete `zt-nms-0.19.2-dev.1` (construido del código de `4c10012`; no oficial), instalado sobre 0.18.0 en el servidor aislado `zt-test-dind` (sin internet).

1. `make test-upgrade` desde 0.18.0: PASS (datos, credenciales cifradas por servicio, copia previa a la migración).
2. Ensayo con cambio de retención (30 → 14 días en el `.env` instalado) y muestras de 40, 20 y 2 días:
   - Políticas antes: `sample` 30 d, `sample_status` 30 d. Después: trabajos nuevos 1006 y 1007 con 14 d, activos. Refresco (3 d), compresión (7 d) y retención de `sample_1h` (365 d) sin cambios. Migración 0050.
   - Actualización: 62 s. Filas con más de 15 días tras la actualización: 0; las de 2 días se conservan.
   - Salud, leída con el rol de servicio dentro de `zt-api`: `retention_lag_d` 0, `policy_missing` 0, `policy_altered` 0, `retention_readable` 1, sin problema. `job_errors`: 0.
   - Los trabajos 1006 y 1007 terminaron con éxito 57 s después de la actualización.
3. Límites: no se distingue qué trabajo borró cada trozo (el de 40 d pudo caer por el plazo viejo); no se ensayó el retorno (restaurar la copia de 0.18.0) ni ciclos con compresión atrasada.

## Ciclos con políticas existentes y compresión atrasada (2026-12-23)

Base desechable (`ztnms_camp_*`, ya borrada), script fuera del repo. Políticas creadas con retención de 30 días; compresión y retención en pausa; 60 días de muestras sin comprimir (61 trozos, 46 ya vencidos para 14 días, 7 comprimibles). Luego `migrate` con 14 días (las pausas se conservan, R5-01) y reactivación de ambos trabajos a la vez.

- Fase 1: en 11 s quedaron 15 trozos, 7 comprimidos, 0 vencidos, 0 pendientes de comprimir.
- Cuatro ciclos más, cada uno con muestras añadidas que eran a la vez comprimibles (8–13 días) y vencidas (15–20 días), ambos trabajos disparados a la vez: cada ciclo se estabilizó en 11 s, siempre al mismo estado (15|7|0|0). Sin acumulación.
- `job_errors`: vacío. Interbloqueos (`deadlock detected`) en el registro del servidor: 0.
- Límite: el choque del paso 8 (trabajos recién creados) no se reprodujo aquí; con trabajos ya existentes y plazos distintos no apareció. La carga es pequeña (≈170 mil filas por tanda), sin carga concurrente del poller.

## Retorno a 0.18.0 (2026-12-23)

Mismo servidor aislado y paquete `0.19.2-dev.1`. Procedimiento de INSTALL.md: detener api, worker, poller, trapd y backup; bajar las migraciones con `alembic downgrade` (de 0050 a 0038, la cabeza de 0.18.0) usando la imagen nueva; ejecutar el instalador del paquete 0.18.0.

- Antes: 0.18.0 con 127 muestras. Tras actualizar y escribir 10 más: 183 (migración 0050).
- Retorno: `alembic` en 0038, los cinco servicios `zt-nms:0.18.0` sanos, `/health/ready` ok con versión 0.18.0, 210 muestras (los datos escritos tras la actualización se conservan; el poller siguió añadiendo), 1 nodo, política de `sample` en 30 días, 0 errores en los registros de api, poller y worker tras 90 s.
- El instalador hizo su copia previa al retorno (`ztnms-0.19.2-dev.1-*.dump`) además de la de la actualización (`ztnms-0.18.0-*.dump`).
- Límites: este ensayo no cambió la retención (30 d); no se probó la restauración de la copia con `zt-restore.sh`; los trabajos con 14 días que creó una actualización con retención cambiada los vuelve a fijar el poller de 0.18.0 según el `.env`.
