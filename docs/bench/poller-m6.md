# Poller benchmark (M6)

## Preparación del ensayo M16 de 24 horas

La prueba de caché con 1.000 destinos sintéticos controla el máximo de
64 clientes inactivos y verifica 936 expulsiones. No tiene sockets ni
mide CPU o memoria del poller. SNMPv3 conserva su sesión independiente;
la prueba de exclusión no habilita reutilización v3.

El arnés usa la red histórica /24 hasta 100 destinos y una /21 del
bloque de benchmarking para 101–1.000. El plan offline se produce con
`--plan-only`. El preflight activo se hace en tandas de 50 hasta 100 destinos y de 10
para escalas mayores, con un timeout mínimo de 10 s solo en el preflight.
El ensayo usa una red nueva y una base desechable. Por encima de 100
destinos el simulador tiene un límite de 4 GiB y 4 CPU, reparte las
instancias SNMP en procesos de hasta 50 motores y omite los anuncios ARP
de una red recién creada. El tiempo y los reintentos del poller los
controla la configuración original. Para el arranque corto se puede
muestrear el preflight con `--preflight-sample 40` después de
comprobar una vez todos los destinos. La carga del poller no cambia y
el JSON registra cuántos destinos se probaron antes de iniciarla.
No ejecutar varias instancias con la misma red y lock.

Plan reproducible para 1.000 destinos (se comprobó sin arrancar Docker):

```bash
proof=$(mktemp -d)
.venv/bin/python scripts/bench_poller.py --plan-only --nodes 1000 \
  --items 16 --interval 60 --cycles 1440 --timeout-nodes 100 \
  --out "$proof/plan.json"
```

Para el ensayo de aceptación, fijar 1.000 nodos, 16 ítems por nodo,
60 s y 1.440 rondas. Medir primero una población uniforme, luego un
escenario separado con 10 % de destinos sin respuesta. La expectativa
nominal en el primer escenario es 23.040.000 muestras si todos los
ítems de cada ronda producen una muestra válida. Con 100 destinos sin
agente, 20.736.000 muestras de respondedores y 2.304.000 lecturas de ítem
previstas sin respuesta. Registrar renovaciones de sesión, tasa y
antigüedad de muestras, p50/p95/p99 de atraso, errores, CPU/RSS de
poller y simulador, consultas, disco y volúmenes de PostgreSQL.
El operador de laboratorio reserva máquina, espacio y ventana. El
procedimiento siguiente queda preparado para esa ventana. Ejecutar
los escenarios por separado, usando 0 y después 100 en `--timeout-nodes`.

```bash
proof=$(mktemp -d)
ZTNMS_DB_HOST=127.0.0.1 ZTNMS_POLLER_SHARD=0/1 \
  ZTNMS_POLLER_MAX_INFLIGHT=128 ZTNMS_POLLER_TIMEOUT_S=2 ZTNMS_POLLER_RETRIES=0 \
  .venv/bin/python scripts/bench_poller.py --nodes 1000 --items 16 \
  --interval 60 --cycles 1440 --timeout-nodes 0 \
  --out "$proof/poller.md" --exit-file "$proof/exit"
```

El arnés requiere la imagen local `zt-lab/snmpsim:1.2.2`, las
grabaciones de laboratorio y un PostgreSQL de laboratorio en el que
pueda crear y retirar su base temporal.
El informe de RSS incluye el arnés, que guarda cronologías de trabajo
en memoria. Antes de la corrida de 24 h, observar la pendiente de RSS
durante el preflight a 1.000 y dimensionar la memoria del ensayo. La
guía operativa debe separar ese coste del proceso de producción.

### Ensayo corto aislado de 1.000 destinos

Con 1.000 direcciones, un solo proceso del simulador dejó destinos
sin respuesta en el preflight, incluso con tandas menores. El arnés
terminó con código 1 y retiró los recursos en ambos intentos. Con
grupos de 50 motores abrió 1.000 puertos y verificó respuesta de los
1.000 agentes. El límite externo cortó esa corrida antes de medir
muestras: 124 del lanzador y 130 del arnés tras limpieza.

La corrida posterior con preflight de 40 comenzó la recolección de
4.000 ítems con dos rondas a 60 s, concurrencia 128 y timeout 2 s.
Terminó con 1 al agotarse el pool de PostgreSQL (10 + 10),
antes de generar el informe. Hubo timeouts de trabajos. Desde esa
corrida el arnés consulta sus estadísticas por una conexión
independiente. La carga y la configuración del poller quedan intactas.

Al repetir con la conexión independiente, el límite de conexiones se
reprodujo en `Poller.flush_stats`, con salida 1 y limpieza completa.
El rastro parcial registró 256 trabajos admitidos, 153 terminados,
103 sin terminar, 612 muestras contabilizadas por trabajos terminados
y hasta 11,69 s de atraso entre esos trabajos. No hubo informe final
de PostgreSQL ni puntos válidos de CPU/RSS. La meta era 8.000 muestras.

La comparación con cupo 16 completó en 123,81 s y limpió los recursos.
El lanzador salió 143 durante el preflight, pero el proceso siguió y
escribió su código final 2. Guardó **1.180/8.000 muestras (14,75 %)**,
sin errores en los 1.180 ítems completados y con 6.820 ítems de la cuota
nominal sin completar. Atraso p50/p95/p99: 11,68/48,51/51,29 s.
Lectura p95: 9,04 s, con 6,04 s p95 de espera SNMP. CPU media del
arnés/poller: 99,77 % de un núcleo, RSS pico 698,1 MiB. El simulador
usó hasta 1,86 GiB y PostgreSQL tomó 968 KiB adicionales en la base
temporal, sin deadlocks. El umbral del 90 % queda incumplido.

Evidencia local en `dist/proofs/m16-1000-2026-11-23/`. Siguiente paso
de Codex: medir el mismo escenario con shards concurrentes y con
serialización de costes de CPU y espera por fase, manteniendo el
objetivo de cadencia. Usar una corrida corta antes de autorizar la de
24 h. La escala de producción y la de dispositivos reales quedan
pendientes.

### Comparación de cuatro shards con cupo total fijo

