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

## Protocolo de una hora con fallos parciales

Desde el checkout de desarrollo, con PostgreSQL accesible localmente y la
imagen de laboratorio `zt-lab/snmpsim:1.2.2` preparada:

```bash
ZTNMS_DB_HOST=127.0.0.1 ZTNMS_POLLER_SHARD=0/1 \
ZTNMS_POLLER_MAX_INFLIGHT=50 ZTNMS_POLLER_TIMEOUT_S=3 ZTNMS_POLLER_RETRIES=1 \
.venv/bin/python scripts/bench_poller.py \
  --nodes 50 --items 16 --interval 60 --cycles 60 --timeout-nodes 5 \
  --out /tmp/zt-poller-m6-hour.md
```

- 800 ítems: 16 valores numéricos de cada grabación, tratados como gauges
  para medir una lectura y escritura por ítem sin baselines de contadores.
- 45 destinos responden por SNMP v2c y los cinco últimos se asignan a IP sin
  agente. El 10 % corresponde a destinos fijos con timeout previsto.
- Capacidad teórica en una hora: 43.200 muestras de los respondedores y
  4.800 lecturas de ítem de destinos sin agente. El planificador calcula el
  siguiente vencimiento a partir de la última lectura, por lo que las
  rondas reales pueden diferir de las teóricas.
- Base de datos temporal con nombre aleatorio en el PostgreSQL de desarrollo.
  Red Docker exclusiva del ensayo (`172.31.29.0/24`) y contenedor propio.
  Los contadores de PostgreSQL corresponden a la base temporal. El servidor
  y el hardware siguen compartidos con desarrollo.
- Host del ensayo iniciado el 19 de noviembre de 2026: Ubuntu 22.04.5 LTS,
  Xeon E5-2696 v4, 32 CPU lógicas accesibles, 34,4 GiB de RAM y Python 3.12.16.
  CPU y RSS del informe corresponden al proceso del poller en el ensayo.

La tabla `sample` es la referencia para el volumen persistido. En la corrida
de noviembre, el recolector volcó los contadores cada tick de dos segundos,
mientras el worker normal vuelca cada 60 s. El volcado puede perder trabajos
que terminan mientras se espera el commit, porque el acumulador se sustituye
después del `await`. Por eso los errores y los tiempos derivados de
`poller_cycle` describen la telemetría registrada y pueden subcontar. Esa limitación afecta el informe histórico. El poller actual cambia de
acumulador antes de escribir la ventana, conserva los trabajos que terminan
durante la escritura y repone los contadores si falla antes de confirmar.
El desfase de cadencia sigue pendiente de un nuevo ensayo.

## Resultado de una hora, 19 de noviembre de 2026

El ensayo finalizó con código **0** en **60,2 min**. La configuración fue la
del protocolo anterior. El objetivo de sostener el intervalo de 60 s sin
atraso quedó pendiente.

| Medición | Resultado |
|---|---:|
| Muestras persistidas / teóricas | 31.760 / 43.200 (73,5 %) |
| Muestras registradas en `poller_cycle` | 15.824 |
| Errores de ítem registrados / intentos teóricos a destinos sin agente | 3.328 / 4.800 |
| Estado final en destinos con agente | 720 ítems sin error |
| Estado final en destinos sin agente | 80 ítems sin respuesta |
| Atraso máximo registrado / mediana de máximos por ventana | 20,9 s / 9,4 s |
| CPU media de un núcleo / RSS máxima | 35,4 % / 337 MB |
| Crecimiento de la base temporal / interbloqueos registrados | 4.292.608 bytes / 0 |

El informe original mostró 15.534 ms como media no ponderada de las
ventanas registradas. El script actual pondera las ventanas por trabajos.
El informe original no conserva las filas necesarias para recalcular esa
media. El recuento persistido ya refleja el desfase de la cadencia aunque
se corrija la pérdida de telemetría.

## Separación de fases en el laboratorio

Ejecute desde la raíz con el stack de desarrollo y `zt-lab-topo` activos.

```bash
.venv/bin/python lab/scripts/measure_poller_phases.py > /tmp/zt-poller-phases.json
```

La medición utiliza tres agentes SNMP del laboratorio (PE-RAN-LAB1,
PE-RAN-LAB2 y CSG-ATN-LAB-TXL03) y el destino sin agente `172.31.10.118`.
Lee un `ifOperStatus` por nodo más sysUpTime. Usa una base temporal
exclusiva, conserva el bloqueo de simulador durante toda la corrida y
no cambia enlaces ni claves. Encola cinco tandas de cuatro trabajos
para cada cupo de concurrencia (1 y 4), con el destino mudo primero,
timeout configurado de 3 s y cero reintentos. Fuerza que los ítems venzan
en cada tanda para separar las fases del efecto del intervalo de 60 s.

- **Espera:** desde la creación de la tarea hasta entrar al lector.
  Incluye despacho y semáforo. El atraso previo al planificador queda
  en la métrica de lag existente.
- **Lectura:** desde entrar al lector hasta obtener `Reading`. Incluye
  preparación y cierre del cliente y tiempo de respuesta o agotamiento.
  La interpretación queda fuera de esta fase y dentro de `duration_ms`.
- **Persistencia:** la llamada a `store` con la escritura de muestras
  y estado, notificación transaccional, commit y cierre de sesión.

La corrida terminó con código **0**, 40 trabajos y 30 muestras
persistidas. Diez trabajos agotaron la espera de respuesta SNMP.
Medianas en milisegundos en la tabla. El detalle por trabajo conserva
los tiempos sin agrupar en `/tmp/zt-m16-phases/jobs.json`.

