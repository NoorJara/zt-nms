# Revisión de ADR-091 (commit `fc4f3c4`)

Para Antigravity, en lectura. Estado: **hecha** en el segundo intento (2026-11-29). **A a D corregidos y en desarrollo** (`82bbc27`, suite en verde; ver
al final); E y F abiertos. Revisión externa de A a D: hecha (ver «Revisión de A a D»). De sus hallazgos nuevos, G1 a G4 corregidos en
`f013dae` sin revisión externa y suite en verde y en desarrollo en `2bd9823` (ver al final); G5 a G8 abiertos.

## Trabajos

| Trabajo | Resultado |
|---|---|
| `job-1795929861507-158745725` | No leyó nada: `read_file`: `failed to parse path: docs/REVISION-ADR-090.md must be an absolute path: path is not absolute` |
| `job-1795931533618-868518977` (autorizado, rutas absolutas) | `succeeded`, 15 min, sin comandos, escrituras ni acciones denegadas |

- Copia `reviews/current.vNtVmMty`, base `fc4f3c4`, 43 archivos idénticos al commit.
- **Lectura:** abrió los 43, pero **22 solo en parte** (entre ellos `trapd.py` 500/673 líneas, `runner.py` 306/685, `dashboard.py`
  61/394 y casi todas las pruebas salvo `test_alarm_lifecycle.py`, 100 líneas). Su informe dice haberlos leído sin esa salvedad y cita el
  ID del trabajo anterior.
- **No emitió veredicto por corrección** (1 a 7).
- Registro fuera de git: `dist/proofs/review-adr-091/` (salida, solicitud, sondas y su salida).

## Hallazgos contrastados

Todos son nuevos; ninguno repite los 8 a 10. Sondas temporales contra `ztnms_test` (no quedan en el repositorio).

| # | Sev. | Hallazgo (líneas de `fc4f3c4`) | Contraste |
|---|---|---|---|
| A | Alta | linkDown que llega antes de que el catálogo conozca la interfaz: ni lectura ni linkUp la cierran nunca (`link_port.py:69-70`, `trapd.py:441-448`) | **Reproducido.** Además, la caída siguiente abre una segunda alarma. Regresión de ADR-091 (antes el linkUp cerraba). La corrección propuesta (emparejar con la interfaz actual) cierra con identidad no probada, contra el requisito; alternativa: que el linkUp del mismo ifIndex cierre como aviso y la lectura siga sin cerrar |
| B | Alta | Interbloqueo entre `zt-trapd` y el evaluador por los `FOR UPDATE` (`trapd.py:383-392`, `evaluator.py:393-403`; sin savepoint en `trapd.py:371-372`) | **Reproducido** forzando el orden (PostgreSQL: `deadlock detected`). Peor que lo descrito: el lote se pierde **en silencio** (0 de 3 traps guardados, `process` termina sin error, las dos caídas quedan sin alarma). Por lectura: un inform ya habría sido confirmado al equipo. Ordenar los bloqueos del evaluador **no basta** (trapd bloquea en orden de llegada); hace falta que el evaluador cierre cada alarma en su propia transacción, y savepoint con reintento en trapd. Introducido por ADR-091 |
| C | Media | `holding.inferred()` acepta los umbrales guardados si **cualquier** regla los tiene (`holding.py:60-63`) | **Reproducido:** alarma sin criterio guardado, regla relajada, otra con los umbrales antiguos: con −19,5 dBm escribe «recuperación confirmada por sondeo». Solo alarmas anteriores a ADR-091 y con dos reglas de iguales umbrales. Su corrección (comparar solo con la regla actual) rompería las alarmas que bajaron de severidad; comparar con la regla de apertura |
| D | Media | Sin reglas vigentes y lectura que cumple: la pantalla anuncia cierre «sin que conste una recuperación» y el evaluador escribe recuperación confirmada (`condition.py`, rama sin reglas) | **Reproducido.** La decisión del evaluador sigue ADR-091; el texto previo es el erróneo |
| E | Baja | Una regla desactivada en otro ámbito hace decir «se desactivó la regla» (`holding.py:66-70,100-101`) | Reproducido solo en la función `holding.changes`, no de extremo a extremo |
| F | Baja | `update_last` no impide que una lectura más antigua pise una posterior (`series.py:88-103`) | Reproducido en la función. **No alcanzable** con el planificador actual (reserva cada ítem mientras está en curso; los shards separan nodos): requeriría dos pollers con el mismo shard |