Para comparar con el ensayo anterior, mantener la red y las grabaciones
del simulador, PostgreSQL, 1.000 destinos, 4 ítems por nodo, 60 s y dos
rondas. El arnés usa cuatro procesos simultáneos con la regla del
poller `node_id % 4` y cuatro lecturas en vuelo por proceso. Los pools
reparten las 10 conexiones persistentes y las 10 de desborde de la
línea base. El observador usa una conexión aparte como antes.

```bash
proof=$(mktemp -d)
ZTNMS_DB_HOST=127.0.0.1 ZTNMS_POLLER_SHARD=0/1 \
  ZTNMS_POLLER_MAX_INFLIGHT=16 ZTNMS_POLLER_TIMEOUT_S=2 ZTNMS_POLLER_RETRIES=0 \
  .venv/bin/python scripts/bench_poller.py --shards --nodes 1000 \
  --items 4 --interval 60 --cycles 2 --timeout-nodes 0 \
  --preflight-sample 40 --out "$proof/comparison.json" --exit-file "$proof/exit"
```

La comparación usa una base desechable compartida por los cuatro
shards. Los trabajos admitidos, iniciados y terminados se extraen de
sus trazas. La cadencia, las muestras por destino y los duplicados
exactos se comprueban en SQL antes de limpiar. Los máximos RSS de los
procesos se suman como cota superior y pueden ocurrir en instantes
distintos.

| Configuración | Programados | Admitidos / iniciados / terminados | Muestras esperadas / persistidas | Destinos sin muestra |
|---|---:|---:|---:|---:|
| Línea base, 1 × 16 | 2.000 | 295 / 295 / 295 | 8.000 / 1.180 | 797 |
| Shard 0/4 | 500 | 250 / 250 / 250 | 2.000 / 1.000 | 102 |
| Shard 1/4 | 500 | 246 / 246 / 246 | 2.000 / 984 | 106 |
| Shard 2/4 | 500 | 247 / 247 / 247 | 2.000 / 988 | 103 |
| Shard 3/4 | 500 | 248 / 248 / 248 | 2.000 / 992 | 106 |
| Total, 4 × 4 | 2.000 | 991 / 991 / 991 | 8.000 / 3.964 | 417 |

Salida del arnés **2** por cobertura **49,55 %**, con cuatro hijos en
0 y limpieza completa. Hubo cero errores, timeouts, trabajos de
propietario ajeno, solapamientos registrados y duplicados exactos en SQL.
Distribución total de muestras por destino: 417 con cero, 301 con cuatro,
156 con ocho y 126 con doce.

| Medida | Línea base | Shard 0 | Shard 1 | Shard 2 | Shard 3 | Total 4 shards |
|---|---:|---:|---:|---:|---:|---:|
| Cadencia p95, s | 70,91 | 71,74 | 74,30 | 71,86 | 73,01 | 73,00 |
| Atraso p95, s | 48,51 | 42,01 | 41,26 | 41,20 | 40,20 | 41,26 |
| Cola p95, s | 11,32 | 2,23 | 1,98 | 1,97 | 2,41 | 2,07 |
| Preparación SNMP p95, s | 6,34 | 1,60 | 1,56 | 1,81 | 1,80 | 1,67 |
| Espera SNMP p95, s | 6,04 | 0,98 | 0,86 | 1,13 | 0,99 | 1,01 |
| Espera del pool p95, s | 2,08 | 0,61 | 0,66 | 0,52 | 0,56 | 0,57 |
| SQL p95, s | 6,25 | 2,18 | 2,58 | 2,14 | 2,54 | 2,45 |
| CPU, segundos | 123,5 | 110,1 | 109,5 | 110,3 | 110,0 | 440,0 |
| RSS pico, MiB | 698 | 656 | 651 | 656 | 651 | ≤2.615 |
| Máximo activo / espera observado | 16 / 32 | 4 / 8 | 4 / 8 | 4 / 8 | 4 / 8 | ≤16 / ≤32 |

Las bases temporales crecieron 991.232 y 1.564.672 bytes. La corrida de
cuatro shards contabilizó 2.243.582 lecturas de búfer ya en caché frente
a 618.782 en la línea base. No hubo deadlocks. Los cuatro procesos
usaron cerca del 92 % de un núcleo cada uno. Con la espera de red y del
pool reducidas, el límite observado es la capacidad de completar
trabajos con el coste por trabajo de preparación SNMP y SQL. Estos
tiempos pueden incluir espera del event loop; el ensayo no identifica
aún una función de CPU dominante.

**Siguiente comprobación.** Fijar un vencimiento inicial común al
instante de inicio para impedir que la siembra habilite una tercera
ronda para algunos destinos. Instrumentar tick/plan y persistencia
por separado de la preparación SNMP para localizar el coste de CPU.
Repetir solo las dos rondas a cupo 16 y verificar cobertura por destino
antes de considerar 24 h. Resultados en
`dist/proofs/m16-four-shards-2026-11-23/comparison.json`.

### Confirmación del escenario anclado con GET numérico

Commit de ventana `e1e3a82`, optimización `10e4b50`. Se conserva
el comando de cuatro shards de la sección anterior. Añadir
`--profile-cpu` para registrar muestreo de CPU Linux en
`comparison-shard-*.cpu.json`. El límite inferior de la ventana
es inclusivo, el superior exclusivo. El arnés ancla todos los
ítems en PostgreSQL, separa calentamiento y vaciado y rechaza
admisiones fuera de ventana o repetidas para el mismo destino/ronda.

**Diagnóstico.** El primer perfil global cProfile registró acumulados
inválidos en ejecución asíncrona. Se usó para hallar una hipótesis y
se confirmó fuera del event loop con diez instancias nuevas de
`SnmpEngine` y una llamada a `CommandGeneratorVarBinds.make_varbinds`
por motor para el OID numérico `1.3.6.1.2.1.1.3.0`. Los 62,59 s de
CPU medidos con `thread_time_ns` incluyeron 61,48 s en
`add_mib_compiler`, sobre todo la creación del analizador Lark. El
GET numérico v2c evita esa resolución. Mantiene configuración de
acceso, contexto, callbacks y validación de errores. SNMPv3,
GET simbólico, GETBULK y caché de credenciales retienen su recorrido.

La corrida optimizada sin muestreo y la repetición con muestreo
terminaron con **8.000/8.000** y código **0**. En la repetición:

| Shard | Trabajos programados / admitidos / iniciados / terminados | Ítems esperados / persistidos | Cadencia p95 | Atraso p95 | CPU s | RSS pico MiB |
|---|---:|---:|---:|---:|---:|---:|
| 0/4 | 500 / 500 / 500 / 500 | 2.000 / 2.000 | 61,50 s | 2,03 s | 70,65 | 265,3 |
| 1/4 | 500 / 500 / 500 / 500 | 2.000 / 2.000 | 61,27 s | 1,95 s | 70,51 | 265,2 |
| 2/4 | 500 / 500 / 500 / 500 | 2.000 / 2.000 | 61,36 s | 1,87 s | 71,61 | 266,2 |
| 3/4 | 500 / 500 / 500 / 500 | 2.000 / 2.000 | 61,54 s | 2,03 s | 71,66 | 266,1 |
| Total | 2.000 / 2.000 / 2.000 / 2.000 | 8.000 / 8.000 | 61,40 s | 1,97 s | 284,43 | ≤1.062,82 |

Se verificaron las 2.000 parejas únicas de destino y ronda. Cada
destino recibió ocho muestras. Cero errores, timeouts, muestras
duplicadas, trabajos ajenos o solapamientos. Cero trabajos en
vaciado final. Cada shard tiene cuatro cupos y un máximo de cinco
conexiones. El presupuesto global es 10 persistentes más 10 de
desborde. Se observaron hasta 17 conexiones del arnés en la base
temporal, sin agotamiento ni deadlocks. La base temporal creció
2.203.648 bytes. P95 independiente por fase: cola 825 ms,
preparación SNMP 286 ms, checkout 130 ms, SQL 537 ms y commit 128 ms.
Los p95 no se suman.

Cada proceso usó cerca del 59 % de un núcleo en 120 s. En cada
shard, las trazas de CPU muestreado apuntan al arranque de motores
SNMP, principalmente `builder.py:read` y la carga de código MIB a
través de `runpy`. Se observó esa fase en 16.936 de 25.291 muestras de
CPU. El muestreo atribuye códigos ejecutados a fases y trabajo cuando
el contexto está disponible. El tiempo exacto por función se midió
en el microensayo, no se infiere de los p95 de pared. Con cuatro
shards no hizo falta una corrida a ocho.

Con políticas de 300 s, 1.000 destinos y cuatro ítems programarían
3,33 trabajos/s y 13,33 muestras/s en régimen, una quinta parte de
66,67 muestras/s del estrés a 60 s. Es demanda nominal. La prueba
corta no verifica crecimiento sostenido de memoria y colas, ni
representa mezcla de equipos, pérdida o SNMPv3. El ensayo de 24 h
queda pendiente. Evidencia en
`dist/proofs/m16-anchored-numeric-2026-11-23/` y
`dist/proofs/m16-anchored-confirmation-2026-11-23/`.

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

### Resultado comparativo del 21 de noviembre de 2026

Host con 32 CPU lógicas y 34 GiB de RAM. Recolector `449829c` y
benchmark `618cd84`. Cupos SNMP efectivos 500, timeout de 3 s con un
reintento. Las tres corridas fueron secuenciales, con los mismos
intervalos, agrupación y selección de OIDs. El simulador aislado de
las etapas de 25 y 50 arrancó 23 y 46 agentes consultables, respectivamente.
Los demás destinos fueron IP sin agente. Hay grabaciones de equipos
Huawei, Ericsson y Raisecom y fixtures sintéticos de ATN y MINI-LINK.
Los clones aumentan la carga en red y persistencia, sin agregar nuevas
familias ni reproducir el comportamiento dinámico de equipos reales.

| Etapa | Duración | Muestras esperadas de nodos con agente | Muestras | Errores de ítem | Brecha de intentos de todos los nodos | Salida |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 existentes | 15 min | 1.920 | 1.792 (93,33 %) | 0 | 128 | 0 |
| 25 aislados (2 sin agente) | 15 min | 5.520 | 5.008 (90,73 %) | 416 | 576 | 0 |
| 50 aislados (4 sin agente) | 60 min | 44.160 | 36.480 (82,61 %) | 3.136 | 8.384 | 2 |

Todos los errores registrados corresponden a los destinos sin agente.
La etapa de 50 completó la duración y salió 2 por cobertura teórica
inferior al 90 %. No se activó una guarda de recursos. La brecha se
calcula contra 16 ítems por nodo por ronda para toda la flota, incluidos
los destinos sin agente. Mide la distancia frente al objetivo de cadencia. Los destinos con agente entregaron los 16 valores en cada
trabajo completado.

| Métrica, p50 / p95 / máximo | 8 | 25 | 50 |
| --- | ---: | ---: | ---: |
| Cadencia entre muestras (s) | 64,87 / 65,09 / 65,09 | 67,70 / 74,02 / 74,03 | 73,20 / 75,95 / 88,90 |
| Retraso al planificar (s) | 0,31 / 0,40 / 0,45 | 0,54 / 6,46 / 7,73 | 1,75 / 8,05 / 20,21 |
| Espera desde admisión (ms) | 314 / 657 / 810 | 389 / 1.799 / 2.510 | 579 / 1.679 / 4.161 |
| Lectura con preparación del cliente (ms) | 4.189 / 4.543 / 4.629 | 5.221 / 12.923 / 17.871 | 7.950 / 14.087 / 31.002 |
| Procesamiento (ms) | 0,039 / 0,066 / 0,073 | 0,039 / 0,065 / 0,092 | 0,039 / 0,069 / 0,222 |
| Persistencia de pared (ms) | 55 / 132 / 172 | 78 / 1.739 / 5.587 | 142 / 7.224 / 8.050 |

Las lecturas con agente de la etapa 50 tuvieron p95 de 13,76 s.
Los destinos sin agente tuvieron p95 de 15,61 s. La espera incluye
la dispersión de arranques y la espera de cupos. La persistencia de
pared incluye esperar el pool y el bucle de eventos, además de SQL.
El pico activo fue 8 / 25 / 50. La cola admitida justo después de
planificar llegó a 8 / 25 / 50. Al muestrear cada ~30 s, los máximos
por tercio fueron 8/8/0, 2/9/0 y 12/13/13, respectivamente. No se
observó crecimiento sostenido en esa cola entre los dos últimos
tercios a 50. No se midió directamente el tamaño de todos los ítems
vencidos que aún no habían sido admitidos.

