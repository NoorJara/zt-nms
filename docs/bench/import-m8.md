# Importación masiva desde Excel — medición (M8)

Datos **sintéticos** (IPs `198.18.0.0/16`, nemónicos inventados `VZ00000…`), un nodo cada ~3 por POP, la mitad con el POP en la columna y
la otra mitad extraído del hostname por las reglas. Máquina de desarrollo (`ia-rag`, la misma que corre la base y el laboratorio). Se mide
con `make test-volume` (`tests/integration/test_import_volume.py`); no incluye discovery (no se envía nada a la red).

| Filas | POPs creados | Archivo | Leer .xlsx | Vista previa (clasifica todo) | Crear POPs y nodos | Re-importar el mismo archivo (vista previa) | Memoria Python (pico) | RSS del proceso |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.000 | 334 | 48 KB | 0,5 s | 0,4 s | 16,6 s | 0,4 s | 7 MB | 114 MB |
| 10.000 | 3.334 | 433 KB | 5,4 s | 3,0 s | 173,7 s | 3,9 s | 41 MB | 207 MB |

**Lectura.** Leer, clasificar y previsualizar escala de forma lineal y es barato (segundos y decenas de MB). Lo caro es **crear**: unos
17 ms por fila (savepoint, validaciones de unicidad, alta del POP y del nodo, evento). Por eso la creación corre en segundo plano, por
lotes de 300 con avance visible y reanudable; 6.500 nodos (la red real) son del orden de 2 minutos. El re-import idempotente (todo
«duplicado») tarda lo mismo que una vista previa: no crea nada. El descubrimiento posterior va escalonado
(`ZTNMS_IMPORT_DISCOVERY_CONCURRENCY`, 5 por defecto): con la regla de ~12 s por nodo que mostró el poller en M6, 6.500 nodos tardarían
del orden de 4 horas en incorporarse a 5 en paralelo; sube el límite si la red y el servidor lo aguantan.