## Qué significa para las correcciones 1 a 7

| Corrección | Revisor | Contraste |
|---|---|---|
| 1 motivo ante cambios de reglas | Afirma que cumple; informa C, D y E | Con las excepciones C, D y E |
| 2 rótulo de actividad | Sin hallazgo | Sin hallazgo nuevo |
| 3 lectura posterior al trap | La da por resuelta | Sin hallazgo nuevo |
| 4 segunda caída | Sin hallazgo propio | **No garantizada** mientras exista B |
| 5 linkUp como aviso | Sin hallazgo | Sin hallazgo nuevo |
| 6 identidad de interfaz | Informa A | Introduce A |
| 7 texto de la óptica | La da por coherente; afirma que la distancia es siempre positiva | Esa afirmación no considera el abierto 9; límite ya conocido en ítems desactivados o no revisados |

«Sin hallazgo» no equivale a verificado. **Equipo real:** latencias y ráfagas, pérdida UDP, comportamiento de traps por fabricante,
estabilidad del ifIndex, potencia óptica en el límite, relojes entre aplicación y base.

## Corrección de A a D (2026-11-29)

Autorizada por el usuario en el orden B, A, C, D. E y F no se tocaron; 8 a 10 siguen abiertos. Sin migración, versión ni bundle.

| # | Commit | Qué cambia | Prueba (`test_alarm_lifecycle.py`) |
|---|---|---|---|
| B | `2c470e5` | El evaluador cierra cada linkDown en su propia transacción, tras confirmar la pasada; el receptor usa un savepoint por trap, reintenta una vez y no confirma ni recuerda lo no guardado | `a_batch_in_the_opposite_order…` (con el código anterior: `deadlock detected`), `a_failing_trap…` (1 y 2 fallos; 0 guardados antes) |
| A | `c1276ca` | El linkUp del mismo ifIndex cierra, como aviso, una alarma abierta sin conocer la interfaz; la lectura sigue sin cerrarla; la pantalla lo dice | `a_fall_older_than_the_catalog…` (fallaba antes) |
| C | `1ac8b26` | Criterio inferido solo si la regla que sostiene la alarma es la de apertura y sigue igual (las de estado, sin umbrales); si no, «no consta el criterio» | `an_old_alarm_…`, `an_old_state_alarm…` |
| D | `50fef9c` | Sin reglas vigentes, la pantalla anuncia el cierre que el evaluador escribirá | `without_rules_the_screen_announces…` |

Cambio respecto de antes: una alarma numérica anterior a ADR-091 que ya cambió de regla se cierra como «no consta el criterio», aunque se
haya recuperado.

### Resultados sobre `50fef9c`

- **Suite: FALLA**, código 1: **1448 pasadas, 1 fallida**, 7 omitidas, 7 deseleccionadas (29 min 9 s). Evidencia local
  `dist/proofs/suite-50fef9c/` (`make-test.log` `a7cfdf86…`, `junit.xml` `a42a10ec…`).
- **Fallida:** `a_batch_in_the_opposite_order_of_the_evaluator_loses_nothing`. **Causa confirmada:** la prueba supone que el evaluador
  llega a la fila bloqueada en 0,5 s; retrasándolo 1 s de forma temporal falla con la misma aserción. Llegando tarde, agrupar la caída del
  puerto 3 es el comportamiento correcto, y en esa corrida el cruce no llegó a ejercitarse. Aislada sin retraso: 5 de 5.
- **Segundo defecto de la misma prueba:** su `UPDATE alert SET state = 'active'` no filtra por nodo y reactiva todas las alertas de
  `ztnms_test`. Hoy no queda ninguna abierta ahí; la base de desarrollo no se toca.
- **Recorrido aislado** (`scripts/test_alarm_cycle.sh`): 36 comprobaciones, **0 fallos**, sin errores ni interbloqueos en los registros.
  No fuerza el cruce entre receptor y evaluador. Evidencia `dist/proofs/alarm-cycle-50fef9c/`.
- **Desarrollo no se actualizó** (sigue con el código anterior a A–D). #382 idéntica.

### Cierre sobre `82bbc27` (2026-11-30)

La prueba fallida se corrigió (solo pruebas) y `make test` pasa: 1449 pasadas, 0 fallidas, 7 omitidas. Una corrida anterior sobre el
mismo commit quedó incompleta al terminar la sesión. Desarrollo actualizado y #382 idéntica (`HANDOFF.md`).