| Cupos | Resultado SNMP | Trabajos | Espera | Lectura | Persistencia |
|---:|---|---:|---:|---:|---:|
| 1 | Responde | 15 | 4.238,06 | 561,00 | 14,82 |
| 1 | Sin respuesta | 5 | 0,07 | 3.586,25 | 17,90 |
| 4 | Responde | 15 | 163,00 | 1.961,65 | 12,47 |
| 4 | Sin respuesta | 5 | 0,06 | 5.052,74 | 16,27 |

El cupo único puso las lecturas válidas detrás del destino sin
respuesta. Con cuatro cupos bajó la espera y creció el tiempo dentro
del lector. El reloj mide tiempo de pared de toda la fase bajo
concurrencia, por lo que la mediana del lector puede superar el timeout
configurado del protocolo. Este ensayo no separa tiempo del agente,
procesamiento local y contención del simulador. Tampoco mide cadencia
sostenida ni dimensionamiento en producción.

### Línea base con vencimientos naturales

```bash
.venv/bin/python lab/scripts/measure_poller_phases.py --sustained-seconds 135 > /tmp/zt-poller-sustained.json
```

Utiliza los mismos cuatro destinos, cuatro cupos, intervalo de 60 s y el
tick normal de producción. A diferencia del ensayo por tandas, nunca
reinicia `last_polled_at`. El guion espera los trabajos pendientes
antes de leer el tiempo de las muestras persistidas por IP.

La ejecución de 135 s terminó con código **0**. Programó 12 trabajos,
recibió 9 respuestas válidas y persistió tres muestras por cada agente
SNMP. El destino sin agente no generó muestras.

| IP del laboratorio | Primer intervalo | Segundo intervalo |
|---|---:|---:|
| `172.31.10.110` | 61,736 s | 62,265 s |
| `172.31.10.111` | 61,733 s | 62,254 s |
| `172.31.10.113` | 61,731 s | 62,257 s |

El exceso observado sobre 60 s estuvo entre 1,731 y 2,265 s en esta
muestra breve de seis intervalos. El ensayo aporta una línea base
para una comparación bajo carga. Separar despacho, lectura y
persistencia sigue siendo importante si cambia el conjunto de nodos.
Evidencia por muestra y por trabajo en `/tmp/zt-m16-phases/sustained.json`.

## Ensayo escalonado M16

Desde el checkout con la imagen local del simulador, las grabaciones
del laboratorio y la configuración de PostgreSQL de desarrollo.
Mantener un solo benchmark activo. Evitar recorridos que cambien el
simulador compartido o produzcan carga de discovery durante la medición.

```bash
mkdir -p /tmp/zt-m16-staged
.venv/bin/python -u scripts/bench_poller.py --nodes 8 --live-lab --items 16 --interval 60 --cycles 15 --out /tmp/zt-m16-staged/08-live.md
.venv/bin/python -u scripts/bench_poller.py --nodes 25 --timeout-nodes 2 --items 16 --interval 60 --cycles 15 --out /tmp/zt-m16-staged/25-sim.md
.venv/bin/python -u scripts/bench_poller.py --nodes 50 --timeout-nodes 4 --items 16 --interval 60 --cycles 60 --out /tmp/zt-m16-staged/50-sim.md
```

El benchmark abre una base con nombre único por etapa en el PostgreSQL
local y la retira al cerrar. La primera etapa lee los ocho destinos de
`lab/topo/generated/nodes.conf` sin modificar su estado ni la base de
la demo. Las etapas de escala repiten las grabaciones con IPs distintas
en la red temporal del benchmark. Los destinos sin agente no reciben
procesos de simulación. No hay SSH, Telnet ni SNMPv3 en este perfil.
Cada nodo tiene 16 OIDs numéricos de su grabación tratados como valores
directos para aislar la recolección de la lógica de tasas. El poller
pide además sysUpTime y agrupa hasta 20 OIDs en cada GET SNMP v2c.

El reloj real lleva el vencimiento a 60 s. La primera consulta vence
al iniciar y puede coincidir con el arranque de las bibliotecas. Cada
etapa genera un resumen JSON, un registro por trabajo y otro de recursos
cada ~30 s. La cadencia mide diferencias entre muestras del mismo ítem.
El retraso usa el máximo de vencimiento de ítem observado por trabajo.
La cola es la de trabajos admitidos que aún no han adquirido un cupo.
La diferencia entre intentos teóricos e intentos registrados se informa
por separado de los errores. Los vencimientos se reprograman desde la
última consulta, por lo que esa diferencia es una brecha de la cadencia
objetivo, no un contador interno de descartes.

Las medidas de fases salen del poller real. El muestreo de Docker
incluye PostgreSQL de desarrollo y el simulador correspondiente.
El primero puede recibir actividad de otros servicios de desarrollo.
El simulador de ocho nodos también atiende a la demo. PostgreSQL reporta
contadores de la base temporal. La presión de I/O es la del host.
El ensayo se detiene si el disco libre baja de 10 GiB, la RAM disponible
baja de 4 GiB o la carga de un minuto excede el doble de las CPU lógicas.
El código 2 indica una guarda activada o menos del 90 % de las muestras
teóricas de destinos que responden. Revisar recursos y errores antes de
pasar a la etapa siguiente. Esta carga mide el poller SNMP, sin
representar mezcla de protocolos, failover ni 1.000 nodos.
