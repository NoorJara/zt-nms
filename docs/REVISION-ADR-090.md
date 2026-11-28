# Revisión pendiente: ciclo de las alarmas (ADR-090, commit `9caf10a`)

Para Antigravity, en lectura. Estado: **pendiente** (no solicitada todavía; sin push).

**Archivos:** `core/alert_rules.py` (`decide`), `modules/alerting/{evaluator,trapd,condition}.py`, `modules/ai/{brief,diagnosis,chat,reach,analysis}.py`.

**Invariantes a comprobar**
1. Ni el silencio ni un error de lectura abren o cierran una alarma.
2. «Nodo sin respuesta» solo se cierra si la última consulta de estado respondió después de la apertura (compara
   `mon_last_ok_at` con `opened_at`, que pone la base de datos: supone relojes iguales entre app y base).
3. Una alarma de linkDown solo se cierra por linkUp, por una lectura «up» posterior al último linkDown o a mano. Un linkDown repetido
   dentro de la ventana de deduplicación no actualiza `last_seen_at`.
4. La condición que muestran Inicio y el chat usa las mismas reglas y frescura que el evaluador, y no escribe.

**Evidencia:** `tests/integration/test_alarm_lifecycle.py`, `scripts/test_alarm_cycle.sh`, `docs/capturas/ciclo-alarmas/`.