| Recursos | 8 | 25 | 50 |
| --- | ---: | ---: | ---: |
| Poller, CPU media de un núcleo / pico RSS MiB | 7,33 % / 150,0 | 21,98 % / 206,4 | 40,36 % / 327,7 |
| PostgreSQL, CPU p50/p95/máx. / pico MiB | 2,26/9,24/11,35 % / 574,60 | 1,63/7,85/11,17 % / 600,50 | 2,07/8,27/15,54 % / 626,50 |
| Simulador, CPU p50/p95/máx. / pico MiB | 5,21/100,40/100,95 % / 113,70 | 0,48/0,57/1,30 % / 69,05 | 0,76/0,91/4,21 % / 98,73 |
| RAM disponible y disco libre mínimos (GiB) | 26,31 / 21,49 | 26,13 / 21,49 | 25,97 / 21,48 |
| Presión de I/O del host, máximo `full avg10` | 3,14 % | 0 % | 0 % |
| PostgreSQL temporal, bloques leídos/aciertos | 24 / 217.374 | 16 / 819.171 | 16 / 5.938.251 |
| PostgreSQL temporal, crecimiento MiB | 0,46 | 0,99 | 4,51 |

Sin archivos temporales ni deadlocks en las tres bases de prueba.
En 50, el contador de escritura del contenedor PostgreSQL compartido
pasó de 9,86 a 10,1 GB; el del simulador se mantuvo en 25,2 MB. El
muestreo de CPU por Docker puede perder picos, sobre todo cuando las
consultas vencen juntas. El capturador auxiliar acumulado por cgroup
no obtuvo datos (código 1), por lo que no se usa para atribuir costes.
La base temporal separa inventario y muestras, con I/O físico
compartido con desarrollo.

[Resultados reproducibles en JSON](poller-m16-results.json).
Registros completos y salidas locales en `/tmp/zt-m16-staged`.

#### Comprobación breve del cliente SNMP

Después de retirar las bases y el simulador temporal, se consultaron los
ocho agentes originales, tres veces en serie y tres en paralelo. El
sondeo de solo lectura conservó el bloqueo del laboratorio y salió 0.
Los 16 OIDs numéricos regresaron en las 48 lecturas. El Ericsson SSR
no informó el OID auxiliar sysUpTime en seis lecturas, sin afectar las
muestras numéricas.

```bash
.venv/bin/python -u scripts/bench_poller.py --nodes 8 --live-lab --items 16 --client-probe --out /tmp/zt-m16-staged/client-probe.jsonl
```

| Pared p50 / p95 / máximo (ms) | Serie | Ocho concurrentes |
| --- | ---: | ---: |
| Construcción síncrona de SnmpClient | 85,79 / 155,20 / 170,37 | 76,03 / 127,92 / 152,79 |
| Desde cliente creado hasta fin del GET y cierre | 454,26 / 500,10 / 561,63 | 3.539,32 / 3.934,56 / 4.008,03 |

El simulador compartido de 8 rozó un núcleo en algunas muestras.
En 25 y 50, el simulador aislado estuvo por debajo del 5 % de un núcleo
en todos los puntos observados mientras aumentaron la latencia de
lectura, la CPU del poller y el tiempo de persistencia. Esto no confirma
que el simulador aislado impusiera el límite. El sondeo reproduce
parte del aumento con ocho lecturas concurrentes y sin PostgreSQL.
Su tiempo reúne preparación de GET, bucle de eventos, transporte y
respuesta del simulador, por lo que aún falta separar el tiempo en
tránsito del tiempo hasta que el bucle de eventos procesa la respuesta.

#### Primer GET frente a sesión reutilizada

El mismo modo `--client-probe` ahora registra dos GET consecutivos por
sesión, que distinguen la penalización del primer GET. La captura
`/tmp/zt-m16-staged/client-reuse.jsonl` salió 0. Hubo 24 sesiones por
grupo (96 PDUs en total), con los mismos 16 OIDs numéricos y sysUpTime.
Todos los valores numéricos retornaron.

| Pared p50 / p95 / máximo (ms) | Serie | Ocho concurrentes |
| --- | ---: | ---: |
| Crear el cliente | 79,79 / 98,59 / 140,88 | 74,77 / 82,54 / 116,19 |
| Primer GET | 433,50 / 553,37 / 558,76 | 3.720,27 / 4.058,54 / 4.129,56 |
| Segundo GET en el mismo cliente | 15,14 / 24,95 / 57,63 | 59,83 / 121,86 / 123,78 |
| Cierre del cliente | 0,046 / 0,065 / 0,099 | 0,047 / 0,077 / 0,082 |

La diferencia se concentra en el primer GET, que incluye preparación
interna y transporte. Conviene medir el despacho UDP y la recepción
por separado antes de cambiar cómo se reutilizan sesiones o motores,
especialmente para SNMPv3. La prueba se limita a SNMP v2c de laboratorio
y no cambia la configuración del poller.

**Siguiente pendiente de M16.** Medir el tiempo antes de enviar y
después de recibir el PDU.
Separar también espera por conexión, SQL y esperas del bucle dentro
de persistencia. Corregir después la deriva que genera programar
desde la última lectura terminada, manteniendo reservas, ventanas y
recuperación sin ráfagas. Reusar la misma carga de 50 para comparar.

## Repetición de 50 a 60 s con vencimientos persistidos

Recolector `e721fe7`. Corrida de 3.601,51 s sobre una base temporal y
una red aislada. Mismas grabaciones, 46 agentes SNMP v2c y cuatro
destinos sin agente, 16 OIDs numéricos más sysUpTime por trabajo,
intervalo de 60 s, cupos 500, timeout de 3 s y un reintento.
La corrección persiste el vencimiento independiente de la fecha de
lectura y añade trazas de trabajo. La prueba no repitió 8 ni 25.

```bash
.venv/bin/python -u scripts/bench_poller.py --nodes 50 --timeout-nodes 4 --items 16 --interval 60 --cycles 60 --out /tmp/zt-m16-deadline/50-deadline.md
```

