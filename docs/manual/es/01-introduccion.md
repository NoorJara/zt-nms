# 01 · Introducción

**Objetivo.** Entender qué es zt-nms y cómo piensa, antes de tocar la pantalla.
**Permisos.** Ninguno. **Requisitos.** Ninguno.

## Qué es

zt-nms es un sistema de gestión de red (NMS) para redes de transporte con equipos de varios fabricantes: Cisco, Huawei, Ericsson,
Raisecom, transporte óptico y de microondas, MPLS. Se agrega un equipo con su dirección IP y un perfil SNMP (v2c o v3): el sistema
**lo identifica solo**, **descubre lo que expone** y le muestra al operador un **catálogo** para que elija qué monitorear.

![Estado de la red: lo primero que se ve al entrar](../../capturas/demo-presentacion/inicio.png)
*Figura 1. Inicio («Estado de la red»): disponibilidad de nodos, alertas, interfaces y salud del propio sistema.*

## «Sin plantillas»

En otros sistemas se mantiene una plantilla por modelo de equipo. Aquí no:

- el **perfil** describe *cómo entender* un equipo (cómo identificarlo, qué tablas leer);
- el **catálogo** muestra *lo que ese equipo realmente tiene* (interfaces, sensores, protocolos, vecinos);
- la **política** solo dice *cómo y cuándo* recolectar, nunca una lista de OIDs ni de métricas por tipo de equipo.

Lo que el equipo no expone no aparece, y nada se monitorea hasta que el operador lo confirma.

## El flujo, de punta a punta

1. **Alta del nodo** (a mano, por planilla o importando desde otros sistemas): IP, sitio y credencial.
2. **Introspección automática**: identifica fabricante, familia, modelo y sistema operativo; descubre interfaces, sensores,
   protocolos y vecinos, por SNMP y, para lo que SNMP no entrega, por comandos de **solo lectura** (SSH/Telnet) de una lista
   permitida.
3. **Catálogo** agrupado por categoría (sistema, interfaces, ópticas, protocolos, entorno…).
4. **El operador elige qué monitorear**, equipo por equipo o con selección masiva y políticas reutilizables.
5. **Recolección, alertas y eventos** sobre lo elegido: series de tiempo, reglas, traps SNMP y notificaciones.

## Piezas del sistema

| Pieza | Qué hace |
|---|---|
| Web (`zt-api`) | La interfaz y la API que usa este manual |
| Poller | Recolecta las métricas elegidas |
| Worker | Descubrimiento, alertas, topología, diagnósticos de alarma, sincronización con fuentes externas y tareas de IA |
| `zt-trapd` | Recibe traps SNMP |
| Base de datos | PostgreSQL con TimescaleDB: inventario, series de tiempo y auditoría |
| Respaldo (`zt-backup`) | Respaldo diario programado de la base |

## Lo que zt-nms no hace

- **No cambia nada en la red.** La CLI de los equipos es solo de lectura (`display`/`show` de una lista permitida del perfil) y
  nunca hay modo de configuración ni texto libre.
- **No guarda claves a la vista.** Las credenciales SNMP y CLI se guardan cifradas y no se vuelven a mostrar.
- **No afirma lo que no puede probar.** Una alarma se cierra sola solo con evidencia (por ejemplo, un sondeo posterior que muestra
  el puerto «up»), y el asistente de IA solo responde con datos que el sistema ya guardó.

## Qué está validado

Todo se probó en un **laboratorio con equipos simulados**. La validación con equipos reales de una red de producción está
pendiente y se declara así en cada capítulo que depende de ella.

**Siguiente:** [02 · Inicio rápido](02-inicio-rapido.md).
