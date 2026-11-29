# Revisión de ADR-091 (commit `fc4f3c4`)

Para Antigravity, en lectura. Estado: **hecha** en el segundo intento (2026-11-29). **Ningún hallazgo está corregido** (espera revisión
del usuario).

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