| Grupo | Intentos de ítem nominales | Admitidos | Iniciados | Terminados | Errores de ítem | Muestras persistidas |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Antes · 46 destinos con agente | 44.160 | sin traza | sin traza | 36.480 | 0 | 36.480 |
| Antes · 4 destinos sin agente | 3.840 | sin traza | sin traza | 3.136 | 3.136 | 0 |
| Después · 46 destinos con agente | 44.160 | 44.160 | 44.160 | 44.160 | 0 | 44.160 |
| Después · 4 destinos sin agente | 3.840 | 3.840 | 3.840 | 3.840 | 3.840 | 0 |

En la corrida anterior se registraron 2.280 trabajos terminados con agente
y 196 sin agente. Los 8.384 intentos teóricos sin trabajo terminado
(7.680 con agente y 704 sin agente) se explican principalmente por la
deriva al calcular el siguiente vencimiento desde el final de la lectura.
Las trazas anteriores no permiten reconstruir todos los arranques.
La corrida nueva registró 2.760 trabajos con agente y 240 sin agente.
Cada IP inició y terminó 60 trabajos. Los 2.900 incrementos observables
entre vencimientos persistidos fueron de 60 s. Hubo cero vencimientos
condensados y cero solapamientos por IP. Hubo 1.813 trabajos con agente
que terminaron mientras otro destino esperaba un timeout. Esto demuestra
progreso concurrente en esta carga, con los cupos efectivos de la prueba.

| Comparación (s) | Antes p50 / p95 / máximo | Después p50 / p95 / máximo |
| --- | ---: | ---: |
| Cadencia entre muestras | 73,20 / 75,95 / 88,90 | 60,14 / 73,27 / 85,63 |
| Atraso al planificar | 1,75 / 8,05 / 20,21 | 3,60 / 14,25 / 24,91 |
| Lectura total | 7,95 / 14,09 / 31,00 | 18,00 / 25,32 / 30,90 |
| Persistencia de pared | 0,142 / 7,224 / 8,050 | 0,213 / 0,754 / 10,172 |

El anclaje corrigió la pérdida acumulativa de ejecuciones en la hora.
El p95 de muestras y el atraso aún evidencian variación de latencia.
La cadencia fija conservó grupos de arranques y elevó la CPU media
del poller de 40,36 % a 50,57 % de un núcleo. Hubo como mínimo
25,76 GiB de RAM disponible y 21,32 GiB de disco libre.

| Fase nueva por trabajo | p50 (ms) | p95 (ms) | Máximo (ms) |
| --- | ---: | ---: | ---: |
| Crear cliente SNMP | 86,30 | 101,23 | 1.197,86 |
| Preparar desde GET hasta despacho | 8.480,50 | 18.068,26 | 24.262,93 |
| Del despacho a respuesta o timeout en el motor SNMP | 6.945,86 | 17.078,61 | 23.903,62 |
| De respuesta del motor hasta retorno de GET | 3,82 | 28,09 | 670,14 |
| Checkout de conexión PostgreSQL | 102,99 | 261,09 | 5.265,72 |
| SQL y flush | 70,49 | 253,26 | 8.333,29 |
| Commit | 7,40 | 18,32 | 9.838,65 |
| Total medido, desde admisión hasta terminar | 19.757,05 | 28.339,97 | 34.605,88 |

Las fases están asociadas al mismo identificador de trabajo. Sus
percentiles son distribuciones separadas. El total se mide por trabajo.
Las marcas del motor SNMP incluyen espera del bucle y reintentos,
por lo que la fase de red no equivale a RTT puro en el cable.
SQL mide tiempo de pared en el cliente. El trabajo de mayor duración
fue un destino sin agente del primer ciclo. Sus 34,61 s incluyeron
3,91 s de cola, 24,26 s hasta despacho y 6,33 s desde despacho hasta
el final de la espera, en esa misma traza.

Log, JSON, recursos y trazas en `/tmp/zt-m16-deadline`.
El ejecutor devolvió **143** tras escribir los artefactos finales.
La ventana de medición, las 3.000 finalizaciones y el conteo SQL
quedaron registrados. El wrapper no llegó a escribir su archivo
`.exit`. Se verificó por separado que no quedaron bases, redes ni
contenedores temporales. [Resumen JSON](poller-m16-results.json).

**Pendiente de M16.** Reducir el coste de primer GET y distribuir
la fase de arranque dentro del intervalo, usando marcas más cercanas
al UDP para distinguir preparación de espera. Confirmar el efecto
sobre SNMPv2c y la seguridad del estado de SNMPv3 antes de reutilizar
clientes. Mantener la prueba de 50 y 60 s para la comparación.

## Variación residual y reparto determinista

La hora de `e721fe7` tuvo la misma cantidad de muestras por destino
con agente (960 en cada una de 46 IP). Las cuatro IP mudas tuvieron
60 trabajos y 960 errores de ítem cada una. Esto mide equidad de
cobertura. La cadencia por IP se reconstruye de las trazas restando
la persistencia medida de cada trabajo a su marca de finalización.
La serie SQL de esa hora conserva los percentiles globales publicados.

### Separación del primer GET

```bash
.venv/bin/python -u scripts/bench_poller.py --nodes 8 --live-lab --items 16 --client-probe --out /tmp/zt-m16-spread/client-probe.jsonl --exit-file /tmp/zt-m16-spread/client-probe.exit
```

Tres rondas por modo, 24 sesiones en serie y 24 en paralelo, dos GET
por sesión. La resolución del destino, creación del motor, apertura
del transporte, paso de despacho SNMP a `sendto` y recepción vía
`datagram_received` se capturan en la misma traza. La apertura se
solapa con parte de la preparación y despacho. Las marcas de UDP
son del proceso y todavía incorporan el bucle de eventos.

| Mediana de primer GET (ms) | Serie | Ocho concurrentes |
| --- | ---: | ---: |
| Crear cliente | 81,70 | 80,86 |
| Crear target/resolución | 0,44 | 1.671,24 |
| Preparación hasta despacho SNMP | 435,26 | 2.075,43 |
| Apertura asíncrona del transporte | 430,64 | 1.909,30 |
| Motor SNMP → entrega a UDP | 0,16 | 1.548,15 |
| Primer envío UDP → recepción | 10,98 | 37,23 |
| Segundo GET, preparación hasta despacho | 5,39 | 24,74 |
| Segundo GET, UDP → recepción | 5,24 | 20,49 |

