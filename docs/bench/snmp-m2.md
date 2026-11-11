# Benchmark del cliente SNMP — 2026-11-11

- Librería: pysnmp 7.1.32 (asyncio), Python 3.12.16, x86_64; un `SnmpClient` (SnmpEngine propio) por nodo.
- Laboratorio: 50 nodos snmpsim (un motor por nodo, grabaciones reales en rotación), 20 OIDs por nodo en una sola PDU GET; todos los nodos en paralelo por ciclo.
- CPU medida en el proceso cliente (`time.process_time`), no en el simulador.
- Memoria máxima del proceso cliente: 138 MB.

| Versión | Ciclos | Latencia ciclo p50 | Máx. | CPU por ciclo | CPU a 60 s | Errores |
|---|---|---|---|---|---|---|
| v2c | 20 | 328 ms | 431 ms | 352 ms | 0.59 % de 1 núcleo | 0 |
| v3 | 20 | 438 ms | 570 ms | 414 ms | 0.69 % de 1 núcleo | 0 |

Proyección lineal de CPU del cliente (20 OIDs por nodo cada 60 s):

| Nodos | v2c (núcleos) | v3 authPriv (núcleos) |
|---|---|---|
| 500 | 0.06 | 0.07 |
| 2000 | 0.23 | 0.28 |
| 10000 | 1.17 | 1.38 |

## Memoria por motor SNMP
Medición aparte: cada `SnmpEngine` de pysnmp ocupa ≈ **0,74 MB** (200 motores = 148 MB). Un motor por nodo
sirve para operaciones cortas (alta, "probar credenciales", fingerprint), pero **no** para el poller:
10.000 nodos serían ≈ 7 GB. El poller (M7) debe compartir motores (uno por proceso o un pool pequeño) y
registrar los usuarios v3 por destino en ese motor.

## Cómo repetirlo
`make lab-up && uv run python scripts/bench_snmp.py --nodes 50 --cycles 20 --out docs/bench/snmp-m2.md`
(levanta y borra el contenedor temporal `zt-lab-bench` en `zt-lab-sim`, IPs .30–.79).