## Revisión de A a D sobre `82bbc27` (un solo trabajo, 2026-11-30 UTC)

- Trabajo `job-1796002671274-993286795`, `succeeded`, 10 min 39 s; sin acciones denegadas, escrituras ni comandos. La llamada del puente
  agotó su espera a los 340 s; el mismo trabajo siguió y no se envió otro.
- Copia `reviews/current.4v0BOviW`: 30 archivos; código y pruebas idénticos a `82bbc27`, documentos los de `8e0cd31`.
- **Lectura (según el registro):** 35 lecturas sin errores, todas dentro de la copia. Completos los seis prioritarios. Declara además
  `models.py` 40–142, que **no abrió**. No abrió `worker.py`, `db.py`, `diagnosis.py`, `runner.py` ni `conftest.py`; `brief.py` sin las
  líneas 151–229; `trap_engine.py` solo 1–140 y `loop_incidents.py` solo 1–130.
- Registro fuera de git: `dist/proofs/review-adr-091-abcd/`.

| Punto | Revisor | Contraste |
|---|---|---|
| B1 transacciones | Cumple | Cumple (código y prueba): el evaluador cierra cada linkDown en su transacción y la pasada principal no escribe esas filas. Su argumento no considera la pasada y no leyó completos `loop_incidents.py` ni `trap_engine.py` |
| B2 reintento | En parte | En parte. Contadores sin revertir al fallar el commit: confirmado, pero **anterior a B** |
| B3 segunda caída | Cumple | **En parte** (G7, G8) |
| B4 lote y duplicados | Cumple | **En parte** (G3): un fallo del trap no descarta el lote ni duplica filas |
| B5 prueba del bloqueo | En parte | En parte: cubre un solo orden (el receptor toma la fila primero) |
| A | Cumple | Cumple en cómo se cierra; queda G8 |
| C | Cumple | **No cumple** (G1) |
| D | En parte | **No cumple** en dos caminos (G2, G4) |

### Hallazgos nuevos contrastados (distintos de E, F y 8 a 10)

Reproducidos con sondas temporales sobre `ztnms_test`, salvo indicación. Sin corregir.

| # | Sev. | Hallazgo (líneas de `82bbc27`) | Origen |
|---|---|---|---|
| G1 | Media | Alarma crítica antigua: si después se relaja la regla inferior que también la sostenía, se escribe «recuperación confirmada por sondeo» (abrió con warning cierra en −19; relajada a −29; lectura −27). La misma secuencia en una alarma nueva escribe cambio de configuración. `holding.py:54-66` comprueba solo la regla de apertura | Anterior a C, que no lo cubre. No lo informó el revisor |
| G2 | Media | Alarma de nodo con su regla desactivada: Inicio dice «Sigue sin respuesta» y la pasada siguiente la cierra por cambio de configuración, sin anuncio (`condition.py:463-472`, `reach.py:173`) | Anterior; D solo cubrió alarmas de ítem. No lo informó |
| G3 | Media | Un fallo dentro de una regla de trap del operador se absorbe en su savepoint (`trapd.py:408-421`): no se reintenta, el inform se confirma y la retransmisión se descarta como duplicada. La correlación de loops (`399-407`) tiene la misma forma (solo lectura) | Anterior. No lo informó |
| G4 | Media | Alarma antigua sin criterio, reglas intactas: la pantalla dice «La configuración cambió… no cumple el criterio anterior»; ni consta un cambio ni se conoce el criterio (`condition.py:397-402`). Lo escrito es «no consta el criterio» | ADR-091; C lleva más alarmas a este caso. No lo informó |
| G5 | Baja | Si falla el commit del lote se pierden sus traps (comprobado: 0 guardados, nada confirmado) y `trusted`, `events` y `alerts_opened` quedan contados (`trapd.py:187-192`) | Anterior (el revisor lo atribuye a B; en `fc4f3c4` ya ocurría) |
| G6 | Baja | Texto de cierre por linkUp con la frase repetida (`condition.py:173`). Confirmado leyendo | ADR-091, anterior a A–D. Del revisor |
| G7 | Baja | Mientras el evaluador espera la fila, el sondeo guarda «down» sin trap: cierra igual con la lectura «up» anterior (`evaluator.py:410-432`; no relee el ítem). Ventana corta | Anterior. No lo informó |
| G8 | Baja | Tras descubrirse la interfaz, otra caída abre una segunda alarma del mismo puerto y la sin nombre solo cierra por linkUp o a mano. La prueba `a_fall_older_than_the_catalog…` lo fija; el revisor afirma que no pueden coexistir | Resto del hallazgo A original |