Cada primer GET de los agentes del sondeo registró un envío y una
recepción. La repetición con el mismo destino y perfil vuelve a
pagar el coste al crear otro cliente en el mismo proceso y ronda.
Reutilizar el cliente dentro de la misma sesión reduce la latencia.
La prueba es v2c y no aísla la rotación de credencial en el mismo
agente ni los pasos USM de v3. Los 18,07 s p95 de la hora anterior
no contienen marcas UDP y su reparto interno no se puede reconstruir
exactamente. La repetición instrumentada aporta ese desglose en la
nueva condición de arranques repartidos.

**Diseño candidato de reutilización.** Caché por proceso y shard,
clave por dirección, puerto, protocolo, ID/revisión de credencial
efectiva y contexto. La revisión puede usar `SnmpCredential.updated_at`
en la resolución. Revalidar al adquirir, cerrar el cliente de una
revisión vieja y abrir uno nuevo cuando cambien los permisos o el
destino. Una sola operación por entrada y sin compartir estado USM
entre dispositivos. LRU con tope de entradas, TTL de inactividad,
cierre en cancelación inválida o parada y contadores de aciertos,
evicciones, rotaciones y entradas activas. La prueba de esta fase
conserva el cliente nuevo por trabajo, de modo que el reparto sea
el cambio causal principal. Todavía falta validar la invalidación
y la reutilización v3 antes de adoptar una caché.

### Disponibilidad y backoff

La disponibilidad vigente (ADR-033 D1) usa un GET de sysUpTime por
SNMP. Si el shard vivo cubre el nodo, la lectura del poller aporta
la evidencia a su intervalo efectivo. De lo contrario el worker
usa la sonda de respaldo cada `ZTNMS_STATUS_CHECK_S` (300 s por
defecto), timeout 2 s y sin reintentos. Nodos fuera de horario
pueden seguir cubiertos por Base o Alarmas. En caso contrario los
revisa la sonda de respaldo. No se identificó una sonda ICMP ni una
ventana de mantenimiento del recolector.

| Evidencia | Interpretación |
| --- | --- |
| Respuesta válida de sysUpTime | Responde por el acceso SNMP efectivo. |
| Un timeout | Última lectura sin respuesta, evidencia transitoria. |
| Silencio repetido | Advertencia de SNMP sin respuesta. Mantiene alerta con esa causa. |
| Rechazo explícito de acceso | Advertencia de credencial/acceso, reinicia la racha de timeouts. Un timeout v2c no permite detectar community incorrecta. |
| Fuera de horario | La política impide la recolección opcional en ese momento. |
| Mantenimiento | Sin calendario aparte en la implementación revisada. |
| Comando SSH/Telnet válido | Evidencia positiva de ese acceso, incluso cuando SNMP no contesta. Una configuración CLI no acredita conectividad. |

Las señales anteriores no permiten confirmar indisponibilidad
independiente a partir de silencio SNMP. El backoff se evaluó como
hipótesis, sin aplicarlo a nodos reales ni al benchmark comparable.
En un caso sintético de 60 ciclos de indisponibilidad confirmada
independientemente, los saltos 1/2/4/8 realizarían 10 consultas de ítems
(ciclos 0, 1, 3, 7, 15, 23, 31, 39, 47 y 55).
La sonda crítica conservaría su ciclo. Una señal válida de recuperación
liberaría la restricción en el siguiente offset elegible. Para activarlo
faltan señal independiente, persistencia del estado y de la próxima
comprobación, y pruebas del camino de recuperación. Ningún timeout
se usa como prueba de caída física.

### Hora comparable con arranques repartidos

Recolector y traza del commit `1e04c9b`. Se mantuvieron 50 destinos,
46 con agente y 4 sin agente, 16 ítems y sysUpTime por trabajo, SNMP
v2c, 60 s, 500 cupos, timeout 3 s y un reintento. Base y red
temporales. Se activó `ZTNMS_POLLER_SPREAD_STARTS=true` y se añadió
telemetría opcional del transporte al benchmark. Se mantuvo un cliente
nuevo por trabajo. El reparto calcula el offset de IP/carril desde
el vencimiento nominal y guarda la fase base sin incorporar la demora
de ejecución. La espera mínima existente entre arranques sigue activa.

```bash
ZTNMS_POLLER_SPREAD_STARTS=true .venv/bin/python -u scripts/bench_poller.py --nodes 50 --timeout-nodes 4 --items 16 --interval 60 --cycles 60 --out /tmp/zt-m16-spread/50-spread.md --exit-file /tmp/zt-m16-spread/50-spread.exit
```

Ejecutar la hora en una sesión persistente para que el límite de la
terminal no controle su vida. La prueba corta y la hora nueva
registraron `CLEANUP complete` antes de escribir el código atómico 0.
En la ejecución histórica se verificaron las 3.000 finalizaciones,
el resumen SQL y la ausencia de recursos temporales. El 143 provino
del ejecutor y no se identificó el origen de SIGTERM. No se
considera una terminación prevista ni un código 0 del wrapper.

| Indicador | Anclado, sin reparto | Anclado, con reparto |
| --- | ---: | ---: |
| Muestras persistidas | 44.160 / 44.160 | 44.160 / 44.160 |
| Trabajos por IP | 60 | 60 |
| Errores de ítem sin agente | 3.840 | 3.840 |
| Solapamientos por IP / vencimientos condensados | 0 / 0 | 0 / 0 |
| Cadencia p50 / p95 / máximo (s) | 60,14 / 73,27 / 85,63 | 59,99 / 61,92 / 63,72 |
| Atraso de plan p50 / p95 / máximo (s) | 3,60 / 14,25 / 24,91 | 1,13 / 2,07 / 3,95 |
| Arranques máximos en 5 s de reloj UTC | 44 | 9 |
| Pico de trabajos activos / esperando admisión efectiva | 50 / 50 | 9 / 7 |
| Poller, CPU media de un núcleo / RAM pico MiB | 50,57 % / 323,7 | 47,20 % / 295,7 |

