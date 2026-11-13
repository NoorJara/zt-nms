# Poller benchmark (M6)

Generado 2026-11-13 02:23 UTC en `ia-rag` (laboratorio, no producción).

- Nodos simulados: **50** con **237** ítems activos en total (snmpsim, una sesión SNMP v2c por nodo y ronda)
- Intervalo: **60 s**, rondas: **3** (3.0 min)
- Muestras escritas: **711** de ~711 esperadas (100 %);
  errores de lectura: **0**
- Último estado de los ítems: ok: 237
- Atraso máximo (segundos de retraso respecto del vencimiento de un ítem):
  **1.5 s** (mediana 1.5 s)
- Duración media de la lectura de un nodo: **12354 ms**
- Proceso del poller (este benchmark): CPU media **22.8 %** de un núcleo, RSS máx. **230 MB**

El objetivo de M6 es 50 nodos a 60 s sin atraso durante 1 h (`--cycles 60`). Una corrida corta valida
la mecánica y el orden de magnitud; no sustituye a la corrida larga.
