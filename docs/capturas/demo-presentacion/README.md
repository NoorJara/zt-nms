# Capturas del recorrido de demostración

Hay dos tandas del mismo laboratorio sintético (zt-nms 0.19.0): las 17 del **2026-12-11** (recorrido de la demostración) y 13 más del **2026-12-23** (pantallas que el manual `MANUAL-USUARIO-WEB.md` necesitaba), tomadas con Chromium sobre la misma pila aislada, solo con lecturas. Las del 12-23 están al final de la tabla.

Las 17 capturas (1440 × 950) se tomaron el 2026-12-11 con zt-nms 0.19.0 sobre el **laboratorio sintético** (nodos `172.31.10.x`, sitios `TXL01..06` y `ZL001..`, credenciales y grafo Neo4j ficticios). No contienen datos de la red real.

Son los originales del recorrido que alimenta la presentación de demostración de zt-nms; la correspondencia de la tabla sale del texto alternativo de cada diapositiva.

| Archivo | Pantalla | Diapositiva de la presentación (por su contenido) |
|---|---|---|
| `inicio.png` | Inicio, «Estado de la red» | — |
| `nodos.png` | Inventario → Nodos | «13 nodos, 4 fabricantes, un solo inventario» |
| `ficha-atn.png` | Ficha de un nodo (identidad SNMP) | «Métricas base y por interfaz, por fabricante» |
| `catalogo.png` | Qué monitorear: catálogo de un nodo | «Un clic para decidir qué monitorear» |
| `datos.png` | Datos de un nodo (series de tiempo) | «Series de tiempo, no solo el valor actual» |
| `topologia.png` | Transporte → Topología | «Topología automática por LLDP» |
| `sitio.png` | Sitios (avanzado) | «Sitios e importación masiva» |
| `mapa.png` | Mapa de transporte | «Capa de transporte vía Neo4j» |
| `fuentes.png` | Transporte → Fuentes de datos | «Capa de transporte vía Neo4j» |
| `neo4j-agg.png`, `neo4j-nodo.png`, `neo4j-radio.png` | Fichas con datos del grafo externo | «Capa de transporte vía Neo4j» |
| `traps.png` | Alertas → Eventos y reglas de traps | «Traps correlacionados con el nodo» |
| `alertas.png` | Alertas activas | — |
| `alerta-trap.png` | Detalle de una alerta abierta por trap | «Traps correlacionados con el nodo» |
| `salud.png` | Sistema → Salud | «El propio NMS se audita cada minuto» |
| `ia-nodo.png` | Asistente operacional con un equipo | «El asistente responde con evidencia» |
| `ingreso.png`, `cambiar-contrasena.png` | Ingreso y cambio de contraseña (12-23) | — |
| `agregar-nodo.png`, `importar.png` | Alta de un nodo e importación (12-23; imágenes altas) | «Sitios e importación masiva» |
| `credenciales.png` | Inventario → Credenciales (12-23; las comunidades no se muestran) | — |
| `como-recolectar.png`, `que-monitorear.png` | Monitoreo → Cómo recolectar / Qué monitorear (12-23) | — |
| `cli.png`, `validador.png`, `eventos.png` | Operación → CLI, Validador, Eventos (12-23) | — |
| `usuarios.png`, `auditoria.png`, `acerca-de.png` | Sistema → Usuarios, Auditoría, Acerca de (12-23) | — |

En `auditoria.png` las direcciones IP de los clientes se reemplazaron en pantalla por `198.18.0.10` antes de la captura. No hay captura de Sistema → Respaldos: el servicio de respaldos no corría en la pila de demostración y la pantalla mostraba un aviso de error.

La pantalla del motor del asistente («IA local, sin salir del servidor») no está en este conjunto: ver `../ai-motor/`.