En cada una de las 46 IP con agente se guardaron 960 muestras antes y
después. Para comparar bandas se usaron 2.714 brechas reconstruidas,
una por par de trabajos consecutivos del mismo destino. Los 16 ítems
del trabajo comparten hora de muestra y no agregan observaciones
independientes.

| Banda de cadencia | Antes (pares por destino) | Después |
| --- | ---: | ---: |
| Hasta 55 s | 436 | 0 |
| Más de 55 y hasta 65 s | 1.898 | 2.714 |
| Más de 65 y hasta 75 s | 308 | 0 |
| Más de 75 s | 72 | 0 |

Antes, los tres p95 por IP más altos fueron `.36`, `.37` y `.38`,
alrededor de 82,08 s. Después ninguno de ellos quedó entre los tres
peores y el p95 por IP más alto fue 63,12 s. La mediana de los
p95 por IP pasó de 72,98 a 61,41 s. La relación entre brecha y
diferencia de espera en el motor SNMP entre dos trabajos consecutivos
tuvo correlación 0,988 antes y 0,842 después. La correlación anterior
con diferencias de checkout, SQL y commit fue inferior a 0,10 en
valor absoluto. La espera del motor incluye trabajo local y tiempos
de red. La correlación por sí sola no atribuye demoras al simulador.

| Fase p95 (ms) | Antes | Después |
| --- | ---: | ---: |
| Cola desde admisión | 3.241,21 | 272,46 |
| Preparación hasta despacho SNMP | 18.068,26 | 1.833,59 |
| Espera de respuesta en el motor SNMP | 17.078,61 | 7.891,48 |
| Checkout del pool | 261,09 | 25,77 |
| SQL y flush | 253,26 | 1.157,87 |
| Commit | 18,32 | 11,46 |
| Total por trabajo | 28.339,97 | 8.867,95 |

Después, los 2.760 trabajos con agente registraron un envío y una
respuesta UDP por trabajo, con espera p95 de 454,34 ms. En los 240
trabajos sin agente se observaron dos envíos y cero respuestas,
con espera p95 de 9.362,31 ms. El tiempo de apertura de transporte
p95 en los trabajos con agente fue de 1.750,93 ms y la entrega a
UDP queda separada en la traza. No se suman percentiles. PostgreSQL
y simulador alcanzaron respectivamente 14,32 % y 4,25 % de un
núcleo en las muestras. El host conservó al menos 25,55 GiB de RAM
disponible y 21,58 GiB de disco libre. Sin deadlocks ni archivos
temporales. Se registró el aumento del p95 de SQL/flush aunque
bajara el tiempo total. La CPU del simulador se muestreó por puntos,
así que las marcas de UDP y el sondeo de primer GET dan evidencia
adicional sobre dónde se concentra la espera.

Artefactos en `/tmp/zt-m16-spread` y
[resumen de equidad, fases y recursos](poller-m16-results.json).
M16 permanece parcial. Quedan el coste del primer GET y la validación
de una eventual reutilización segura, y una política de backoff
operativa con evidencia independiente y próxima comprobación visible.

## Reutilización segura SNMPv2c y observabilidad

La hora con reparto y cliente nuevo de `1e04c9b` es la comparación de
referencia. La repetición conserva red/base temporal, 46 agentes SNMP v2c
y cuatro destinos sin agente, 16 ítems más sysUpTime, 60 s, 500 cupos,
timeout 3 s y un reintento. Añade una caché inactiva por shard y marcas
de UDP, SQL, commit y próximo vencimiento. No repite 8 ni 25.

| Indicador | Reparto, cliente nuevo | Reparto y reutilización |
| --- | ---: | ---: |
| Muestras persistidas | 44.160/44.160 | 44.160/44.160 |
| Admitidos / iniciados / terminados | 3.000/3.000/3.000 | 3.000/3.000/3.000 |
| Trabajos por IP | 60 | 60 |
| Errores de ítem sin agente | 3.840 | 3.840 |
| Solapamientos / vencimientos condensados | 0/0 | 0/0 |
| Cadencia p50 / p95 / máximo (s) | 59,99 / 61,92 / 63,72 | 59,92 / 61,13 / 61,94 |
| Cadencia hasta 55 / (55,60] / (60,65] / >65 s (ítems) | 0 / 21.744 / 21.680 / 0 | 0 / 22.112 / 21.312 / 0 |
| Arranques máximos por 5 s | 9 | 9 |
| Poller, CPU media de un núcleo / RSS pico MiB | 47,20 % / 295,7 | 8,54 % / 324,8 |

Los 46 agentes conservaron 960 muestras cada uno. El peor p95 por IP
fue **61,54 s**. Los 43.424 intervalos son de ítems y varios comparten la
misma marca de trabajo. Las diferencias por grupo son sobre trabajos
reales, incluidos los que reintentaron.

| Grupo (fase wall, p50 / p95 / máximo, ms) | Trabajos | Preparación hasta despacho | UDP hasta respuesta o expiración | Total |
| --- | ---: | ---: | ---: | ---: |
| Agente con cliente nuevo | 46 | 907 / 2.450 / 2.941 | 13 / 610 / 853 | 1.533 / 4.762 / 4.795 |
| Agente con cliente reutilizado | 2.714 | 4,09 / 9,16 / 1.114 | 10 / 16 / 712 | 46 / 515 / 1.570 |
| Sin agente | 240 | 396 / 1.056 / 1.620 | 6.435 / 7.386 / 12.624 | 7.022 / 7.980 / 13.194 |

El primer coste se repite cada vez que se crea un cliente, incluso para el
mismo destino, credencial, proceso y ronda. El p95 de apertura del
transporte nuevo con agente fue 1.787 ms y el de cliente reutilizado 0 ms.
Los destinos con agente entregaron un datagrama de respuesta por trabajo.
Los cuatro destinos sin agente generaron dos envíos y cero respuestas.
Las marcas del transporte proceden del proceso y no miden tránsito puro.
El p95 global de espera del pool, SQL y commit fue 17,55, 23,32 y 4,67 ms,
respectivamente. El total de cada trabajo se midió de forma directa.

