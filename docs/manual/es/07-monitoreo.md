# 07 · Monitoreo: elegir qué recolectar

**Objetivo.** Elegir, del catálogo de un equipo, las métricas que se van a recolectar, y dejar esa elección como política
reutilizable.
**Permisos.** Operador (elegir y aplicar políticas); administrador (**Cómo recolectar**).
**Requisitos.** Un nodo ya descubierto ([02 · Inicio rápido](02-inicio-rapido.md)).

## Cómo funciona

zt-nms no usa plantillas. Tras el descubrimiento muestra **lo que el equipo realmente tiene**, agrupado por categorías (sistema,
interfaces, ópticas, protocolos, entorno…). Usted elige qué activar; hasta que lo confirme, **nada de eso se consulta de forma
periódica** (el chequeo de disponibilidad y el redescubrimiento sí corren: ver «Qué tráfico genera» en el capítulo 02).

> **Marcar no activa nada.** Una casilla marcada solo prepara la selección. El monitoreo empieza cuando usted confirma la revisión.

## Procedimiento: elegir las métricas de un nodo

1. **Inventario → Nodos.** En la fila del nodo, el enlace **«N ítems»** abre su catálogo (también desde la ficha: **Abrir
   catálogo**).
2. Expanda la categoría que le interesa. Cada ítem muestra una **casilla**, una marca **★** si es *recomendado*, su **lectura
   actual** y un **intervalo** de sondeo propuesto, en segundos, que usted puede cambiar.
3. Marque lo que quiere recolectar. Los botones por categoría ayudan:
   - **Marcar recomendados**: los ★ de esa categoría en este equipo;
   - **Marcar recomendados por la flota**: los recomendados por el perfil más lo que ya monitorean los nodos similares a este (solo aparece si hay una flota con la que comparar);
   - **Marcar toda la categoría** y **Desmarcar la categoría**.
4. Revise los intervalos. Abajo, la barra muestra «**Encontrados · elegidos · por activar**».
5. Pulse **Revisar selección**: abre la página «Confirmar monitoreo de…» con la lista de lo que se va a activar y lo que ya estaba activo.
6. Pulse **Activar monitoreo de N ítems** (por ejemplo «Activar monitoreo de 10 ítems»). Solo ahí empieza la recolección; **Volver sin cambios** la cancela.

![Catálogo de un nodo con selección](../../capturas/demo-presentacion/catalogo.png)
*Figura 1. Catálogo: casillas, ★ de recomendados, lectura actual, intervalo (300 s) y la barra «Encontrados · elegidos · por
activar» con **Revisar selección**.*

## Políticas: elegir para muchos equipos

**Monitoreo → Qué monitorear** guarda **políticas**: qué activar del catálogo de cada equipo, por categoría y con selectores como
«solo interfaces UP». Una política **nunca** contiene listas de OIDs ni de métricas por tipo de equipo; se aplica a lo que cada
equipo realmente expone. Puede aplicarse a un nodo, a una selección, a un fabricante, a un sitio o a un rol, y **también a lo que se
descubra después**.

![Políticas de monitoreo](../../capturas/demo-presentacion/que-monitorear.png)
*Figura 2. Monitoreo → Qué monitorear.*

## Cuándo y con qué frecuencia se recolecta

**Monitoreo → Cómo recolectar** (administrador) fija las **ventanas semanales** de monitoreo y de redescubrimiento, los intervalos
y el presupuesto de descubrimiento. Los valores se heredan en este orden: **global → sitio → rol → nodo**; el más específico
prevalece.

![Cómo recolectar](../../capturas/demo-presentacion/como-recolectar.png)
*Figura 3. Monitoreo → Cómo recolectar.*

## Resultado esperado

Los ítems confirmados quedan activos. Tras las primeras muestras, **Datos** en el nodo muestra sus gráficos con un selector de
**Período**; arriba indica cuántos ítems están activos y la hora de la última lectura.

![Datos de un nodo](../../capturas/demo-presentacion/datos.png)
*Figura 4. Datos: series de tiempo de lo que se monitorea.*

## Errores frecuentes

| Síntoma | Qué hacer |
|---|---|
| Marqué ítems y no hay datos | Falta confirmar: pulse **Revisar selección** y luego **Activar monitoreo de N ítems** |
| El ítem está activo pero el gráfico está vacío | Espere la primera ronda según el intervalo; si pasa mucho más tiempo, vea **Sistema → Salud**: el *último trabajo útil* y el *próximo sondeo previsto* del recolector |
| Faltan datos de un ítem que antes había | Revise las credenciales del equipo y que el nodo siga respondiendo (estado en Inicio y en la ficha) |
| Las ópticas, la radio u otra categoría no aparecen | El equipo no las expone o el descubrimiento no las leyó: vea el motivo en la ficha y use **Re-descubrir** |
| Quiero desactivar una métrica | En el catálogo, desmárquela y confirme la revisión; también puede **Activar/desactivar un ítem** en una selección de nodos desde la lista de Nodos |

## Enlaces

- Anterior: [03 · Interfaz](03-interfaz.md)
- Salud del recolector: manual anterior §9 · Gráficos: manual anterior §8
- Políticas: [`ARCHITECTURE.md`](../../ARCHITECTURE.md)
