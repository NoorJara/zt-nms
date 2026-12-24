# 09 · Gráficos: series de tiempo

**Objetivo.** Ver y leer el histórico de lo que se monitorea.
**Permisos.** Todos. **Requisitos.** Ítems activos en un nodo ([07 · Monitoreo](07-monitoreo.md)) y al menos una ronda de recolección.

## Procedimiento

1. En la ficha del nodo, **Datos**.
2. Elija el **Período** (24 horas y otros) y pulse **Ver**.
3. Arriba se indica cuántos ítems están activos y la hora de la última lectura.
4. Enlaces: **Volver al nodo** y **Catálogo (qué monitorear)**.

![Datos de un nodo](../../capturas/demo-presentacion/datos.png)
*Figura 1. Gráficos de lo que se está monitoreando: temperatura de sensores, CPU, memoria, tráfico…*

## Cómo leer un gráfico

- **Línea continua**: lecturas válidas guardadas por el poller.
- **Hueco («Sin muestras»)**: no hubo lectura (antes de activar el ítem, o el equipo no respondió). No es un estado.
- **Punto**: una sola lectura en ese momento.
- En los ítems de **estado** (por ejemplo `up`/`down` de una interfaz), la leyenda distingue «estado esperado» de «estado no
  esperado».

Los datos crudos se conservan 30 días de fábrica y un agregado por hora se conserva más tiempo (365 días) (`ZTNMS_RETENTION_RAW_DAYS`,
`ZTNMS_RETENTION_1H_DAYS`; la purga la hace TimescaleDB y **Sistema → Salud** avisa si hay datos vencidos sin borrar).

## Resultado esperado

El gráfico muestra puntos a la cadencia del intervalo elegido. Si acaba de activar el ítem, espere la primera ronda.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| El gráfico está vacío | ¿El ítem está activo? ¿Pasó el intervalo? Revise **Sistema → Salud**: último trabajo útil y próximo sondeo previsto |
| Huecos en la línea | El equipo no respondió en esas lecturas: mire los eventos del nodo y su disponibilidad |
| Solo veo un punto | Hubo una única lectura en el período; amplíe el período o espere más rondas |

## Enlaces

- Anterior: [08 · Importación](08-importacion.md) · Siguiente: [10 · Alertas](10-alertas.md)
