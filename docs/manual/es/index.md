# Manual de usuario de zt-nms

Guía para aprender a usar zt-nms desde el navegador: qué hace, cómo dar de alta el primer equipo, cómo elegir qué monitorear y cómo
atender alertas. Cada capítulo sigue el mismo orden: **objetivo, permisos, requisitos, procedimiento con capturas, resultado
esperado, errores frecuentes y enlaces**.

> **Estado de este manual (borrador `manual-v2`).** Se están reescribiendo los capítulos uno a uno. Los marcados *Listo* ya tienen
> la estructura nueva; los demás siguen en el [manual anterior](../../../MANUAL-USUARIO-WEB.md) (con su
> [edición en inglés](../../../MANUAL-USUARIO-WEB.en.md)), en la sección que se indica.
>
> **Sobre las capturas.** Casi todas son de zt-nms **0.19.0 sobre el laboratorio sintético** (equipos `172.31.10.x`, sitios
> ficticios) y están en español; la interfaz de 0.20.x puede diferir en detalles y también está disponible en inglés. Ningún dato
> es de una red real.

## Capítulos

| N.º | Capítulo | Contenido | Estado |
|---|---|---|---|
| 01 | [Introducción](01-introduccion.md) | Qué es zt-nms, cómo piensa y qué no hace | **Listo** |
| 02 | [Inicio rápido](02-inicio-rapido.md) | Primer equipo monitoreado, paso a paso | **Listo** |
| 03 | [Interfaz de usuario](03-interfaz.md) | Menús, navegación, estados, roles e idioma | **Listo** |
| 04 | Credenciales | SNMP v2c/v3, SSH, Telnet, consolas SAFE | Pendiente · manual anterior §14 |
| 05 | Inventario | Nodos, sitios, roles y fichas | Pendiente · manual anterior §4 y §6 |
| 06 | Descubrimiento | Identificación y capacidades detectadas | Pendiente · manual anterior §4 |
| 07 | [Monitoreo](07-monitoreo.md) | Catálogo, métricas, intervalos y políticas | **Listo** |
| 08 | Importación masiva | CSV, Excel y migraciones | Pendiente · manual anterior §5 |
| 09 | Gráficos | Histórico, interpretación y diagnóstico | Pendiente · manual anterior §8 |
| 10 | Alertas | Reglas, severidades y recuperación | Pendiente · manual anterior §10 |
| 11 | Traps SNMP | Recepción, interpretación y correlación | Pendiente · manual anterior §11 |
| 12 | Topología | LLDP, mapas, OSPF y MPLS | Pendiente · manual anterior §12 |
| 13 | Herramientas NOC | CLI de solo lectura, validador y eventos | Pendiente · manual anterior §14 |
| 14 | Inteligencia artificial | Asistente, motor, documentos y diagnóstico | Pendiente · manual anterior §13 |
| 15 | Administración | Usuarios, permisos y auditoría | Pendiente · manual anterior §14 |
| 16 | Salud del sistema | Poller, base de datos y rendimiento | Pendiente · manual anterior §9 |
| 17 | Respaldos | Generación y restauración | Pendiente · [INSTALL.md](../../INSTALL.md) §6 |
| 18 | Resolución de problemas | Errores frecuentes y soluciones | Pendiente · [INSTALL.md](../../INSTALL.md) §8 |
| 19 | Casos prácticos | Escenarios operacionales completos | Pendiente |
| 20 | Glosario | Terminología y abreviaciones | Pendiente |

Instalación y actualización del producto: [INSTALL.md](../../INSTALL.md). Historial de cambios: [CHANGELOG.md](../../CHANGELOG.md).
