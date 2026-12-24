# 03 · Interfaz de usuario

**Objetivo.** Saber dónde está cada cosa, qué significan los estados y qué ve cada rol.
**Permisos.** Todos. **Requisitos.** Haber ingresado ([02 · Inicio rápido](02-inicio-rapido.md)).

## La pantalla

A la izquierda hay una barra de iconos que se despliega con el botón de menú (☰). Arriba a la derecha, un reloj con la hora local
del navegador. Abajo, la versión instalada y el selector de idioma.

![Barra lateral e Inicio](../../capturas/demo-presentacion/inicio.png)
*Figura 1. Barra lateral con iconos, encabezado con atajos y tarjetas de Inicio.*

## El menú

| Grupo | Entradas (según su rol) |
|---|---|
| *(suelto)* | **Inicio** |
| **Inventario** | Nodos · Mapa · Agregar nodo · Importar · Credenciales |
| **Monitoreo** | Cómo recolectar · Qué monitorear · Alertas |
| **Transporte** | Topología · Fuentes de datos |
| **IA / ML** | Asistente operacional · Anomalías · Entrega de turno · Documentos (RAG) · Motor del asistente |
| **Operación** | Validador · MIBs · CLI · Eventos |
| **Sistema** | Salud · Usuarios · Auditoría · Respaldos · Acerca de |

Los módulos activos dependen de cómo se instaló (`ZTNMS_MODULES`). **Si no ve una entrada**, su módulo no está activo o su rol no
la permite: un grupo sin nada visible para su rol no se dibuja.

## Roles

| Rol | Qué puede hacer |
|---|---|
| **Lectura** | Solo ver |
| **Operador** | Además agrega e importa nodos, elige qué monitorear y usa la CLI de solo lectura |
| **Administrador** | Además credenciales, usuarios, auditoría, respaldos, fuentes de datos y el motor de IA |

## Inicio: el estado de la red

**Inicio** se actualiza solo cada 30 segundos:

- **Disponibilidad de nodos**: total, UP, DOWN, WARNING y sin monitorear, según el último chequeo SNMP.
- **Sitios afectados**: sitios con al menos un nodo caído según el último estado guardado.
- **Alertas activas**: críticas, avisos, informativas y reconocidas, con enlaces a **Ver alertas** y **traps recibidos**.
- **Interfaces**: total, activas, con errores y con potencias degradadas. «sin datos» significa que todavía no hay ítems activos
  de ese tipo.
- **Poller** y **Servidor zt-nms**: si la recolección está en servicio y cómo está el servidor donde corre la web.
- **Resumen de red y asistente**: alcance, nodos disponibles, alertas abiertas y pendientes, y acceso a **Preguntar a la IA**.

Arriba hay tres atajos: **Importar nodos**, **Agregar nodo** y **Ver topología**.

## Qué significan los estados

| Estado | Significado |
|---|---|
| **UP** | El último chequeo SNMP respondió y no hay nada que advertir |
| **WARNING** | Respondió o falló de una forma que merece atención. La ficha dice el motivo: acceso SNMP rechazado, consulta fallida, sin respuesta en consultas consecutivas, reinicio reciente o una etapa de incorporación que falló |
| **DOWN** | El nodo figura caído en el último estado guardado; la alerta y la ficha del nodo explican en qué se basa |
| **Sin monitorear** | Todavía no hay un chequeo (por ejemplo, un nodo recién agregado) |

Los estados reflejan **el último chequeo guardado**, no una lectura en vivo.

## Idioma

La interfaz está en español e inglés. Cada usuario elige el suyo en **Contraseña → Idioma de la interfaz** (se guarda en su
usuario y vale en cualquier navegador). Sin elección guardada se usa el idioma del navegador. El selector también está en el pie de
cada página («Español · English»).

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| Falta una entrada del menú | Su rol no la permite o el módulo no está activo (`ZTNMS_MODULES`) |
| La interfaz sigue en español | Elija el idioma en **Contraseña → Idioma de la interfaz**; recargue con Ctrl+F5 |
| El pie de página dice una versión vieja | Esa instalación no se actualizó: repita la instalación con la versión nueva ([INSTALL.md](../../INSTALL.md), sección 4) |

## Enlaces

- Anterior: [02 · Inicio rápido](02-inicio-rapido.md) · Siguiente: [07 · Monitoreo](07-monitoreo.md)
