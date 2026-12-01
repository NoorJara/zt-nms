# Cómo elige zt-nms un pasaje de las guías (seguimiento de la #383, 2026-12-01)

Seguimiento sobre el código y sobre los datos de desarrollo (fixtures **sintéticos**), con una transacción de solo lectura y un motor que
solo anota lo que recibe. Las rutas son relativas a `src/ztnms/`.

## Veredicto: la recuperación es **textual**

Búsqueda de texto completo de PostgreSQL (`tsvector`/`tsquery`). **No es semántica ni híbrida:**

- La única consulta de recuperación es SQL con `websearch_to_tsquery`, `@@` y `ts_rank_cd` (`core/doc_search.py:86`).
- La extensión `vector` está instalada (migración 0001), pero ninguna tabla tiene columnas vectoriales ni hay consultas por distancia.
- `ZTNMS_AI_EMBED_MODEL` solo se declara en `core/config.py`: nadie lo lee. `document.indexed_at` está reservado y sin uso.

## Cómo se divide e indexa un documento

Al subirlo, el worker extrae el texto (`core/doc_index.py:67`) y guarda una fila por «página» en `document_page`. **No hay fragmentos
solapados ni de tamaño fijo en tokens.**

| Formato | Unidad que se guarda y se cita (`core/doc_extract.py`) |
|---|---|
| PDF | Página real; sin texto, OCR |
| Texto, Markdown, CSV, HTML | Páginas si trae saltos de página (texto); si no, secciones de unos 6.000 caracteres cortadas entre párrafos |
| DOCX, ODT | Saltos de página guardados en el archivo |
| CHM | Tema |

`tsv` es una columna generada con índice GIN. Cada página usa la configuración del idioma del documento (español o inglés con raíces y
sin acentos; otro, sin raíces) (migración 0007).

## La pregunta de la #383, de principio a fin

Pregunta: **«¿Qué reviso primero?»** con la #383 seleccionada.

1. **Navegador** (`web/static/js/home_chat.js`): `POST /api/v1/ai/chat` con `question`, `alert_id: 383` y `mode`.
2. **Alcance** (`modules/ai/chat.py:162`, `choose`): lee la alarma. No hace falta pedir nada más.
3. **Ruta** (`modules/ai/chat.py:682`, `answer`): una expresión regular reconoce «qué reviso» como diagnóstico (`diagnosis.asks`).
4. **Datos guardados** (`diagnosis.observed`): alarma, traps recibidos, significado según la MIB y regla que la abrió.
5. **Qué se busca** (`modules/ai/diagnosis.py:110`, `TOPICS`): el **tipo de alarma** (`macflap`) fija la consulta
   `"mac flapping" or "mac address flapping"`. **El texto de la pregunta no interviene en la búsqueda.**
6. **Búsqueda** (`core/doc_search.py:144`): en todos los documentos, sin filtros; devuelve las 20 páginas con mayor `ts_rank_cd`. En
   desarrollo coincide una: documento 77, sección 1, puntuación 0,20.
7. **Aplicabilidad** (`modules/ai/diagnosis.py:653`), con el fabricante, modelo y familia que zt-nms registra del equipo:

   | Orden | Caso |
   |---|---|
   | descartada | El documento declara **otro fabricante** que el equipo |
   | 0 | Coincide el modelo o la familia (por inclusión de texto) |
   | 1 | Mismo fabricante, documento sin modelo |
   | 2 | Mismo fabricante, otro modelo |
   | 3 | Sin confirmar: no se conoce el fabricante del equipo o del documento |

   La #383 queda en 3: ni el equipo ni la guía tienen fabricante.
8. **Orden de las páginas** (`modules/ai/diagnosis.py:705`): aplicabilidad; luego si la página nombra el tipo de puerto de la alarma;
   luego la puntuación de texto.
9. **Pasajes** (`modules/ai/diagnosis.py:613`, `steps`): de cada página se toman frases o elementos de lista que **empiezan con un verbo
   de comprobación** (revise, compruebe, verify…) y cuya frase, sección o título nombra el tema. Hasta 4 páginas y 20 comprobaciones;
   se omiten las que parecen órdenes al asistente. En la #383 salen cuatro (C1 a C4). Entre guías manda el orden anterior; dentro de una
   guía, el del documento.
10. **Respuesta:** «Revisa primero» es C1, literal. La cita lleva a `/documents/77/pages/1` con palabras de la frase resaltadas.

## Qué recibe el modelo

Con «Con modelo», en esta pregunta el modelo **solo ordena** (`modules/ai/diagnosis.py:825`). Recibe una instrucción fija y este mensaje
(literal, capturado sobre los datos de desarrollo):

```text
Datos:
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumó 1 más: 4 en total en la misma alarma.
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 3 d), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1).
Última observación de la alerta: 2026-11-27 23:35 UTC.
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7).
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7).
Comprobaciones citadas, en el orden de la guía:
C1: Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
C2: Compruebe el estado de spanning tree de la VLAN, porque un cambio de topología o un puerto en estado inesperado puede explicar el movimiento.
C3: Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
C4: Verifique si hay tráfico de broadcast anormal en la VLAN antes de tratarlo como un bucle, porque el MAC flapping solo no lo demuestra.
```

**No recibe** la pregunta, el nombre de la guía, la aplicabilidad ni la página; solo los 5 primeros datos (aquí quedan fuera dos traps).
Devuelve un orden y, si lo cambia, un motivo que debe citar la guía o los datos; si no cumple, se conserva el orden de la guía
(`modules/ai/priority.py`). El texto de los pasos nunca lo escribe.

## Las otras vías

| Vía | Búsqueda | Equipo | Qué recibe el modelo |
|---|---|---|---|
| Diagnóstico de una alarma («qué reviso», «por qué se abrió», «las demás») | Términos fijos del tipo de alarma | Aplicabilidad, como arriba | Hasta 5 datos y las comprobaciones |
| «Analizar con IA» y texto libre sobre una alarma, con modelo (`modules/ai/analysis.py:253`) | La misma | La misma | Hasta 14 datos, las comprobaciones y la pregunta; tampoco la aplicabilidad |
| Texto libre sobre una alarma, sin modelo | No busca | — | — |
| Equipo o red, con reglas (`modules/ai/chat.py:295`) | **Las palabras de la pregunta** (deben aparecer todas), 3 resultados | **No se usa** | — |
| Equipo o red, con modelo | El modelo elige la consulta (`docs_search`) | Filtro de fabricante solo si el modelo lo pide | Lo que devuelvan las herramientas |

## Limitaciones que importan antes del grafo

1. **Sin sinónimos ni significado:** una guía que diga «inestabilidad de direcciones MAC» no coincide con la consulta de la #383.
2. **Tipos sin tema** en `TOPICS` no buscan documentación.
3. **Corte antes de aplicabilidad:** se examinan las 20 páginas mejor puntuadas por texto; en un corpus grande, la guía del modelo exacto
   podría quedar fuera.
4. **«Sin confirmar» queda detrás de «otro modelo»** en el orden.
5. **No se usan** la versión de software ni el tipo de documento.
6. **Solo se extraen frases que empiezan por un verbo de la lista:** tablas, notas o pasos redactados de otra forma no aparecen.
7. **Equipo o red:** la búsqueda por las palabras de la pregunta puede citar una guía de otro equipo sin advertirlo; «Cómo se obtuvo
   esta respuesta» lo declara como «No evaluada».
8. Solo está probado con un corpus pequeño y guías sintéticas: **no consta que seleccione bien en documentación real**.
