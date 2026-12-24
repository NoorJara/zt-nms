# Hitos de zt-nms

zt-nms se construye por hitos. Un hito está **completo** cuando cumple todos sus criterios y la suite de pruebas pasa. Este
documento dice qué hitos existen, qué significa que cada uno esté completo y en qué estado está.

**Alcance de la validación:** todos los hitos se prueban hoy con simuladores, grabaciones y datos sintéticos (laboratorio,
[LAB.md](LAB.md)). Ninguno se ha validado todavía sobre una red de producción; donde un hito depende de datos reales se indica.

Estados: **Completo** · **Parcial** (se indica lo que falta) · **En pausa** · **Pendiente**.

| Hito | Qué cubre | Completo cuando | Estado |
|---|---|---|---|
| **M0** · Base del proyecto | Repositorio, base de datos, laboratorio mínimo | El stack levanta, migra y hay nodos simulados que consultar | Completo |
| **M1** · SNMP e identificación | Cliente SNMP v2c/v3 y reconocimiento del equipo (fabricante, familia, sistema, versión) | Un nodo se identifica solo a partir de `sysObjectID` y `sysDescr` | Completo |
| **M2** · Base de MIBs | MIBs estándar compiladas y las del fabricante importables | Un OID se resuelve a su nombre, tipo y valores | Parcial: algunas MIB de fabricante no compilan |
| **M3** · Descubrimiento y catálogo | Perfiles YAML y recorridos dirigidos | El nodo muestra un catálogo de lo que realmente tiene | Completo |
| **M4** · Recolección y series de tiempo | Planificador, contadores, almacenamiento de series | Lo elegido se recolecta y se puede consultar | Completo |
| **M5** · Alertas y traps | Reglas con histéresis, eventos, receptor de traps v2c | Las caídas y recuperaciones abren y cierran alertas; los traps se decodifican con las MIB | Parcial: traps v1/v3 diferidos |
| **M6** · Interfaz de operación | Alta de nodos, catálogo, alertas, eventos, usuarios y roles | Todo el flujo de operación se hace desde la web | Parcial: coherencia de estados entre pantallas |
| **M7** · Topología y empaquetado | Vecinos LLDP por CLI, grafo, instalación sin conexión | Se instala desde cero en un servidor sin internet y la topología se ve | Completo |
| **M8** · Sitios e importación masiva | Sitio por nemónico, importación desde Excel/CSV | Cientos de nodos se importan con vista previa y descubrimiento escalonado | Completo |
| **M9** · Salud del propio sistema | El sistema vigila su recolección, almacenamiento y servicios | «Sistema → Salud» avisa de lo que falla | Parcial: sin recursos por contenedor |
| **M10** · Descubrimiento completo y selección masiva | Más tablas por perfil y políticas de monitoreo | Se elige qué monitorear por equipo, grupo o política | Parcial: no descubre QoS, ARP/MAC ni la base de estados de OSPF |
| **M11** · Perfiles de transporte | Radio, óptica y DWDM | Cada familia de transporte tiene su perfil y sus categorías | En pausa por decisión de alcance (el transporte se toma de un grafo externo) |
| **M12** · Fuentes de datos externas | Neo4j de solo lectura para el transporte, configurable desde la web | El transporte de un sitio se ve junto a sus nodos | Completo en laboratorio; falta un grafo real |
| **M13** · Rutas IP/MPLS e impacto | Impacto de un nodo, rutas OSPF y LSP, camino alternativo | Se ve la ruta de un servicio y qué afecta una caída | Parcial: sin BGP/VRF ni vista de servicio |
| **M14** · Migración desde Zabbix y PRTG | Importadores con vista previa y conflictos | Los nodos de otro sistema entran al inventario | Parcial: falta la prueba con 100 equipos |
| **M15** · Anomalías, documentos y asistente | Detección de anomalías, búsqueda en manuales (RAG) y asistente que responde con evidencia | El asistente contesta citando datos y documentos, sin escribir nunca en un equipo | Parcial: la búsqueda en documentos es textual, sin vectores |
| **M16** · Escala | Recolección de 1.000 o más nodos | La recolección se sostiene con carga real durante 24 h | Parcial: probado con 50 destinos |
| **M17** · Bucles L2 por traps | Detección de bucles a partir de traps y vecindades | Un bucle se detecta y se explica | Parcial: faltan mapeos por fabricante y traps reales |
| **M18** · Afectación por sitio y tecnología | Qué servicio (3G, 4G, 5G) queda afectado cuando cae un nodo de un sitio | La vista declara «sitio caído» solo si no queda cobertura | Pendiente |

**Adenda M7b (operación de la primera versión):** canales de notificación adicionales, ventanas de mantenimiento, disponibilidad
y traps v1/v3 están diferidos. Los traps v2c y el aviso por ntfy ya existen.

## Lo que sigue
Lo pendiente depende sobre todo de **datos reales**: una red de producción para validar descubrimiento, traps y escala, un
grafo de transporte real y manuales del fabricante. Las decisiones de diseño que explican cómo está construido cada hito están en
[DECISIONS.md](DECISIONS.md); la instalación, en [INSTALL.md](INSTALL.md).
