# 10 · Alertas

**Objetivo.** Atender, entender y cerrar alertas, y ajustar las reglas que las generan.
**Permisos.** Operador (reconocer, editar reglas); lectura (ver). **Requisitos.** Ítems monitoreados o traps recibidos.

## Las cuatro pestañas

**Monitoreo → Alertas** tiene: **Activas**, **Historial**, **Eventos y reglas de traps** y **Reglas de métricas**.

![Alertas activas](../../capturas/demo-presentacion/alertas.png)
*Figura 1. Alertas activas: contadores por severidad y filtros.*

**Activas** muestra contadores por severidad (críticas, avisos, informativas, reconocidas) y filtros por **Estado**, **Severidad**,
**Sitio**, **Tipo**, **Nodo** y fechas. Cada fila trae severidad, alerta (con enlace al detalle), nodo, sitio, desde cuándo, estado
y el botón **Reconocer**.

## Procedimiento: atender una alerta

1. En **Activas**, abra la alerta para ver su **detalle**: severidad y estado, nodo, origen (trap SNMP o regla de métrica), cuándo se
   abrió y, si se cerró, **cuándo y por qué**.
2. Revise la **evidencia** y la **Línea de tiempo**, un registro de solo anexar: nada se edita ni se borra.
3. **Reconocer** significa que usted tomó nota; **no la cierra**.
4. **Preguntar por esta alarma** abre el asistente ya acotado a esa alerta ([14 · Inteligencia artificial](14-ia.md)).

![Detalle de una alerta abierta por un trap](../../capturas/demo-presentacion/alerta-trap.png)
*Figura 2. Detalle de una alerta: origen, evidencia y línea de tiempo.*

## Cuándo se cierra una alerta

Una alerta se cierra sola **solo con evidencia**: por ejemplo, un sondeo posterior que muestra el puerto «up». Si un ítem deja de
monitorearse o la regla cambia, la alerta se cierra *sin recuperación confirmada* y la línea de tiempo lo dice. Nunca se declara una
recuperación que la evidencia no sostiene.

## Alarma de un nodo sin respuesta

Cuando se abre la alerta de un nodo que dejó de responder, zt-nms corre un **diagnóstico de solo lectura** ligado a ese episodio:
ICMP → SNMP → SSH/Telnet por la IP de gestión y, solo si todo eso falla, la **línea de consola SAFE** del nodo (con la identidad
verificada antes de enviar comandos). Cada intento queda registrado con su resultado, hora y vía.

La alerta trae además un **informe de transporte y evidencia**: el tramo probable, qué permite señalarlo, qué pasó, la causa
probable, qué revisar primero, la evidencia a favor y en contra, los datos que faltan, la guía citada y las auditorías de las
últimas 24 h. Distingue lo observado de lo registrado en el mapa y no declara una causa que la evidencia no sostiene. Lo redacta
zt-nms con reglas, sin modelo de lenguaje.

![Informe de la alarma de un nodo sin gestión](../../capturas/consola-safe/informe-alarma.png)
*Figura 3. Informe de transporte y evidencia.*

## Reglas de métricas

**Reglas de métricas** define umbrales por regla; el editor tiene **vista previa**. Los valores de fábrica vienen de un archivo de
reglas (CPU, memoria, temperatura, interfaz caída, errores, potencia óptica…) y se pueden ajustar por lote o por nodo.

![Editor de reglas con vista previa](../../capturas/ronda-3/regla-editor-vista-previa.png)
*Figura 4. Editor de una regla de métrica con vista previa.*

## Ciclo de vida de una alarma

Una alarma puede abrirse, empeorar, mejorar y recuperarse; si el equipo deja de responder se abre la de nodo sin respuesta, y si el
ítem se desactiva se cierra sin recuperación. La galería de `docs/capturas/ciclo-alarmas/` recorre el ciclo completo:

| 1 · abre | 2 · empeora | 3 · mejora | 7 · se recupera |
|---|---|---|---|
| ![](../../capturas/ciclo-alarmas/1-abre.png) | ![](../../capturas/ciclo-alarmas/2-empeora.png) | ![](../../capturas/ciclo-alarmas/3-mejora.png) | ![](../../capturas/ciclo-alarmas/7-se-recupera.png) |

## Resultado esperado

Las alertas abiertas reflejan problemas reales y se cierran con evidencia; el historial conserva cuándo y por qué.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| No se abre alerta para una caída | El ítem debe estar monitoreado y la regla activa (**Reglas de métricas**) |
| La alerta no se cierra sola | Falta una lectura posterior que pruebe la recuperación: no se cierra por silencio |
| Demasiados avisos de un umbral | Ajuste el umbral de la regla (por lote o por nodo) con la vista previa |
| Una alerta dice «cerrada sin recuperación confirmada» | El ítem dejó de monitorearse o la regla cambió; no hubo evidencia de recuperación |

## Enlaces

- Anterior: [09 · Gráficos](09-graficos.md) · Siguiente: [11 · Traps SNMP](11-traps.md)
