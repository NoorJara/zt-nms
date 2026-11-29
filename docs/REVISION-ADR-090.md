# Revisión del ciclo de las alarmas (ADR-090, commit `9caf10a`)

Para Antigravity, en lectura. Estado: **hecha** (2026-11-28, copia `d9e36ee`). Resultado al final. **Hallazgos 1 a 7 corregidos en desarrollo** (2026-11-29, ADR-091, estado por hallazgo abajo);
8 a 10 abiertos. El código de la corrección **no ha tenido revisión de Antigravity**.

**Archivos del cambio:** `core/alert_rules.py` (`decide`), `modules/alerting/{evaluator,trapd,condition}.py`,
`modules/ai/{brief,diagnosis,chat,reach,analysis}.py`. También leen el resultado: `core/{dashboard,alert_query}.py` y
`modules/ai/{tools,alerts_view,briefing,mcp_tools}.py`. Escriben las lecturas: `modules/poller/runner.py`, `core/series.py`,
`modules/discovery/status.py`.

## Decisión (ADR-090)

Solo la evidencia cierra una alarma: una lectura pasada el límite de recuperación, una respuesta del nodo posterior a la apertura, o
una lectura «up» del puerto posterior al último linkDown. El silencio y los errores no abren ni cierran. Un ítem que deja de
monitorearse cierra su alarma con ese motivo, y no es una recuperación. Una duración mínima exige dos lecturas.

## Casos a revisar

1. **RX −19,5 dBm** con apertura bajo −20 y recuperación en −19 o más. Se espera que Inicio y el chat expliquen: «La RX mejoró a
   −19,5 dBm. Faltan 0,5 dB para cerrar la alarma». Comprobar que texto, severidad actual y decisión del evaluador coincidan.
2. **Cierre por recuperación frente a cierre por desactivación del ítem:** qué motivo queda guardado y qué leen después el historial,
   Inicio y la IA. Solo una lectura válida que cumpla el criterio permite afirmar que el puerto se recuperó.
3. **Pérdida de telemetría:** timeout, credencial rechazada e intervalo sin muestras explicados con la última observación válida, y
   coherencia de «Nodo sin respuesta» con la evidencia.
4. **Trap linkDown:** la lectura que cierra debe ser posterior al trap y del mismo nodo e interfaz.

## Invariantes

1. Ni el silencio ni un error de lectura abren o cierran una alarma.
2. «Nodo sin respuesta» solo se cierra si la última consulta de estado respondió después de la apertura (compara
   `mon_last_ok_at` con `opened_at`, que pone la base de datos: supone relojes iguales entre app y base).
3. Una alarma de linkDown solo se cierra por linkUp, por una lectura «up» posterior al último linkDown o a mano. Un linkDown repetido
   dentro de la ventana de deduplicación no actualiza `last_seen_at`.
4. La condición que muestran Inicio y el chat usa las mismas reglas y frescura que el evaluador, y no escribe.

## Evidencia existente (datos sintéticos; agente SNMP simulado)

- `make test` sobre `9caf10a`: código 0, 1410 pasadas, 0 fallidas, 7 omitidas, 7 deseleccionadas (registro local fuera de git,
  `dist/proofs/suite-9caf10a/`; no va en la copia).
- Recorrido `scripts/test_alarm_cycle.sh` (discovery, poller, evaluador, trapd y web reales): 0 fallos en la segunda corrida; la
  primera tuvo 1 por una expectativa del recorrido. Textos literales: `docs/capturas/ciclo-alarmas/recorrido.json`. Usó los límites
  del transceptor simulado (aviso −20/−19, crítica −23/−22).
- Pruebas: `tests/integration/test_alarm_lifecycle.py`.

## Resultado (2026-11-28)

- **Trabajo:** `job-1795919423167-960979637`, `succeeded`; un solo envío por el puente (`pilot.sh consult`, Codex como intermediario),
  rol `tester`, sobre `reviews/current.iu1jAkjA`. Lectura declarada de 23 de los 35 archivos de la copia; no leyó, entre otros,
  `ai/{analysis,tools,alerts_view,briefing,mcp_tools}.py` ni `trap_engine.py`/`loop_incidents.py`. Sin pruebas ni comandos. La copia
  quedó igual al árbol.
- **Contraste:** Claude verificó los hallazgos con sondas temporales contra `ztnms_test` (no quedan en el repositorio). Registro fuera de
  git en `dist/proofs/review-adr-090/` (`antigravity-output.txt`, `probe.py.txt`, `probe-output.log`).
- «Reproducido» = sonda que muestra el comportamiento; «lectura» = solo leyendo el código.

