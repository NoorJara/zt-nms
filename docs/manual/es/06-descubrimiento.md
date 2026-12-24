# 06 · Descubrimiento: cómo zt-nms conoce un equipo

**Objetivo.** Entender qué hace el descubrimiento, qué muestra y qué hacer cuando algo no se descubre.
**Permisos.** Operador para lanzarlo; lectura para ver el resultado.
**Requisitos.** Un nodo con credencial ([05 · Inventario](05-inventario.md)).

## Qué hace

Al agregar un nodo, y cada vez que usted pulsa **Re-descubrir**, zt-nms:

1. **Identifica** el equipo: fabricante, familia, modelo, versión y sistema operativo, a partir de lo que el equipo informa
   (`sysObjectID`, `sysDescr`). Un **perfil** describe cómo entender cada familia de equipos; no hay plantillas por modelo.
2. **Descubre lo que expone**: interfaces, sensores, protocolos y su estado, por **SNMP**.
3. **Lee lo que SNMP no entrega**, por **CLI de solo lectura** (SSH/Telnet) con comandos de una lista permitida del perfil. Los
   **vecinos LLDP se descubren solo por CLI**, nunca por SNMP.
4. **Construye el catálogo** de lo hallado, agrupado por categoría, listo para que usted elija ([07 · Monitoreo](07-monitoreo.md)).

Si el equipo no responde, el nodo se guarda igual y la ficha explica el motivo. Una etapa que falla no deja el nodo a medias en
silencio: la ficha la muestra y **Re-descubrir** repite el proceso completo.

## Cuándo se vuelve a descubrir

Además de a pedido, hay un **redescubrimiento periódico** de cada nodo (cada 24 horas de fábrica, `ZTNMS_REDISCOVERY_INTERVAL_S`), con
un diff: lo nuevo aparece, y lo que desapareció se marca «No observado tras completar el descubrimiento» en lugar de borrarse.
Una política puede fijar otro intervalo y una ventana horaria (**Monitoreo → Cómo recolectar**).

![Catálogo resultante del descubrimiento](../../capturas/demo-presentacion/catalogo.png)
*Figura 1. El catálogo es el resultado del descubrimiento: solo lo que el equipo realmente tiene.*

## Cargar las MIBs de los fabricantes

Para que zt-nms explique con nombres los objetos y traps de un fabricante, importe sus MIB en **Operación → MIBs** (una vez por
instalación; ver [INSTALL.md](../../INSTALL.md), sección 3.1). Una MIB que «falta dependencia» pide importar primero el módulo
indicado; las que lo esperaban se recompilan solas.

## Resultado esperado

La ficha muestra la identificación completa y el catálogo tiene ítems por categoría. En **Operación → Eventos** queda el registro de
cada descubrimiento y de sus cambios.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| El equipo no se identifica | Credencial SNMP, alcance de red desde el servidor y que el equipo permita SNMP desde esa IP |
| La ficha dice que no hay vecinos LLDP | Los vecinos se leen por CLI: el nodo necesita método de acceso y credencial CLI, y haber aceptado su identidad SSH |
| Faltan categorías (ópticas, radio…) | El perfil del equipo no las describe o el equipo no las expone. Un ítem por OID cubre lo que falte (ver [08](08-importacion.md)) |
| Un ítem desapareció del catálogo | Se marcó «No observado tras completar el descubrimiento»: no se borra; revise si el equipo aún lo expone |
| El primer descubrimiento no llegó a registrarse | No hay reintento automático: use **Re-descubrir** en la ficha |

## Enlaces

- Anterior: [05 · Inventario](05-inventario.md) · Siguiente: [07 · Monitoreo](07-monitoreo.md)
