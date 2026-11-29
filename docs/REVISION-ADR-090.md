# Revisión del ciclo de las alarmas (ADR-090, commit `9caf10a`)

Para Antigravity, en lectura. Estado: **solicitada** (2026-11-28; sin push, sobre una copia de solo lectura).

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
