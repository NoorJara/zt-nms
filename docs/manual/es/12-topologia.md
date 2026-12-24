# 12 · Topología, mapa y fuentes de datos

**Objetivo.** Ver cómo se conectan los equipos, dónde están y qué pasa si uno cae.
**Permisos.** Lectura para ver; administrador para las fuentes de datos. **Requisitos.** Nodos descubiertos con acceso CLI (los
vecinos LLDP se leen por CLI).

## Topología

**Transporte → Topología**: grafo de la red con los **sitios como contenedores** y los equipos con su tipo.

- Los enlaces se **descubren por LLDP** (leído por CLI). La leyenda distingue **Pertenencia al sitio**, **LLDP observado**,
  **Inferido** (por descripción de interfaz, no por LLDP) y **Enlaces resumidos**.
- Hay buscador, zoom y filtros; **Comparar rutas OSPF** está arriba a la derecha.
- Al elegir un sitio, un nodo o un enlace se muestra su evidencia debajo del grafo.

![Topología](../../capturas/demo-presentacion/topologia.png)
*Figura 1. Grafo de la red con sitios y enlaces.*

## Impacto de un nodo

La ficha de un nodo muestra **Impacto si cae**: qué vecinos quedan afectados, calculado sobre los enlaces LLDP activos conocidos.
Si el nodo no tiene vecinos activos, el impacto no se puede calcular. **No hay todavía análisis de impacto de un enlace de transporte**
(espera datos reales).

## Mapa

**Inventario → Mapa**: los sitios sobre un mapa, con los enlaces de fibra, microondas y banda E que trae el grafo externo, y el tipo de
sitio en el borde del punto. El mapa base lo descarga el navegador (teselas de OpenStreetMap); si el administrador dejó
`ZTNMS_MAP_TILE_URL` vacío, solo se ven los puntos y enlaces. Las coordenadas de un operador **no se pisan** al sincronizar.

![Mapa de sitios](../../capturas/demo-presentacion/mapa.png)
*Figura 2. Mapa de sitios y enlaces.*

## Estado de un sitio

El estado de un sitio sale del de sus nodos (caídos, en advertencia, arriba, sin monitorear) y de sus alertas abiertas; se ve en
la lista de sitios y en el mapa.

## Fuentes de datos: un grafo externo, solo lectura

**Transporte → Fuentes de datos** (administrador) conecta sistemas externos **en solo lectura**; hoy, **Neo4j** con el grafo de
transporte. Acciones: **Probar conexión**, **Sincronizar ahora**, **Editar** y **Agregar fuente**. Si la fuente no responde, el
resto de zt-nms sigue funcionando. Lo que viene del grafo aparece en las fichas de sitio y de nodo («Transporte (grafo externo)» y
«En el grafo externo»), y lo importado entra como **no verificado**: nunca pisa lo descubierto.

![Fuentes de datos](../../capturas/demo-presentacion/fuentes.png)
*Figura 3. Fuentes de datos.*

![El grafo externo en la ficha de un sitio](../../capturas/demo-presentacion/neo4j-agg.png)
*Figura 4. «Transporte (grafo externo)» en la ficha de un sitio.*

> **Validación.** Solo se probó contra un grafo ficticio de laboratorio. La cobertura con el grafo y los datos MPLS/OSPF de una red
> real está pendiente.

## Resultado esperado

El grafo muestra los equipos agrupados por sitio y sus enlaces; el mapa ubica los sitios con coordenadas.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| No hay enlaces en el grafo | Los enlaces vienen de LLDP por CLI: el nodo necesita acceso CLI aceptado |
| Un sitio no aparece en el mapa | No tiene coordenadas |
| El mapa base está en blanco | `ZTNMS_MAP_TILE_URL` vacío, o el navegador no llega a las teselas |
| La fuente externa «no responde» | **Probar conexión**; se muestra el último dato guardado mientras tanto |

## Enlaces

- Anterior: [11 · Traps](11-traps.md) · Siguiente: [13 · Herramientas NOC](13-herramientas-noc.md)
