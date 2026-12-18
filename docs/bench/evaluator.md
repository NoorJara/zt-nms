# Evaluador de alarmas: tiempo por pasada

`scripts/bench_evaluator.py`, 50 ítems por nodo, 32 vCPU (x86_64), base en el mismo servidor. Nodos y lecturas sintéticos.

| Ítems | Pasada | Segundos | Evaluados | Abre | Cierra | Errores |
|---:|---|---:|---:|---:|---:|---:|
| 1000 | primera lectura, 2 % sin luz (abren) | 0.50 | 1000 | 20 | 0 | 0 |
| 1000 | misma condición, lectura nueva | 0.27 | 1000 | 0 | 0 | 0 |
| 1000 | sin cambios | 0.17 | 1000 | 0 | 0 | 0 |
| 1000 | lecturas nuevas, todo sano (cierran) | 0.37 | 1000 | 0 | 20 | 0 |
| 10000 | primera lectura, 2 % sin luz (abren) | 2.39 | 10000 | 200 | 0 | 0 |
| 10000 | misma condición, lectura nueva | 1.93 | 10000 | 0 | 0 | 0 |
| 10000 | sin cambios | 0.76 | 10000 | 0 | 0 | 0 |
| 10000 | lecturas nuevas, todo sano (cierran) | 2.06 | 10000 | 0 | 200 | 0 |
| 50000 | primera lectura, 2 % sin luz (abren) | 11.96 | 50000 | 1000 | 0 | 0 |
| 50000 | misma condición, lectura nueva | 10.13 | 50000 | 0 | 0 | 0 |
| 50000 | sin cambios | 4.22 | 50000 | 0 | 0 | 0 |
| 50000 | lecturas nuevas, todo sano (cierran) | 10.67 | 50000 | 0 | 1000 | 0 |