**Equipo real o ejecución:** ráfagas y pérdida UDP, orden y hora de los traps por fabricante, estabilidad del ifIndex, relojes, caída de
la base a mitad de un lote.

## Corrección de G1, G2, G4 y G3 (2026-11-30)

Autorizada por el usuario. G5 a G8, E, F y 8 a 10 siguen abiertos. Sin migración, versión ni bundle. Sin revisión externa.

| # | Commit | Qué cambia | Prueba (`test_alarm_lifecycle.py`) |
|---|---|---|---|
| G1 | `11e31e5` | Alarma numérica anterior a ADR-091: no hay criterio verificable si es crítica o si hay una regla inferior de su sentido | `an_old_critical_alarm_does_not_forget…` (relajada y desactivada) |
| G2 | `04e5e93` | Alarma de nodo sin reglas vigentes: Inicio, chat y diagnóstico anuncian el cierre que se va a escribir | `a_node_alarm_without_rules_announces…` |
| G4 | `04e5e93` | La pantalla usa la misma función que el evaluador (`closing_reason`) y cita el motivo literal; solo dice «La configuración cambió» si consta un cambio | `an_old_alarm_without_a_criterion_announces…` |
| G3 | `f013dae` | Si falla una regla o la correlación se reintenta el trap entero; si vuelve a fallar se guardan el trap y su alarma de enlace, no se confirma el inform y la retransmisión ejecuta solo lo pendiente. Una regla aplicada después de una recuperación posterior no abre alarma | `a_follow_up_that_fails_once…`, `…keeps_failing…`, `a_rule_applied_late…` |

Antes de corregir, las pruebas nuevas de G1 a G4 fallaban; la del caso tardío falló con el reintento ya escrito. Pasaron `make lint` y
las pruebas de alarmas, traps, Inicio y asistente (310, antes del ajuste del caso tardío; después, 74 de traps y ciclo).

**Cambios de comportamiento:** ninguna alarma numérica **crítica** anterior a ADR-091 se cierra como recuperación confirmada (tampoco
si se recuperó), ni una de aviso con una regla informativa por debajo.

**Límites que quedan:**
- G1: una regla informativa eliminada o desactivada bajo una alarma antigua de aviso no deja rastro y no se detecta. Una alarma antigua
  que sigue en infracción adopta como criterio las reglas vigentes en esa evaluación.
- G3: lo pendiente vive en memoria durante la ventana de deduplicación (mínimo 60 s). Un trap sin confirmación (no inform) no se
  retransmite: se reintenta una sola vez. Tras reiniciar el receptor o pasada la ventana, una retransmisión se guarda de nuevo. Si no se
  pueden **cargar** las reglas al empezar el lote, el trap se confirma sin evaluarlas (comportamiento anterior).

### Suite sobre `f013dae`

- **FALLA**, `make test` código 2: **1462 pasadas, 1 fallida**, 7 omitidas, 7 deseleccionadas (29 min 12 s). Evidencia local
  `dist/proofs/suite-f013dae/` (`make-test.log` `92045481…`, `junit.xml` `d0003f82…`).
- **Fallida:** `test_poller.py::test_counter_wrap_reset_and_reboot_over_polls`. Ni la prueba ni el poller cambiaron desde `82bbc27`.
- **Causa:** la prueba exige que entre las dos consultas pasen como mucho 1,105 s y solo duerme 1,05 s. En la suite pasaron 1,108 s.
  Aislada falló 3 de 15 veces; alargando la espera a 1,12 s en una copia temporal falla con la misma aserción. Sin corregir.
- Al repetir, `zt-lab-neo4j` consumía 238 % de CPU; no se comprobó que influya.
- `test_alarm_lifecycle.py`: 48 pasadas. **Desarrollo no se actualizó** (sigue con la imagen de `82bbc27`).

### Cierre sobre `2bd9823` (2026-11-30)

La prueba del poller se corrigió (solo pruebas) y `make test` pasa: 1463 pasadas, 0 fallidas, 7 omitidas. Desarrollo actualizado,
`/health/ready` 200 y #382 idéntica antes y después (`HANDOFF.md`). Sin revisión externa de G1 a G4.

