# Resiliencia en el laboratorio

Generado 2026-11-18 20:57 UTC en `ia-rag` (stack de desarrollo + laboratorio simulado, no producción).

- ✅ the live stack is ready (/health/ready 200)
- ✅ the simulated lab (zt-lab-snmpsim) is healthy
- ✅ the live worker identified and discovered the 5 lab nodes (Huawei, Cisco, Raisecom, Ericsson, generic)
- ✅ base + UP interfaces activated on them (415 items)
- ✅ the live poller collects samples of the activated items
- ✅ zt-poller restarted and is healthy
- ✅ collection resumed after the poller restart
- ✅ no item stayed silent more than 2 intervals across the restart (largest silence 304 s, 154 items, interval ≤ 300 s)
- ✅ no duplicated samples after the restart
- ✅ /health/ready returns to 200 after the database restarted
- ✅ collection resumed by itself after the database restart (no manual action)
- ✅ the outage opens alerts (nodes down / no data)
- ✅ nodes are shown as down (2 of 5)
- ✅ the simulated lab is back
- ✅ collection resumes by itself after the outage
- ✅ the nodes return to up
- ✅ the outage alerts resolve by themselves on recovery
- ✅ the resolution is recorded (history kept)
- ✅ «Respaldar ahora» produced a dump (zt-backup-20261118-205701-26316-manual.dump)
- ✅ the restored copy has the inventory (live [6, 2, 958, 441, 3] · restored [6, 2, 958, 441, 3]: nodes, sites, catalog, monitored, users)

## Tiempos de recuperación medidos (segunda corrida, 20/20)

Intervalo habitual de los ítems activados: **300 s** (415 ítems en 5 nodos: Huawei, Cisco, Raisecom, Ericsson, Linux). Las muestras se evalúan **según el intervalo de cada ítem**, no por
el total de ítems: un ítem de 300 s produce una muestra cada 5 min. Tiempos tomados de la hora de arranque de cada contenedor y de la tabla `sample`/`alert`/`event`:

| Evento | Qué pasó | Tiempo |
|---|---|---|
| Reinicio de `zt-poller` (21:12:15) | primera muestra nueva a los **46 s**; 86 ítems con muestra en los primeros 5 min; el mayor silencio de un ítem fue **304 s** (un intervalo): no se perdió ninguna ronda ni hubo duplicados | recolección recuperada en < 1 min |
| Reinicio de PostgreSQL (`zt-db`, 21:18:10) | `/health/ready` volvió a 200 solo; primera muestra a los **51 s**; sin acción manual | < 1 min |
| Caída del simulador (todos los nodos) | los nodos pasan a «sin respuesta» cuando fallan **dos comprobaciones de estado seguidas** (`ZTNMS_STATUS_CHECK_S`, 300 s): dos nodos se marcaron caídos a los ~7 min (la corrida repuso el simulador en cuanto abrió la primera alerta; los otros tres no habían cumplido sus dos fallos todavía) | **detección 5–10 min** (por diseño) |
| Regreso del simulador (21:26:52) | primera muestra a los **10 s**; nodos y alertas «Nodo sin respuesta» vuelven a UP/resueltas en **≈ 4,9–5,0 min** (la siguiente comprobación de estado); el historial conserva las alertas resueltas | muestras < 1 min · estado ≈ 5 min |
| Respaldo y restauración | «Respaldar ahora» generó el `.dump`; restaurado en una base aparte, los conteos (nodos, sitios, catálogo, ítems, usuarios) coinciden con los de la base viva | — |

**Para decidir:** la detección de un nodo caído tarda hasta ~10 min con el valor por defecto (`ZTNMS_STATUS_CHECK_S=300`, 2 fallos). Si la operación necesita menos, se baja ese valor (mínimo 30 s) a costa de más consultas; es una decisión de operación, no un fallo.
Las corridas siguientes del script imprimen estos tiempos en cada comprobación.
