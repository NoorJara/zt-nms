# 11 · Traps SNMP

**Objetivo.** Entender qué traps recibe zt-nms, cómo los explica y cómo convertirlos en alertas con reglas propias.
**Permisos.** Operador (reglas); lectura (ver). **Requisitos.** Equipos configurados para enviar traps SNMP v2c al servidor de
zt-nms (puerto UDP del servicio `zt-trapd`) y una credencial marcada **«usar para traps»**.

## Qué se recibe y qué se rechaza

`zt-trapd` recibe traps **SNMP v2c** y los explica con las MIB cargadas. **Alertas → Eventos y reglas de traps** tiene tres
subpestañas: **Traps recibidos**, **Reglas de traps** y **Correlación de loops L2**.

![Traps recibidos](../../capturas/demo-presentacion/traps.png)
*Figura 1. Traps recibidos, con filtros por tipo, OID, nodo u origen y últimas horas.*

| Estado | Qué significa |
|---|---|
| **recibido** | Llegó de un equipo conocido con una comunidad aceptada. Se asocia al nodo y a la interfaz exacta (por ejemplo `linkDown` con su `ifIndex`), y un enlace **Abrir** lleva a la alerta que abrió. Las variables completas se ven en «N variables» |
| **rechazado** | Llegó de un origen desconocido o con una comunidad no aceptada. Solo se aceptan comunidades de perfiles marcados «para traps». **La comunidad nunca se guarda** |

> **Límite actual.** Se reciben traps v2c. Los traps v1 y v3 están diferidos. No se probó con traps de equipos reales: el
> laboratorio usa un generador sintético.

## Traps explicados

Cada trap se muestra con su significado según las MIB cargadas (importe la del fabricante en **Operación → MIBs**). Sin definición
exacta se muestra el OID y se dice que no se pudo resolver. Desde un trap se abre la regla que lo vigila.

![Un trap ya interpretado](../../capturas/tuning/trap-interpretado.png)
*Figura 2. Un trap con su explicación según la MIB.*

## Reglas de traps

El operador define **qué trap abre una falla** visible en Inicio y en el chat: en **Reglas de traps** se elige el OID, las
condiciones, el agrupamiento (equipo + VLAN + MAC, por ejemplo), cuántas recepciones en qué ventana abren la alarma y qué trap la
cierra. Un trap al que le falte alguno de los campos de agrupamiento no cuenta y se informa. Si no hay trap de recuperación, la
alarma se cierra a mano: **el silencio no demuestra recuperación**.

## Correlación de loops L2

La subpestaña **Correlación de loops L2** une traps de MAC flapping con otras señales (cambios STP, estado de interfaces) para
sugerir un posible bucle de capa 2. Un trap de MAC flapping **por sí solo no demuestra un bucle**: el sistema lo presenta como
hipótesis.

## Ciclo de una alerta abierta por trap

| Abre por trap | Se cierra por sondeo |
|---|---|
| ![](../../capturas/ciclo-alarmas/8-trap-abre.png) | ![](../../capturas/ciclo-alarmas/9-trap-cerrada.png) |

## Resultado esperado

Los traps de equipos conocidos aparecen «recibidos» y asociados a su nodo e interfaz; los demás, «rechazados».

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| Todos los traps salen «rechazados» | La comunidad no pertenece a un perfil marcado «para traps», o el origen no es un nodo registrado |
| No llegan traps | El equipo debe apuntar a la IP del servidor y el puerto UDP de `zt-trapd` debe estar alcanzable; ráfagas grandes necesitan más buffer UDP (`sysctl net.core.rmem_max`) |
| El trap no se explica | Falta importar la MIB del fabricante |
| No se abre alerta con un trap | No hay una regla de trap que lo vigile, o no se alcanzó el umbral de recepciones |

## Enlaces

- Anterior: [10 · Alertas](10-alertas.md) · Siguiente: [12 · Topología](12-topologia.md)