| # | Sev. | Hallazgo (líneas de `d9e36ee`) | Efecto para el operador | Corrección mínima propuesta | Origen / verificación |
|---|---|---|---|---|---|
| 1 | Alta | Cambiar la regla cierra como recuperación: `core/alert_rules.py:145-157`, `evaluator.py:421` | RX en −24 dBm con las reglas «baja» desactivadas: «Se recuperó: −24 dBm», historial «volvió a su rango normal» | No resolver como recuperada si la regla que la sostiene ya no está o cambió su límite: dejarla abierta diciendo por qué, o cerrar con motivo «cambió la regla» | Antigravity (alta); reproducido (desactivar). Borrar o relajar: lectura |
| 2 | Alta | Actividad de Inicio rotula «Recuperación» todo cierre automático: `core/dashboard.py:285-287` | Un ítem desactivado figura como «Recuperación» | Rotular así solo los motivos de `condition.RECOVERY_REASONS` (sin linkUp, ver 5); el resto «Cierre». La propuesta de Antigravity (excluir un motivo) deja fuera el silencio de loop | Antigravity (alta); reproducido (desactivación) |
| 3 | Alta | La marca de la lectura es posterior a la lectura: `poller/runner.py:662,673`, `evaluator.py:356` | Un «up» leído antes de la caída cierra la alarma del linkDown | Usar `job.trace.started_at` como hora de la lectura (o guardarla aparte y comparar con ella) | Antigravity (media); reproducido |
| 4 | Alta | Un segundo linkDown dentro de la ventana (30 s) tras cerrarse por lectura se descarta: `alerting/trapd.py:272-280` | La nueva caída no abre alarma por trap; solo la vería el poller si sigue caído | No deduplicar un linkDown cuando no hay alarma abierta para esa interfaz | Claude (introducido por ADR-090); reproducido |
| 5 | Media | linkUp se cuenta como recuperación sin lectura: `condition.py:24-29,133-134` | «Se recuperó … (llegó el trap linkUp)» | Decir «Cerrada por el trap linkUp; ninguna lectura lo confirma». Mismo criterio para traps de recuperación de reglas y loop | Claude; reproducido (linkUp) |
| 6 | Media | El puerto se empareja solo por ifIndex: `evaluator.py:91-112` | Tras renumerarse, la lectura de otra interfaz cierra la alarma | Exigir además `component.key == detail.interface` | Claude (Antigravity lo dio por correcto); reproducido cambiando el componente |
| 7 | Media | No dice cuánto falta ni la severidad actual: `condition.py:216-225`, `brief.py:78-83` | Se lee «cierra con −19 dBm o más», no «Faltan 0,5 dB»; el resumen de Inicio no dice aviso o crítica; decimales con punto | «La RX mejoró a −19,5 dBm. Faltan 0,5 dB para cerrar la alarma» + severidad actual | Antigravity (lo señaló sin clasificarlo) y Claude; reproducido |
| 8 | Baja | Título y umbrales guardados no siguen la severidad: `service.py:121`, `alert.html` | Alarma en aviso titulada «(alarm-low)» | Mostrar junto al título la regla que la sostiene (sin reescribir la apertura) | Antigravity; visto en `recorrido.json` |
| 9 | Baja | Redondeo: un límite no entero + 1 dB puede dejar abierta una lectura igual al cierre (`-24.990000000000002 < -24.99`) | «Cierra con −24,99 o más» leyendo −24,99 | Redondear valor y límites a una precisión fija antes de comparar | Claude; solo aritmética, no de extremo a extremo |
| 10 | Baja | Una consulta fallida segundos después de una válida dice «no hay una lectura reciente»: `condition.py:155-170` | Texto inexacto | «La última consulta falló; última lectura válida …» | Claude; visto en `recorrido.json` |

**Caso 3, sin defecto de cierre:** timeout y huecos no abren ni cierran, y se muestra la última lectura válida. Una credencial rechazada
no abre «Nodo sin respuesta» y no cierra la ya abierta (se dice «sin una respuesta válida»). Probada solo con el error inyectado en
`test_alarm_lifecycle.py`; el recorrido SNMP no la ejercitó.

**Requiere equipo real:** carrera trap/sondeo con latencias reales y flapping; estabilidad del ifIndex; cómo responde cada equipo a una
credencial errónea; límites reales de transceptor. Aparte, en un despliegue: relojes de aplicación y base (no depende del reloj del
equipo).

## Estado tras la corrección (2026-11-29, `d2ff9e4`…`54b580b`)

| # | Estado | Commit | Prueba de regresión (`test_alarm_lifecycle.py`) |
|---|---|---|---|
| 1 | Corregido | `d2ff9e4` | `relaxing_the_threshold…`, `replacing_the_default_rule…`, `disabling_one_side…`, `deleting_the_rule…`, `a_reading_that_meets_the_criterion…` |
| 2 | Corregido | `d2ff9e4`, `54b580b` | las anteriores (rótulo de actividad), `deactivating_the_item…`, `test_alert_closure.py`, `test_web_alerts.py` (ficha) |
| 3 | Corregido | `4fd9667` | `a_reading_asked_before_the_trap_and_stored_after_it_closes_nothing` |
| 4 | Corregido | `4fd9667` | `down_recovered_down_again_within_the_window_and_repeats_grouped` |
| 5 | Corregido | `d2ff9e4` | `a_link_up_trap_is_a_notice_until_a_reading_confirms_it`, `test_alarm_brief.py` (trap de regla) |
| 6 | Corregido **hasta donde lo sabe el catálogo** | `4fd9667` | `a_reused_ifindex_keeps_the_alarm_and_is_said` |
| 7 | Corregido; sin severidad ni distancia en alarmas de ítem desactivado o no revisadas (p. ej. #382) | `389019d` | `home_and_chat_say_the_rx…`, `a_reading_exactly_at_the_limit…` |
| 8 | **Abierto**: el título y «Umbral al abrir» siguen siendo los de la apertura; «por qué se abrió» sí nombra la regla actual | — | — |
| 9 | **Abierto**: sin redondeo antes de comparar con límites no enteros | — | — |
| 10 | **Abierto**: tras un fallo inmediato sigue diciendo «no hay una lectura reciente» | — | — |

Ajuste del recorrido (`56b18c3`): motivo de configuración cortado a 120 caracteres y recuperación de linkDown sin decir qué consulta
la confirmó.