La caché registró 2.714 reutilizaciones, 286 aperturas y 240 descartes
por fallo. Retuvo 46 entradas antes del cierre, con tope inactivo 128 y
TTL de 180 s. El plan resuelve el perfil efectivo de cada trabajo. Al
adquirir, se compara perfil, ID, revisión, destino y condiciones de lectura.
Una entrada prestada nunca se comparte. Los errores, la revocación
observada, la caducidad y la parada cierran el cliente. Cada shard tiene
su propio límite inactivo y los cupos SNMP existentes siguen limitando
operaciones activas. SNMPv3 sigue usando un cliente nuevo.

PostgreSQL tuvo CPU p95/máxima muestreada 9,43/13,01 % de un núcleo y el
simulador 1,92/2,79 %. Mínimos de 25,24 GiB de RAM disponible y 21,02 GiB
de disco libre. Cero archivos temporales y deadlocks en la base de prueba.
La hora registró código **0** después de verificar el cierre de los
recursos temporales. Se usó una única sesión tmux y el mismo ejecutor
con `--exit-file`.

La ficha de nodo muestra causa, última comprobación SNMP y próxima
recolección elegible según política, sujeta a cupos. El chequeo de
respaldo muestra su intervalo efectivo. Sistema → Poller expone límites,
aciertos, rotación, caducidad y descartes. La recuperación con backoff sigue
condicionada a evidencia independiente. No se añadió ICMP ni mantenimiento
de recolector. M16 sigue parcial.

[Mediciones, distribuciones y trazas resumidas](poller-m16-results.json).
Datos completos locales en `/tmp/zt-m16-cache`.

## Cierre de M16: backoff y hora comparable (23 de noviembre de 2026)

Commit de código `ba6367c` (máquina de estados en `modules/poller/backoff.py`,
ADR-080). Mismo escenario que la hora con reparto: 50 destinos (46 con agente
y 4 sin agente), 16 ítems más sysUpTime, SNMP v2c, 60 s, 500 cupos, timeout 3 s,
un reintento, reparto de arranques y caché v2c por defecto, base y red
temporales, sesión tmux persistente.

```bash
.venv/bin/python -u scripts/bench_poller.py --nodes 50 --timeout-nodes 4 --items 16 --interval 60 --cycles 60 --out /tmp/zt-m16-backoff/50-backoff.md --exit-file /tmp/zt-m16-backoff/50-backoff.exit
```

Código de salida **0** y `CLEANUP complete`. Datos en
[poller-m16-backoff.json](poller-m16-backoff.json).

| Indicador | Reparto (cliente nuevo) | Reparto y caché | **Con backoff** |
| --- | ---: | ---: | ---: |
| Muestras persistidas | 44.160/44.160 | 44.160/44.160 | **44.160/44.160 (100 %)** |
| Trabajos por IP con agente | 60 | 60 | **60** |
| Trabajos por IP sin agente | 60 | 60 | **11** |
| Errores de ítem sin agente | 3.840 | 3.840 | **704** |
| Cadencia p50 / p95 / máximo (s) | 59,99 / 61,92 / 63,72 | 59,92 / 61,13 / 61,94 | **60,86 / 61,06 / 61,18** |
| Peor p95 por IP (s) | — | 61,54 | **61,10** |
| Atraso de plan p95 / máximo (s) | 2,07 / 3,95 | — | **1,94 / 2,06** |
| CPU media / RSS pico | 47,20 % / 295,7 MiB | 8,54 % / 324,8 | **3,76 % / 182,3 MiB** |

- **Cola residual.** Frente a la referencia vigente (61,92 / 63,72 s), el p95
  bajó 0,86 s y el máximo 2,54 s; frente a la caché, el máximo bajó 0,76 s y
  el p95 0,07 s. Las 46 IP con agente tienen su p50 entre 60,79 y 60,90 s y su
  p95 entre 61,0 y 61,10 s: la cola no se concentra en ningún nodo.
- **Qué lo explica.** La cola de la referencia vigente venía en parte de los
  cuatro destinos mudos, que ocupaban cupos y esperaban 9,4 s por trabajo
  (p95 de espera sin agente) en 240 trabajos. Con backoff hacen 44. Es una
  atribución por diferencia entre corridas, no una medición aislada del
  efecto: la caché v2c y la limpieza del arnés también cambiaron entre ellas.
- **Mediana.** El p50 subió de 59,9 a 60,86 s sin que haya deriva: cada destino
  hizo 60 rondas en 3.600 s. Solo 47,2 % de los intervalos es de 60 s o menos
  (20.496 de 43.424), el resto está entre 60 y 61,18 s. No se identificó la
  causa del desplazamiento de la mediana.
- **Backoff observado.** Los cuatro mudos fueron leídos en las rondas 0, 1 y 2
  (transitorio, transitorio, persistente), después 4 o 5, y luego cada 8 rondas
  (tope): 11 trabajos en lugar de 60. Sin agente, ninguno cambió el estado a
  «caído» (el estado no cambia por diseño).
- **Sesiones.** La caché tuvo 2.714 aciertos, 90 fallos, 44 descartes y 0
  rotaciones. La caché de sesiones ya existía antes de este paso; no se amplió.

### Origen del código 143

`scripts/verify_bench_termination.sh` lanza el arnés (8 nodos, 3 rondas),
le envía SIGTERM durante la medición, espera 40 s y después envía SIGINT.
Resultado ([registro](terminacion-arnes-m16.txt)): el arnés **no se detuvo con
ninguna de las dos señales**, terminó la corrida, limpió (`CLEANUP complete`,
sin bases ni contenedores temporales) y salió con 0, con su archivo de salida
en 0. Un proceso que muere por SIGTERM sin manejarla lo reporta el shell como
143 (control: 143). Por lo tanto el 143 histórico **no fue un fallo del arnés**:
corresponde al proceso envolvente o ejecutor al que se envió SIGTERM, mientras el
arnés siguió y escribió su código. Coincide con el registro del 143 durante el
preflight, con el proceso vivo después. **Sigue sin identificarse quién envió el
SIGTERM**, así que no se afirma que fuera intencional. Hallazgo aparte: el
arnés no se puede detener con SIGTERM ni SIGINT durante la medición; no se
modificó.

### Primer GET

El costo del primer GET es por **cliente creado** (no por destino, credencial,
proceso ni ronda): la repetición con el mismo destino y perfil lo paga de
nuevo, y la reutilización lo lleva a 0 ms (secciones anteriores). Esto es
una medición v2c; v3 sigue sin validar. No se diseñó caché nueva.
