# Roadmap — zt-nms

Regla: un hito a la vez. Un hito se cierra solo cuando cumple **todos** sus criterios y `make test` pasa.
Estado: ⬜ pendiente · ◐ parcial · ✅ terminado

> **Nota de numeración:** Claude Code mantiene su propia secuencia interna de milestones (con sub-commits).
> Este roadmap es la referencia canónica del alcance; la implementación puede agrupar o dividir hitos.

## Estado vigente (2026-12-08): porcentajes

**General: 78 % construido y probado en laboratorio** (promedio simple de M0–M18; 85 % sin contar M11, en pausa,
y M18, sin empezar). **Validado en terreno: 0 %**: nada se ha probado en la red del operador ni contra equipos reales.

Método: cada criterio vale 1 (cumplido en laboratorio), 0,5 (en parte) o 0; el porcentaje es la media del hito. «n/a» = el
hito no depende de terreno. No mide esfuerzo ni calidad: los hallazgos abiertos están en la sección de límites.

| Hito | Laboratorio | Criterios | Terreno | En parte o sin hacer | Falta para cerrarlo |
|---|---|---|---|---|---|
| M0 · Esqueleto y laboratorio | **100 %** | 3 de 3 | n/a | — | — |
| M1 · SNMP e identificación | **100 %** | 3 de 3 | 0 % | — | Confirmar variantes de la red |
| M2 · Base de MIB | **88 %** | 3,5 de 4 | n/a | MIB de fabricante (algunas no compilan) | MIB de radio y placas OptiX |
| M3 · Discovery y catálogo | **100 %** | 3 de 3 | 0 % | — | Cobertura en equipos grandes |
| M4 · Poller y series | **100 %** | 4 de 4 | 0 % | — | Cadencia con carga real (ver M16) |
| M5 · Alertas y traps | **80 %** | 4 de 5 | 0 % | traps v1/v3 (diferidos) | Traps v3; recibir un trap real |
| M6 · Interfaz de operación | **92 %** | 5,5 de 6 | 0 % | estados coherentes y móvil | Estados que difieren entre pantallas; aceptación del flujo |
| M7 · Topología, laboratorio y empaquetado | **80 %** | 4 de 5 | 0 % | bundle del código actual; guía de dimensionamiento | Bundle nuevo; instalar en otro servidor |
| M7b · Alcance V1 operativa (adenda) | **29 %** | 2 de 7 | 0 % | restauración interrumpida certificada; canales extra; mantenimiento; disponibilidad; traps v1/v3 | Diferido por decisión (opción A) |
| M8 · Sitios e importación masiva | **100 %** | 5 de 5 | 0 % | — | Nombres reales |
| M9 · Salud del NMS | **89 %** | 8 de 9 | 0 % | recursos por contenedor (excepción) | — |
| M10 · Discovery completo y selección masiva | **88 %** | 3,5 de 4 | 0 % | discovery exhaustivo (sin QoS, ARP/MAC, LSDB) | Verificar las tablas Huawei en un equipo |
| M11 · Perfiles de transporte (en pausa) | **36 %** | 2,5 de 7 | 0 % | MINI-LINK; OptiX/RTN; Cisco coherente; DWDM; Raisecom; categorías (1 de 3) | En pausa por tu decisión |
| M12 · Neo4j de solo lectura | **100 %** | 4 de 4 | 0 % | — | Grafo real |
| M13 · Ruta IP/MPLS y transporte con impacto | **50 %** | 3,5 de 7 | 0 % | LSP (sin pantalla); vista de servicio; impacto combinado; redundancia; BGP/VRF | BGP/VRF, servicio, datos MPLS |
| M14 · Migración Zabbix/PRTG | **75 %** | 3 de 4 | 0 % | prueba de 100 hosts | Prueba de 100 hosts |
| M15 · Anomalías, RAG y agente | **88 %** | 3,5 de 4 | 0 % | RAG (textual, sin vectores) | Corpus y eventos reales; búsqueda semántica |
| M16 · Escala de 1.000 nodos | **50 %** | 2,5 de 5 | 0 % | caché de sesiones (solo v2c); 1.000 nodos 24 h; guía basada en eso | Ensayo de 24 h |
| M17 · Loops L2 por traps | **62 %** | 2,5 de 4 | 0 % | mapeos por fabricante; correlación con contadores | Traps reales |
| M18 · Afectación por tecnología | **0 %** | 0 de 3 | 0 % | modelo de cobertura; vista; criterio sitio caído | Todo |

M7b es una adenda y no entra en el promedio.

| Módulo | Laboratorio | Terreno | Qué es | En parte o sin hacer | Falta |
|---|---|---|---|---|---|
| `about` | **100 %** | 0 % | Versión, módulos y salud | — | — |
| `snmp` | **100 %** | 0 % | Cliente SNMP | — | Equipos reales |
| `discovery` | **70 %** | 0 % | Alta, identificación, catálogo, importación | garantía de selección en todos los caminos; alta por hostname | Límites aceptados de lotes |
| `mibdb` | **83 %** | 0 % | Base de MIB | MIB de fabricante | MIB que no compilan |
| `cli` | **60 %** | 0 % | SSH/Telnet de solo lectura | identidad SSH (Telnet sin ella); LLDP Raisecom (sintético); LLDP Ericsson | Parsers Raisecom y Ericsson |
| `topology` | **75 %** | 0 % | Grafo, impacto y OSPF | impacto; LSP | Datos reales |
| `selfhealth` | **50 %** | 0 % | Salud y autodiagnóstico | estado por módulo (evidencia a veces débil); recursos por contenedor | — |
| `datasources` | **100 %** | 0 % | Fuentes externas (Neo4j) | — | Grafo real (SQL es solo una propuesta) |
| `validators` | **100 %** | 0 % | Validadores declarativos | — | Reglas contra equipos reales |
| `poller` | **75 %** | 0 % | Recolección | escala 1.000 | Ensayo de escala |
| `alerting` | **58 %** | 0 % | Alarmas, traps y avisos | ntfy sin probar en servidor real; otros canales; mantenimiento | Canales y mantenimiento |
| `ai` | **75 %** | 0 % | Asistente | RAG textual; API externa sin probar en vivo | Corpus real |
| `connectors` | **0 %** | 0 % | Paquete vacío (lo cubre datasources) | sin contenido | Retirar o implementar |

Fuera de los módulos: la consola SAFE (ADR-094 a 105) está probada solo con simuladores; el paquete `trapd` está vacío (el
receptor de traps vive en `alerting`).

### Límites aceptados y cerrados (2026-12-08)

Decisión del usuario: se documentan y **no** se corrigen en esta etapa.

| Límite | Efecto | Cómo operar |
|---|---|---|
| A3 | Reconfirmar un lote en marcha puede mezclar opciones y atribuirlas a otra persona | No reconfirmar un lote en marcha |
| A4 | El evento dice «reglas de la carga» aunque las cambiara la ficha | Mirar el autor, que es correcto |
| A5 | Con políticas superpuestas el evento no reconstruye toda la decisión | Evitar superponer políticas |
| B3 | Varios «Probar ahora» simultáneos repiten las pruebas, sin plazo global | Un operador a la vez |
| B5 | Muestra SNMP cortada antes de buscar credencial; v3 authPriv reintenta sin privacidad | No usar «Probar ahora» como prueba de v3 cifrado |
| Alta | Nodos de la versión anterior en modo política aún aplican una asociación de carga sin autor | Revisar las asociaciones tras actualizar |
| Alta | «Probar ahora» consulta con su comunidad la IP nueva de un nodo editado | Redescubrir antes de probar |
| Selección | La limpieza de lo no elegido puede borrar selecciones antiguas; guardar la ficha sin marcas recupera categorías viejas; un OID de lote se activa en nodos «elegir después» | Revisar «Qué monitorear» tras cerrar una carga o guardar una ficha |
| Walk | El anonimizador deja pasar datos reales | Walk y anonimizado solo dentro de la red |
| Mapa | El valor de fábrica usa teselas públicas | Vaciar `ZTNMS_MAP_TILE_URL` |
| **Neo4j sin TLS (alto, de Codex)** | `bolt://` cifra nada ni prueba la identidad del servidor: con una dirección numérica nadie la redirige por nombre, pero quien esté en la red puede suplantar ese extremo y recibir la contraseña; `localhost` puede llegar a otro proceso local. `bolt+ssc://` y `neo4j://` ya no se aceptan | **Límite conocido del laboratorio: revisarlo antes de conectar a un Neo4j o equipo real**; para uso real, `bolt+s://` con certificado verificado y una cuenta de solo lectura |
| Resumen del walk | Quien edite a la vez el walk, el `.meta`, el aviso y el plan puede fabricar una captura coherente | El resumen detecta accidentes, no falsificaciones; los archivos son solo para uso propio |
| Clave de la instalación | La etiqueta de la contraseña de Neo4j depende de cómo está escrita `ZTNMS_SECRET_KEY`: una grafía equivalente obliga a reescribirla | No reescribir la clave; si cambia, reescribir las contraseñas de las fuentes |

Las secciones siguientes son historia; si difieren de esta, manda esta.

## Estado al 2026-12-05 (historia)

### Auditoría de autorización y autodiagnóstico (2026-12-07, `e1009ff`, migración 0044)

`:8501` sirve `e1009ff`; suite **1734 pasadas, 0 fallidas**. ADR-107 (quién autorizó cada política) y ADR-108 (Sistema → «Estado
por módulo») implementados. **Codex sobre `eedc3d8`: laboratorio con observaciones; equipos reales no aprobada.** Abiertos los
más graves: reglas de una carga «elegir después» que se aplican sin autor al redescubrir; política preasociada que se activa al
elegir otra; secreto de Neo4j hacia un destino cambiado desde «Probar ahora» (detalle en HANDOFF).

### Propiedad solo de la carga (2026-12-07, `41e5f6f`, sin migración)

Decisión del usuario: la propiedad cubre la carga y su revisión; el inventario es compartido. `:8501` sirve `41e5f6f`; suite
**1728 pasadas, 0 fallidas**. **Codex: laboratorio con observaciones; equipos reales no aprobada**: quedan casos que exigen datos
anómalos o anteriores al cambio (0 encontrados en dev y `:8501`; detalle en HANDOFF). Sigue abierta la auditoría de quién
autorizó la política.

### Propiedad de los lotes (2026-12-07, `c5af199`, sin migración)

`:8501` sirve `c5af199`. Suite **1727 pasadas, 0 fallidas**. **Codex: laboratorio con observaciones; equipos reales no aprobada.**
La propiedad quedó cerrada en las rutas de revisión, OID y alcance «lote», pero no en: lotes sin dueño, alcance «lote» vacío,
nodos ajenos en la prueba OID e importaciones heredadas. Queda por decidir si la propiedad se extiende a nodos y políticas
(detalle en HANDOFF). Sigue abierta la auditoría de quién autorizó la política.

### Regla de revisión y seguridad de `a514177` (2026-12-07)

**Desde hoy revisan solo Claude Code (implementa y prueba) y Codex (funcionalidad y seguridad); Antigravity está retirado**
(ADR-106, `CLAUDE.md`, `AGENTS.md`; script `scripts/revision_codex.sh`). **Seguridad de `a514177` por Codex: laboratorio con
observaciones; equipos reales no aprobada** (`dist/proofs/ux/lote2/seguridad/codex-informe.md`). Suite 1726/0 y dictamen funcional
sin cambios. Hallazgos, sin corregir:

| Gravedad | Hallazgo |
|---|---|
| **Alta (equipos reales)** | Las rutas de revisión del lote (`/review`, `/review/apply`, `/review/save-policy`, `/review/close`, `/review/retry`, `/oid/*`, `/gap`, `/found`, `/results`) **no comprueban propietario**, a diferencia de la vista previa, la confirmación, el cancelar y el descartar. Con `mark_named`, un operador puede cambiar el modo de los nodos de un lote ajeno y levantar su retención. También «Aplicar política» con alcance `lote` |
| Media | **Auditoría:** el alta con política no registra la opción ni la política; `candidate.confirm` omite acción, política, nodos e ítems; con alcance `nodes` no quedan los ids; `batch.policy_saved` no guarda el lote completo ni los nodos cambiados; el redescubrimiento `named` activa sin autor (`created_by` nulo). Hoy no se puede reconstruir quién autorizó una activación diferida |
| Media | CSRF grande: el formulario de hasta 100 000 campos se analiza antes del permiso (un `VIEWER` puede forzarlo) y sin tope de bytes; cuatro rutas conservan el límite normal con token en cabecera |
| Media | El detalle de un ítem de estado lee toda la serie del período antes de recortar la tabla a 200 (cualquier `VIEWER`) |
| Positivo | Un `VIEWER` no puede cambiar el monitoreo por las rutas revisadas; escapes y credenciales sin exposición nueva |

Orden sugerido si se corrige: propiedad de lotes y auditoría de la decisión primero (son lo que más pesa para equipos reales).

### Límites del piloto aceptados: importaciones en curso (2026-12-07)

Decisión del usuario: las cinco observaciones de Codex sobre `a514177` **se documentan como límite del piloto** y no se corrigen
ahora. Ninguna activa monitoreo sin decisión expresa; afectan solo a quien cambia de opinión **mientras un lote se está creando**.
Mientras no se corrijan, la forma segura de operar es esta:

| Límite | Qué hacer en el piloto |
|---|---|
| Asociar una política al lote mientras se crean nodos puede dejar el lote mezclado | Esperar a que el progreso del lote termine antes de asociar la política |
| La vista previa oculta «Aplicar la política» si las filas solo traen `named` | Elegir la política en el formulario de la carga, no solo asociarla desde la revisión |
| Asociar desde «Qué monitorear» con alcance lote no alcanza a las filas pendientes | Asociar el lote desde la pantalla de revisión del lote, no desde «Qué monitorear» |
| Reconfirmar un lote activo conserva el `discover` original | No reconfirmar un lote en marcha; cargarlo de nuevo si hay que cambiar de acción |
| Las filas pendientes conservan la retención tras cerrar la revisión | Cerrar la revisión cuando el lote ya terminó de crear nodos |

Cierre: una prueba que recorra el POST, un trabajo activo y el cierre, con bloqueo de filas, más la revisión de seguridad de Codex
(cuota agotada hasta ~2026-12-12). Hasta entonces `a514177` **no se recomienda para equipos reales**.

### Lote retomado y filas pendientes (2026-12-06, `a514177`, sin migración)

`:8501` sirve `a514177` (datos conservados). **Suite completa: 1726 pasadas, 0 fallidas, 7 omitidas, 7 excluidas; código 0.**
**Codex: laboratorio con observaciones; equipos reales no aprobada.** Las dos observaciones mejoran pero no quedan cerradas en todos
los caminos. Codex **no halló** una alta que aplique una política sin decisión expresa. **Antigravity: sin revisar** (cuota
agotada, ~144 h); la revisión de seguridad de `a514177` queda pendiente. Hallazgos nuevos de Codex, sin corregir, todos en
importaciones en curso: (1) carrera: asociar la política mientras el worker crea un bloque puede dejar el lote mezclado;
(2) la vista previa oculta «Aplicar la política» si las filas solo traen `named`; (3) asociar desde «Qué monitorear» con alcance
`lote` no llama a `mark_named`; (4) reconfirmar un lote activo conserva el `discover` original y puede terminar sin descubrir;
(5) las filas pendientes conservan la retención después de cerrar la revisión. Decisión del usuario (2026-12-07): documentarlas como límite del piloto
(sección anterior).

### Corrección de la regresión del lote (2026-12-06, `fdd7323`, sin migración)

`:8501` sirve `fdd7323` (datos conservados). **Suite completa: 1725 pasadas, 0 fallidas, 7 omitidas, 7 excluidas; código 0.**
**Codex: laboratorio con observaciones; equipos reales no aprobada.** H-01 queda corregido para altas nuevas: «Importar y
descubrir» y «Solo crear» dejan los nodos en «elegir después» aunque haya política preseleccionada. **Antigravity: no pudo
revisar** (cuota agotada, error 429, se restablece en unas 144 h): **la revisión de seguridad de `fdd7323` queda pendiente** y las
pruebas propias no la sustituyen. Observaciones nuevas de Codex, sin corregir: (1) si se retoma un lote ya marcado «revisar» y se
confirma con «aplicar la política», las filas pendientes conservan `manual` y no siguen la política; (2) con una política asociada
mientras el lote aún crea nodos, `mark_named` solo alcanza a los ya creados; (3) el cierre de revisión dice que los nodos «vuelven a
seguir las políticas» aunque sigan en `manual`; los lotes creados con `4e2599d` conservan `named`.

### Ronda de bloqueantes y vecino BGP (2026-12-06, `4e2599d`, sin migración)

`:8501` sirve `4e2599d` (datos conservados). **Suite completa: 1724 pasadas, 0 fallidas, 7 omitidas, 7 excluidas; código 0.**
**Codex: no aprobada** (laboratorio ni equipos reales). **Antigravity: laboratorio con observaciones; equipos reales no aprobada.**
Ambos hallaron la **misma regresión de esta ronda** (H-01): en un lote con política preseleccionada, «Importar y descubrir» o
«Solo crear» deja los nodos en modo «política elegida» en vez de «elegir después»; al cerrar la revisión, el siguiente
descubrimiento aplica esa política sin decisión del operador. Sin corregir: espera tu decisión (recomendado: que `manual` gane
cuando el operador eligió revisar; cambio de una línea en `core/candidates.py::_after_create`).

| Bloqueante | Estado |
|---|---|
| Catálogos grandes (>1000 campos) | **Corregido** en revisar/confirmar de un nodo y en las rutas del lote; demostrado en `:8501` con 2209 campos (200) y token falso (403). Quedan: cuatro rutas sin límite ampliado si el token va en cabecera, y parseo previo al permiso (Ag H-02/H-03) |
| Política elegida aplica sola | **Parcial:** el alta individual y «aplicar a nodos» quedan bien. Falla en el lote (H-01), suma asociaciones de nodo y de lote, reglas de categoría y OID del lote (Cx), y no filtra las ventanas de recolección heredadas (Cx); filas del lote aún no creadas quedan fuera de `mark_named` (Cx) |

Vecino BGP (ficha, detalle, historial, «Agregar ítem» en Avanzado): demostrado en navegador con datos sintéticos. Observaciones
sin corregir: el historial pinta como continuo un corte entre dos cambios y usa el punto también para tramos cortos (Cx); el
encabezado mezcla «error de lectura» con la hora de la última lectura válida (Cx); el SVG y la lista de vecinos no tienen cota
(Ag H-04). «Agregar ítem» por OID o CLI sigue creando y activando en un solo envío.

### Resumen de una página

**Etapa:** revisión visual del flujo principal (Zero-Template) y decisión sobre los hallazgos de `4e2599d`. No hay candidata de ese código ni aprobación de los revisores.

| | |
|---|---|
| Código en revisión | `e51ebda` en `http://192.168.1.10:8501` (la salud dice «dev (0.18.0)»); desplegado con los datos conservados. Los commits posteriores son solo documentación |
| Suite sobre `a514177` | 1726 pasadas, 0 fallidas, 7 omitidas, 7 excluidas; código de salida 0 (34 min) |
| Codex (`a514177`) | Laboratorio **con observaciones**; equipos reales **no aprobada**: carrera al asociar durante una importación, botón oculto, asociación desde «Qué monitorear», cierre con filas pendientes. Revisión estática |
| Seguridad (Codex, `a514177`) | Laboratorio **con observaciones**; equipos reales **no aprobada**: propiedad de lotes, auditoría de la decisión, CSRF grande. Antigravity retirado (2026-12-07) |
| Instalable vigente | 0.19.0-rc.2 (código `3c7e426`, 470 archivos, 0 distintos), en `:8498`. **No contiene el flujo nuevo** |
| Instalables conservados | rc.2 `e7b97ef7…`, rc.1 `0678fd80…`, v0.18.0 `b97e8a66…` (SHA-256 comprobados hoy) |

**Listo (simulador):** alta con nombre, descubrimiento, catálogo con instancias, elegir, primera muestra, conservación al
redescubrir, política elegida y lote mixto.

**Bloqueantes reales**

- Para aceptar la pantalla: solo tu revisión visual.
- Para generar otra candidata: la regresión del lote (H-01) y el resto del grupo A; el límite de campos ya está corregido (grupo B, con tres observaciones).
- Para equipos reales: grupos A–D, autorización tuya y datos de terreno ([BLOQUEOS.md](BLOQUEOS.md)).

**Orden de los próximos hitos** (propuesta; cada uno espera tu aprobación)

1. **Revisión visual** en `:8501` (ahora).
2. **Garantía de selección:** lo que queda del grupo A y las observaciones del grupo B, con suite y las dos revisiones sobre el mismo commit.
3. **Identidad, permisos y sesión:** grupos C y D.
4. **Candidata nueva** (autorización tuya): bundle, instalación limpia y actualización desde rc.2 y 0.18.0.
5. **VM piloto:** instalación, reinicio, recursos, respaldo y retorno.
6. **Terreno de solo lectura** (autorización tuya): primero un equipo SNMP, luego CLI, consola SAFE y traps.
7. **Evolución según datos:** alarmas, topología y correlación, asistente, escala.

**Empezar la revisión:** `http://192.168.1.10:8501/inventory/nodes/8/catalog` (usuario `operador`; contraseña en
`dist/proofs/ux/env/accesos.json`).

### Criterio central: Zero-Template

Nodos sintéticos en `:8501`. Demostrado = recorrido en navegador sobre `0cc2f42` (nodo `BGP-DEMO`, IP `172.31.10.118`;
capturas en `dist/proofs/ux/web/shots/`).

| Paso | Demostrado en navegador | Tu aceptación (`BGP-REVISION`, `.18`) |
|---|---|---|
| 1. Agregar con nombre, «descubrir y elegir después» | Sí (escritorio) | Pendiente: alta propia con `172.31.10.119` |
| 2. Ver capacidades e instancias (2 vecinos BGP) | Sí; móvil solo visualizado | Pendiente; el nodo está con 0 seleccionados |
| 3. Elegir uno y confirmar | Sí (escritorio) | Pendiente |
| 4. Primera muestra con valor y hora | Sí: `established`, 2026-12-06 00:08:00 UTC | Pendiente |
| 5. El otro vecino no mide | Sí; la base tiene 1 activo de 2 | Pendiente |
| 6. Redescubrir conserva nombre y selección | Sí | Pendiente (opcional) |

**Alcance de la garantía:** vale para el recorrido «descubrir y elegir después» confirmado en el catálogo. No vale todavía para
todos los caminos (grupo A).

### Quién decidió cada activación

| Caso | Alcance en la demostración | Quién queda registrado | Falta |
|---|---|---|---|
| Selección en el catálogo | `BGP-DEMO`: 1 ítem de 1 nodo | `operador` en el ítem y en la auditoría (con cantidades) | La auditoría no enumera los ítems |
| Política elegida en el alta | `BGP-POLITICA`: 2 ítems de 1 nodo | El ítem dice origen «política», **sin usuario**; el alta lo hizo `operador` | La auditoría del alta no registra la opción ni la política |
| Lote mixto | 8 ítems en `LOTE-ATN`; `LOTE-NE` excluido; un tercero sin respuesta | `operador`, con capacidad, intervalos y nodo excluido | No enumera nodos incluidos ni ítems; la confirmación compara cantidades |
| Recomendados automáticos (nodos anteriores al cambio) | Tu `.18` en rc.2: 2 ítems BGP al primer descubrimiento | Origen «auto», sin usuario | Comportamiento previo; el nodo no se tocó |

### Qué funciona y qué falta, por área

«Sim» = comprobado con simuladores o datos sintéticos. **Nada de esta tabla está validado en terreno.** `:8497` está detenido
desde el reinicio de la VM del 2026-12-05: lo comprobado allí no se puede abrir hoy.

| Área | Hoy el operador puede (Sim) | Dónde probarlo | Falta | Evidencia para cerrarla |
|---|---|---|---|---|
| Alta individual | Agregar por IP con nombre, credenciales y consola opcional | `:8501/m/discovery/nodes/new` | Hostname/FQDN; rol operador no crea credenciales ni servidor de consola; caminos API sin verificar | Recorrido tuyo y alta contra un equipo autorizado |
| Alta masiva | CSV/Excel con vista previa y nombre; elegir por capacidad con excepciones | `:8501/m/discovery/bulk` | Grupos A, B y E; Excel no se recorrió en navegador en esta ronda | Lote de >500 nodos y catálogo grande en navegador |
| Descubrimiento y catálogo | Identificar y ver instancias, completo o parcial | `:8501/inventory/nodes/8/catalog` | Selección entre 100 interfaces sin demostrar (se vio 64 ítems de interfaz); sin paginación | Prueba por fabricante y con un equipo grande dentro de la red del operador (sin entregar walks) |
| Selección y primeras muestras | Elegir, confirmar y ver valor y hora | El mismo enlace | Grupos A, B y E; «error de lectura» solo con prueba unitaria; ficha con activación de un paso | Aceptación tuya y prueba por cada camino |
| Alarmas y traps | Reglas, estados, recuperación por evidencia, reglas de traps | `:8480` (código `88d7c87`) | ADR-090 8–10, E, F, G5–G8; canales, mantenimiento y traps v1/v3 diferidos | Prueba por hallazgo y traps reales |
| Consola SAFE | Líneas por tres flujos, identidad antes de comandos, diagnóstico con confirmación | `:8498` (rc.2, [guía](POC-0.19.0-rc.2.md)) | Grupos C y D; SSH de consola sin ensayar | Equipo y servidor de consola reales |
| Topología | LLDP por CLI, impacto de nodo, mapa de sitios | `:8480`; no recorrido en esta ronda | Parsers Raisecom sin validar y Ericsson inexistente | Vecinos reales contrastados |
| Correlación (Neo4j, OSPF) | «Tramo probable» o «causa no determinada» | Hoy en ninguna web verificada (`:8497` detenido) | Grafo, OSPF y MPLS reales; nota de recuperación sin tramo (AG106-04) | Pares de sitios y caminos conocidos |
| IA (asistente) | Preguntas con evidencia; diagnóstico solo tras confirmar | `:8498`; `:8480` con modelo local, código anterior | Alcance de preguntas históricas (selector de episodio); texto externo hacia el modelo | Incidente real y revisión del alcance |
| RAG | Subir guías y recibir citas (búsqueda textual) | `:8480/documents` | Sin búsqueda semántica ni corpus real | Preguntas de control sobre guías autorizadas |
| MCP | Herramientas de lectura y `diagnosticar_nodo` | `:8480` (cliente MCP) | Permisos `inventory.view`/`mibdb.view`; texto externo | Dictámenes sin bloqueantes y cliente real |
| Instalación | Bundle rc.2: instalación y actualización desde 0.18.0 | `:8498` | Empaquetar el flujo nuevo; VM piloto; actualización desde 0.12.0 imposible sin su entorno | `make bundle`, `test-install`, `test-upgrade` y ensayo en la VM piloto |

### Problemas abiertos, agrupados

Estáticos salvo donde se indica; detalle en [HANDOFF](HANDOFF.md). Cx = Codex, Ag = Antigravity.

| Grupo | Qué | Fuente |
|---|---|---|
| **A. Puede medir algo no elegido** | **Nuevo:** lote con política preseleccionada + «Importar y descubrir» queda en modo elegido; modo elegido suma asociaciones, reglas y OID del lote y no filtra ventanas heredadas; filas pendientes fuera de `mark_named`. **Antiguos:** ficha con activación de un paso; cerrar un lote deja reglas y OID guardados; lote confirmado por cantidades. **Corregidos en `4e2599d`:** `action=policy` sin política; política guardada del lote en nodos manuales; política del alta sin heredadas (alta individual) | Cx, Ag |
| **B. Tamaño** | **Corregido** el 400 sobre 1000 campos en revisar/confirmar. Quedan: parseo de hasta 100 000 campos antes del permiso y sin tope de cuerpo; cuatro rutas con límite normal si el token va en cabecera; excepciones de lote cortadas en 500; catálogo, lista BGP y SVG sin paginación; sondeo cada 2–5 s | Ag |
| **C. Identidad SAFE** | Renombrar puede cambiar el nombre que autoriza la línea; la credencial viaja antes de ver el prompt; sesión de línea y señales de cierre sin hardware | Cx, Ag y rondas previas |
| **D. Permisos y trazabilidad** | Rutas de revisión de lote sin control de propietario; token CSRF en la URL de la vista previa del lote; auditoría incompleta; permisos `*.view` en MCP y chat | Ag y rondas previas |
| **E. Estados incoherentes** | «error»/«midiendo» difieren entre catálogo, resultados del lote y reactivaciones | Cx, Ag |
| **F. Asistente y alarmas** | Alcance de preguntas históricas; texto externo hacia el modelo; hallazgos de alarmas | Rondas previas (no revisados de nuevo) |
| **G. Móvil y pruebas** | Ficha con muchas interfaces se desborda; falta el ADR del flujo nuevo | Observación propia |

### Entornos hoy

| Puerto | Estado | Código |
|---|---|---|
| `:8501` revisión del flujo | Activo | `ab4075f` (2026-12-09) |
| `:8498` rc.2 instalada | Activo (vuelto a encender) | `3c7e426` |
| `:8480` desarrollo | Activo | `88d7c87` (462 archivos, 0 distintos) |
| `:8496` demo (solo `127.0.0.1`) | Activo | No comparado hoy |
| `:8497`, `:8499`, `:8490` | No responden desde el reinicio | No comparado hoy |


## Estado verificable de M0–M16

El estado funcional se refiere a los criterios del hito. Las verificaciones
de entrega corresponden a una versión y se registran en
[CIERRE-V1](CIERRE-V1.md). La última regresión recuperada tiene exclusiones,
detalladas en el [HANDOFF](HANDOFF.md#4-pruebas-históricas-de-claude-code-probado-en-sesión-anterior).

| Hito y objetivo | Estado real | Implementado y evidencia | Qué falta para aceptar | Datos o decisión |
|---|---|---|---|---|
| M0 · Esqueleto y laboratorio mínimo | Terminado | Paquete, configuración, Compose, migraciones, herramientas y simuladores. Base y migraciones verificadas por readiness de desarrollo. | Cumplido en desarrollo. | Ninguna para el hito. |
| M1 · SNMP e identificación | Terminado | Cliente async, credenciales v2c/v3, identificación por perfil y validador. Regresión y simuladores SNMP del HANDOFF. | Cumplido en laboratorio. | `sysObjectID`, modelo y versión; las variantes se validan dentro de la red del operador, sin entregar muestras. |
| M2 · Base de MIB compilada | Terminado | Compilación, búsqueda, resolución y carga vía módulo mibdb; migración de módulo reportada en HANDOFF. | La cobertura de MIB privadas se amplía con los perfiles que las requieren. | MIB autorizadas de cada versión y sus dependencias. |
| M3 · Discovery dirigido y catálogo | Terminado | Sondeo, walks presupuestados y catálogo persistente. Flujo multifamilia, timeout y discovery parcial en `70706bb`. | Cumplido en laboratorio para las tablas soportadas. | Prueba de cobertura dentro de la red del operador (las grabaciones no se entregan). |
| M4 · Poller y series temporales | Terminado | Planificador, reservas, contadores, COPY e hypertables. Resiliencia 20/20 en `6abf61f`. | Cadencia bajo carga y escala se siguen en M16. | Ventanas de recolección y presupuesto operativo para dimensionar. |
| M5 · Alertas y traps | Terminado | Reglas, estados, eventos, receptor v2c y decodificación. La caída y recuperación del simulador abrieron y resolvieron alertas en `6abf61f`. | La recepción de un trap de equipo real sigue pendiente para V1. | Confirmar versiones emitidas, canales y alcance M7b. |
| M6 · UI de operación | Terminado | Alta, catálogo, alertas, eventos, login y validación SNMP. Recorridos Chromium en HANDOFF. | Quedan mejoras de legibilidad y lotes. El ensayo de cadencia de una hora quedó por debajo del objetivo. | Tamaño representativo de lotes y criterio de capacidad de V1. |
| M7 · Topología, laboratorio y bundle | Terminado | LLDP por CLI y topología. Laboratorio interconectado `da7e521`; instalación y actualización histórica del bundle 0.12.0. | RC.2 aceptado como base limpia del piloto. Faltan candidato operativo y certificación histórica. | Alcance, destino y origen de actualización. |
| M8 · Sitios e importación masiva | Terminado | v0.9.0. Excel, mapeo, asignación por nemónico y discovery escalonado; recorrido Chromium en `2781eb9` y mejoras en `9996362`. [Volumen histórico](bench/import-m8.md) de 1.000 y 10.000 filas sin discovery. | Importación y asignación a escala de 500 verificadas. La última regresión completa recuperada excluyó el test de volumen. | Reglas de formación de nombres y sitios, con ejemplos inventados; los reales se prueban dentro de la red. |
| M9 · Salud del NMS | Parcial | Nodo interno, métricas y alerta de atraso `939a43c`. v0.10.0 se cerró con excepciones. | Volcado concurrente corregido en `68dcf10`. Recursos por contenedor y profundidad de NOTIFY quedaron fuera. | Excepciones cerradas el 2026-11-25 (ADR-042, adenda): cola NOTIFY medida; recursos por contenedor, excepción permanente. Nada pendiente de tu parte salvo objetar la decisión. |
| M10 · Discovery por perfil y selección masiva | Parcial (alcance V1 reducido, ADR-043) | Tablas ampliadas, catálogo, políticas reutilizables con ventanas semanales, redescubrimiento y diff (`45da526`, `900d6d8`, `618c75f`, `f23f3eb`). | QoS, ARP/MAC, LSDB y recomendación por flota fuera de ADR-043; validar tablas propietarias y evidencia completa de aceptación. | MIB de Huawei y resumen sin valores (el walk no se entrega); confirmar alcance original o reducido. | **2026-11-25:** recomendación por flota hecha; ARP/MAC, QoS y LSDB fuera de la V1; las 7 tablas Huawei se resuelven desde el texto de la MIB (`make profiles-check`); falta verificarlas con un equipo real.
| M11 · Perfiles de transporte | En pausa por decisión de alcance | Radio MINI-LINK TN, DDM y representación de enlace de transporte (ADR-044). | BER/SNR, ACM real, óptica coherente y protección; verificar tipo de enlace con evidencia RF por puerto vigente. | MIB de transporte y forma de las tablas sin valores (sin walks ni muestras del equipo); decidir familias de la primera entrega. |
| M12 · Neo4j de solo lectura | Parcial | Criterio de laboratorio cumplido. Fuente web, mapa de esquema, caminos y caché tolerante a caídas (`e2c95e3`, `231d160`, `e15c712`). | Verificar correspondencias, exactitud y coste en grafo real. | Cuenta de solo lectura, esquema, cardinalidad, índices y caminos de referencia. |
| M13 · Ruta IP/MPLS y TX con impacto | Parcial | Impacto de nodo y camino alternativo por puerto en LLDP local. El detalle separa actualización LLDP por SSH/Telnet y lectura SNMP de puertos en ambos extremos, verificado en laboratorio. OSPF dirigido con caminos alternativos e impacto por una adyacencia, más dependencias Neo4j por tramo, verificado con fixtures. | Verificar OSPF con datos reales, agregar soporte interárea y validar LSP, impacto de servicio combinado y redundancia. | Contraste de MPLS y del grafo TX con rutas conocidas dentro de la red (sin entregar datos); depende de M12. | **2026-11-25:** OSPF interárea y trazado de LSP hechos contra fixtures (ADR-082); BGP/VRF no construidos; ver `BLOQUEOS.md`.
| M14 · Migración Zabbix/PRTG | Parcial | Importadores offline con vista previa, conflictos y resultados por fila. | Activación equivalente de monitoreo y paridad con 100 hosts. | Prueba de importación dentro de la red (la exportación no se entrega) y reglas de equivalencia de ítems, unidades y condiciones. | **2026-11-25:** lectura por API de Zabbix y PRTG, tablas `legacy_*`, equivalencia por OID y activación (ADR-082); falta la prueba con 100 hosts reales y la elección del origen; ver `BLOQUEOS.md`.
| M15 · Anomalías, RAG y agente | Local implementado y desplegado (dev y demo); agente con modelo real (Ollama `llama3.1:8b`) en ambos | Anomalías explicables, recuperación con citas y asistente operacional de solo lectura con herramientas cerradas, evidencia verificada, permisos, auditoría y vista en Chromium (ADR-079); agente con modelo sobre un servidor MCP de solo lectura, selector de motor, guard de afirmaciones contra la evidencia y hilos configurables (ADR-081); motor elegido desde la web (Ollama o API de Anthropic, clave cifrada, reglas si falla; adenda ADR-081, migración 0036, desplegado en dev y demo). | Evaluación con corpus y eventos reales, dentro de la red y con modelo local; herramienta de documentos en MCP; MPLS sin datos; API de Anthropic sin probar contra el servicio real; el módulo `ai` no está en el `ZTNMS_MODULES` de fábrica y no se probó dentro del bundle. Tag `v0.14.0`: instalación limpia y actualización desde `0.13.0-rc.2` certificadas (2026-11-25), sin certificar desde 0.12.0. | Evaluación con corpus y eventos dentro de la red (no se entregan), backend y presupuesto. | **2026-11-25:** herramientas MCP de documentos, MIB y eventos, detectores adicionales de anomalías, resumen proactivo de inicio, `ai` en la lista de fábrica y motor configurable desde la web (ADR-081, adendas); falta validación con corpus real y probar la API de Anthropic en vivo.
| M16 · Escala de 1.000 nodos | **Cerrado a 50 destinos / 60 min (2026-11-24).** Escala de 1.000 y la prueba de 24 h pendientes | Pool, COPY, compresión/retención, sharding, corrección del acumulador y medición separada de espera, lectura y persistencia. [Ensayo escalonado de 8/25/50](bench/poller-m6.md#ensayo-escalonado-m16). La [repetición con vencimientos persistidos](bench/poller-m6.md#repetición-de-50-a-60-s-con-vencimientos-persistidos) recuperó el 100 % de las muestras esperadas a 50 durante 1 h, con 60,14 s p50 y 73,27 s p95. El [reparto determinista](bench/poller-m6.md#hora-comparable-con-arranques-repartidos) mantuvo el 100 % y redujo el p95 a 61,92 s. La [caché v2c](bench/poller-m6.md#reutilización-segura-snmpv2c-y-observabilidad) sostuvo 44.160 muestras y bajó la CPU media del poller a 8,54 % de un núcleo en la hora comparable. | Validar reutilización de sesiones v3 y capacidad de caché a escala. El backoff de «sin respuesta SNMP persistente» (ADR-080) redujo a 11 los 60 trabajos por destino mudo y dejó la cadencia en 60,86 / 61,06 / 61,18 s con 100 % de cobertura en la hora comparable. Sin sonda independiente no se declara caída. Quedan la prueba de 1.000 nodos a 60 s durante 24 h y la guía de dimensionamiento. | Carga, hardware y objetivos operativos representativos. Excepciones de la suite en «Pendientes transversales». |

M17 y M18 se mantienen descritos al final. El cierre de la entrega V1
tiene sus propias puertas en [CIERRE-V1](CIERRE-V1.md).

### Entrega instalable y evolución funcional

- **Entrega instalable de la base:** alcance de V1 y puertas operativas en
  [CIERRE-V1.md](CIERRE-V1.md). El bundle se genera para un candidato definido,
  junto con sus pruebas de instalación, actualización y recuperación.
- **Evolución:** M11 queda en pausa por decisión de alcance. M12 cumple el criterio original con el
  grafo de laboratorio. La siguiente validación de M12 requiere permisos de
  solo lectura, esquema real y tamaño, para comprobar el mapeo y medir los
  caminos. M13 tiene componentes reutilizables (estado e impacto LLDP local,
  caminos del grafo externo por separado), falta la correlación IP/MPLS+TX.
  M14 importa inventario Zabbix/PRTG (archivo o API), propone equivalencias por OID y las activa; falta la
  prueba con datos reales (PRTG fuera de la POC, Zabbix opcional). M15 está completo contra el laboratorio; falta la
  validación con corpus y eventos reales.
  M16 ya tiene pool, escritura agrupada, retención/compresión y sharding
  configurable; faltan las mediciones de 1.000 nodos durante 24 h y la guía
  basada en ellas.
- **M7b** es una adenda de alcance, no un cambio de numeración. ADR-036
  separó alertas, eventos y traps v2c del antiguo M9 funcional. En este
  roadmap esas capacidades se registran en M5 y el empaquetado queda en M7.
  El auto-monitoreo pasó a M9 (ADR-042). Canales adicionales, ventanas,
  disponibilidad y traps v1/v3 quedan como decisiones de V1 en CIERRE-V1.
  Se conservan las referencias históricas de ADR-036 y ADR-040.
- **Decisiones abiertas:** candidato instalable de la base frente a
  V1 operativa, alcance de M7b para esa V1, versiones de traps de la red,
  alcance óptico/protección y origen de actualización. El diagnóstico de
  cadencia del poller y la validación de M12 pueden avanzar en paralelo.

### Experiencia operativa y laboratorio verificados en desarrollo

El bloque se verificó de punta a punta con datos aislados en el laboratorio
interconectado de M7. Interfaz `fbee502` y pruebas de laboratorio `f257252`.
Chromium comprobó los recorridos y la regresión final pasó 992 casos.
Desarrollo sirve la revisión verificada. El candidato offline queda
pendiente. [Matriz y evidencia](HANDOFF.md#bloque-visual-noc-y-recorrido-integrado).

- **M6 · Interfaz compartida.** Jerarquía de Inicio, acciones de inventario,
  formularios, estados y foco. Conservar menú por mouse, clic, teclado y toque.
  Comparar escritorio y móvil con capturas del mismo recorrido.
- **M6/M7 · Detalle de topología.** Filtros agrupados, detalle ampliable y
  tablas con puertos completos. Vecindades por par de puertos y
  observaciones por extremo se cuentan por separado. Validado en
  Chromium con datos vivos de demo y reproducción de presentación en
  desarrollo. [Evidencia](HANDOFF.md#topología--distribución-y-observaciones-lldp).
- **M7 · Laboratorio y topología.** Conservar los ocho nodos, validar puertos
  y dirección LLDP, abrir detalles por teclado y probar caída y recuperación.
- **M1, M3–M5, M8 y M10 · Recorrido integral.** Alta manual, accesos,
  importación, estados del discovery, selección, primera muestra y alertas.
  Registrar escenario por escenario en el [HANDOFF](HANDOFF.md).
- El bundle del otro servidor sigue pendiente de alcance y validación.
  M11–M16 conservan sus criterios y los límites de evidencia de datos reales.

### Laboratorio de operador persistente

M7 y M8 disponen de una instancia de desarrollo separada en el puerto
8496. Reutiliza ADR-069, las credenciales simuladas y los archivos
Excel/CSV, con su propio volumen PostgreSQL. M1, M3–M5 y M10 conservan
la evidencia del recorrido aislado. El nuevo puerto tiene comprobación
de arranque, descarga e ingreso. [Guía y matriz por módulo](LAB.md#recorrido-manual-en-la-instancia-persistente).

### Próximas tres prioridades

1. **Instalar la base.** Acordar versión, destino, origen de la actualización
   y alcance de M7b. Construir el bundle con checksum y probar instalación
   limpia, actualización y restauración con la clave original. La evidencia
   actual corresponde al bundle histórico.
2. **Validar transporte y Neo4j.** Obtener las MIB y comprobar los puertos RF
   de referencia dentro de la red del operador (los walks no se entregan), más un grafo de solo lectura con caminos contrastables.
   El trabajo actual se concentra en M12. Las brechas de M11 quedan registradas para una eventual reapertura.
3. **Preparar la evolución.** La medición del poller ya conserva trabajos concurrentes. Falta
   corregir y medir la cadencia antes del benchmark de M16. La correlación combinada de M13 requiere validar los datos MPLS y M12.
   Priorizar los importadores M14 según el origen elegido y evaluar M15
   con corpus, backend y presupuesto acordados.

### Puertas restantes desde M11

| Criterio | Estado y evidencia | Próxima acción y responsable |
|---|---|---|
| M7b · Instalación limpia y restauración | RC.2 aceptado para piloto aislado. El tag y el checksum del artefacto coinciden. | Marcel confirma el alcance y el destino para un candidato operativo nuevo. |
| M7b · Interrupción durante restauración | El script vigente pasó el ensayo aislado con SIGTERM y reintento sobre la base RC.2. El bundle conserva su script original. | Codex repite el ensayo del artefacto cuando exista el siguiente candidato. |
| M7b · Actualización histórica y rollback | Bloqueado por procedencia y clave originales del origen 0.12.0. | Marcel y custodio de respaldos identifican el origen. Un respaldo con datos reales y su clave no salen de la red del operador: el ensayo con él se hace allí, en un motor desechable. En desarrollo, Codex solo con un respaldo sintético. |
| M11 · RF, ACM, BER/SNR/MSE, óptica y protección | En pausa por decisión de alcance. Se conserva la cobertura existente. | Retomar únicamente por decisión explícita de Marcel. La lista de evidencia histórica queda en M11. |
| M12 · Neo4j autoritativo de solo lectura | Interfaz, consulta, caché y degradación verificadas en laboratorio. Esquema y coste reales bloqueados. | Dueño del grafo entrega versión, nombres del esquema sin valores e índices, y contrasta los caminos conocidos dentro de la red. Autoriza allí una cuenta de solo lectura y un presupuesto de consulta. |
| M13 · LLDP e impacto local | Alcance local verificable con puertos, observaciones por extremo y rutas alternativas. | Codex conserva la separación de las perspectivas. |
| M13 · OSPF, LDP/MPLS, BGP y servicio IP+TX | OSPF de área única implementado con dos caminos simulados y dependencias Neo4j por tramo. Quedan contraste real, interárea y el alcance de LDP/MPLS, BGP y servicios. | Operación IP contrasta dentro de la red el par OSPF, el incidente de §M13 y después FEC/LFIB, sesiones/VRF y un servicio; Transporte comprueba allí las dependencias Neo4j. Fuera solo va la conclusión. |
| M14 · Importadores y paridad | Vista previa y creación offline disponibles. Paridad de monitoreo y prueba de 100 hosts pendientes. | Marcel selecciona Zabbix o PRTG. Responsable del sistema origen informa la versión y las equivalencias que se deben mantener, y prueba la importación dentro de la red; la exportación no se entrega. |
| M15 · Anomalías, RAG y agente | Módulo opcional de solo lectura, anomalía explicable y citas de página verificados con datos sintéticos; agente con Ollama local (`llama3.1:8b`) verificado en dev y demo. Corpus operativo por decidir. | Marcel confirma si el Ollama local basta como backend y fija presupuesto si se usa otro; una API externa solo se prueba con datos sintéticos. Dueños del corpus evalúan dentro de la red las citas y anomalías con sus runbooks y eventos, que no se entregan; las MIB del fabricante que se puedan compartir sí. |
| M16 · Caché, cadencia y dimensionamiento | Reutilización v2c verificada; v3 usa sesiones separadas. El plan de 1.000 destinos y el procedimiento de 24 h están en el benchmark. | Ventana anclada y GET numérico v2c verificados. Cuatro shards completaron 8.000/8.000 en dos corridas cortas con cupo total 16. Operación de Laboratorio debe reservar hardware y autorizar el ensayo sostenido, con evidencia de RSS, colas y capacidad. |
| M17 · Loop L2 | Implementación local y fixture UDP documentados en M17. | Operación de Red revisa dentro de la red capturas de control, incidente y recuperación (no se entregan) para validar los mapeos propietarios por modelo y versión. |
| M18 · Afectación tecnológica | Estado de sitio por nodos medidos e impacto LLDP disponibles. Modelo de cobertura y vista pendientes. | Operación RAN define la forma de las asociaciones nodo/sector/tecnología y de la cobertura, con ejemplos inventados; los datos reales se cargan y validan dentro de la red. |

---

## Consolidación de recorridos de operación

- ✅ Credenciales centralizadas y asignación masiva con alcance, vista previa y reintento por nodo (ADR-071 y ADR-072).
- ✅ En «Actualizar nodos existentes», guardar inventario deja el redescubrimiento como acción explícita. El resultado distingue si se encoló (ADR-073).
- ✅ Mostrar el paso actual y la siguiente acción en **Importar → Descubrir → Elegir qué monitorear → Verificar muestras** (ADR-074).
- ✅ Distinguir «Cómo recolectar» y «Qué monitorear» en el menú Monitoreo. Usar «Sitio» para el alcance en esas pantallas (ADR-075).
- ✅ Usar «Sitio» para el sitio asociado al nodo en el alta, la ficha, importación, credenciales y textos de herencia. Se conservan los formatos y valores de compatibilidad.
- ✅ Configurar SSH/Telnet durante el alta manual, con creación de credencial, herencia visible y respaldo. Verificado en Chromium con autenticación real del simulador y LLDP (`444a247`).
- ✅ Abrir el menú lateral y sus submenús mediante clic, teclado o toque. El panel izquierdo se superpone sin mover el contenido y la ruta activa se conserva.
- ✅ Leer el resultado por ítem de «Verificar muestras» con nombre completo e IP, en tabla de escritorio y tarjetas móviles. Prueba de paginación y Chromium con fixture de presentación.
- ✅ «Colorear por estado» en Inventario → Mapa. Chromium verificó control y estado vacío con la demo y los cuatro colores y su reversión con un fixture aislado a 1440 y 390 px.
- ✅ Actualizar inventario. Vista previa y resultado agrupados por línea en móvil, con enlaces directos y conservación del borrador tras rechazar la confirmación. Verificado a 390 y 1440 px.
- ⬜ Revisar pantallas pequeñas e indicadores por nodo en esos recorridos.
- ✅ Importación de 500 filas y asignación a 500 nodos verificadas en bases aisladas. Una sesión nueva puede abrir la URL guardada del progreso tras recuperar el trabajo y acceder al resultado por fila. La entrada desde ese enlace se verificó por HTTP autenticado.
- ⬜ Definir el alcance de M7b y la versión de entrega. La matriz de datos reales, instalación y respaldos está en [CIERRE-V1.md](CIERRE-V1.md).

## M0 — Esqueleto del repo y laboratorio mínimo ✅
- Estructura `src/ztnms/` según ARCHITECTURE §3, `pyproject.toml` (uv), `ruff`, `mypy`, `pytest`, `Makefile`.
- `docker-compose.yml` con `zt-db` (TimescaleDB + pgvector) y Alembic inicializado.
- `.env.example` completo. `docs/DECISIONS.md` con ADR-001 (stack) y ADR-002 (BD única Postgres).
- Laboratorio mínimo: contenedor snmpsim con nodos simulados (Huawei VRP, Cisco, genérico).

## M1 — Cliente SNMP + fingerprint ✅
- `snmp/`: get, getbulk, walk acotado, v2c y v3, timeouts y reintentos.
- `discovery/fingerprint.py`: sysObjectID/sysDescr → vendor, familia, SO, versión, perfil.
- Benchmark de librería SNMP → pysnmp 7 seleccionada.

## M2 — Base de MIBs compilada ✅
- Pipeline pysmi → JSON → tablas `mib_module/mib_object/mib_notification`.
- Set inicial: MIB-II, IF-MIB, ENTITY-MIB, ENTITY-SENSOR-MIB, IP-MIB, BGP4-MIB, OSPF-MIB, MPLS-*-STD-MIB,
  LLDP-MIB, SNMPv2-MIB + vendor-specific.
- Resolución OID↔nombre por prefijo más largo, enums, índices de tabla.

## M3 — Discovery dirigido + catálogo ✅
- Perfiles YAML: `generic`, `cisco-ios`, `cisco-iosxr`, `huawei-vrp`, `raisecom`, `ericsson`.
- Walks dirigidos con sondeo de existencia y presupuesto.
- API: `POST /api/v1/nodes` (alta + discovery), `GET /api/v1/nodes/{id}/catalog`.

## M4 — Poller + series de tiempo ✅
- Scheduler async, lotes, tasas de contadores con wrap/reinicio, escritura por COPY, hypertables.
- `POST /api/v1/monitored-items` (activar ítems del catálogo).

## M5 — Alertas + receptor de traps ✅
- Reglas por tipo de métrica, estados con histéresis, eventos append-only, etiquetas.
- `trapd` v2c/v3, decodificación con mibdb, deduplicación, vínculo a nodo.

## M6 — UI de operación ✅
- Alta de nodo, catálogo con checkboxes e intervalos, estado de nodos, eventos y alertas, autenticación.
- Validador de nodos con introspección SNMP visual.

## M7 — Topología + laboratorio completo + empaquetado ✅
- snmpsim (11 nodos: Huawei NE8000/ATN, Cisco ASR920/NCS, Raisecom, Ericsson, genéricos) +
  zt-lab-cli (LLDP/CLI por SSH/Telnet).
- Recolectores LLDP, tabla `link` versionada, vista topología con panel lateral.
- `make bundle` (instalación offline) + guía de dimensionamiento.
- Cache-busting con hash de contenido en CSS/JS.

### M7b · Candidato instalable actualizado

`0.13.0-rc.2` es la primera línea base instalable aceptada del piloto,
con instalación offline limpia y restauración verificadas en servidor-lab.
`rc.1` queda rechazado por el defecto de permisos en la imagen.
La actualización desde 0.12.0 sigue sin certificar por falta del
entorno histórico y su clave. Quedan pendientes el rollback de versión
y el ensayo de interrupción abrupta durante la restauración.
Las decisiones de alcance M7b para V1 operativa siguen en CIERRE-V1.
[Artefacto, evidencia y bloqueo](HANDOFF.md#m7b--candidato-instalable-local-0130-rc2).

## M8 — Modelo POP/Sitio + importación masiva Excel ✅
> **v0.9.0** · Cerrado 2026-11-13 (ADR-037, ADR-040, ADR-041 en `docs/DECISIONS.md`)
- ADR de POP: POP = nemónico = sitio físico. 1 POP → N nodos. Servicios MPLS no pertenecen a un POP.
- Migración aditiva: campos `nemonico`, `tipo`, `direccion`, `comuna` en tabla `site`.
- API/UI: `/api/v1/pops` (con `/sites` como alias), pestaña «POPs», selector de POP en alta de nodo.
- Reglas de extracción de nemónico editables (por hostname para R6K/ATN, por columna para PE-RAN).
- Lector de Excel + mapeo de columnas dinámico + importación en background con discovery escalonado.
- Paginación para listas de nodos grandes.
- Lab: comunidades SNMP unificadas por vendor family, credenciales auto-asignadas, datos ópticos ficticios.
- `make check-env` para validación de entorno.
**Terminado cuando:** un operador sube un Excel de 200 nodos, el sistema los importa con discovery
escalonado, asigna POP por nemónico y muestra progreso. Tests pasan, bundle generado, tag v0.9.0.

## M9 — NMS Self-Health + métricas internas del sistema ◐ parcial
> **v0.10.0** · Cerrado 2026-11-14 (ADR-042). Cerrado a petición del usuario **sin** bundle, instalación limpia ni actualización probados
> (diferidos): antes de entregar M9 a un servidor hay que correr `make bundle`, `make test-install` y `make test-upgrade`.
> Diferencias con el diseño de abajo: el nodo interno se llama `zt-nms-self`; los recursos por contenedor (Docker stats/cAdvisor) y la profundidad
> de la cola NOTIFY quedaron fuera (los recursos del host ya se ven en el inicio); «pool» = conexiones frente a `max_connections`.
> **Objetivo:** "Monitor del monitor" — el operador ve de un vistazo si el propio NMS está sano.
- **Poller health:** ciclos/min, tiempo promedio por nodo, nodos en cola, nodos con timeout,
  nodos marcados `unreachable`, workers activos.
- **DB health:** inserts/s en `sample`, tamaño de hypertables, lag de compression policies,
  conexiones activas al pool, queries lentas.
- **Trap receiver:** traps/min recibidos, traps sin correlacionar (nodo desconocido),
  traps deduplicados, buffer UDP.
- **Queue/Bus:** profundidad de cola NOTIFY, latencia de procesamiento de eventos.
- **Recursos del stack:** CPU/RAM de cada contenedor (vía Docker stats API o cAdvisor).
- **Discovery:** nodos pendientes de discovery, discovery en curso, último discovery por nodo.
- UI: pestaña «Sistema» o «NMS Health» con indicadores tipo semáforo + sparklines de tendencia.
- API: `/api/v1/system/health` con JSON estructurado (consumible por monitoreo externo).
- El poller se registra a sí mismo como nodo interno `zt-nms` con métricas propias.
**Terminado cuando:** la pestaña Sistema muestra métricas en vivo del poller, DB y trapd;
una alerta se genera si el poller lleva >2 ciclos de atraso; los datos se escriben en las mismas
hypertables (el NMS se monitorea a sí mismo con su propia infraestructura).

## M10 — Discovery completo por vendor profile + selección masiva ◐ parcial
> **Cerrado 2026-11-14 (ADR-043)**, sin versión nueva ni bundle, instalación limpia o actualización probados (diferidos, como M9). Pendiente a propósito
> (ver ADR-043): QoS, ARP/MAC y el LSDB de OSPF no se descubren; «recomendado por la flota» no existe (solo el del perfil); las tablas Huawei nuevas
> no se pudieron verificar de nombre (sus MIBs no compilan: `make profiles-check` las muestra como SKIP).
> **Objetivo:** que al agregar un nodo, el sistema descubra TODO lo que tiene según su vendor
> profile y el operador elija qué monitorear — individualmente, por grupo o masivamente.
> Filosofía: nivel LibreNMS en auto-discovery, PRTG en presentación al usuario.

**Políticas reutilizables.** El mismo selector se usa en el alta individual, la importación y la
asignación masiva. El vínculo conserva los horarios heredados y las excepciones del nodo.
La vigencia de una muestra se distingue de la activación del ítem. Los intervalos ya guardados se
conservan y editar la política no deshabilita monitoreo existente. La validación del recorrido y
sus códigos de salida quedan en [HANDOFF](HANDOFF.md).

### 10.1 Discovery exhaustivo por profile
- El vendor profile define TODAS las tablas conocidas para ese vendor/familia (no solo las básicas).
- Al detectar el vendor, se carga el profile completo y se hace walk/sondeo de CADA tabla:
  * IF-MIB completa (interfaces físicas, virtuales, subinterfaces, LAG, loopback)
  * CPU/Memory/Temperature vendor-specific (todas las variantes conocidas)
  * MPLS: LSR, LDP, TE tunnels, L3VPN (VRF + route targets), L2VPN/pseudowires, BFD
  * BGP4-MIB + vendor extensions (Huawei hwBgpPeer*, Cisco cbgp*)
  * OSPF-MIB (áreas, vecinos, LSAs)
  * DOM/DDM óptico: ENTITY-SENSOR-MIB + vendor-specific (hwEntityOpticalRx/TxPower, cOpticalMonitor*)
  * ENTITY-MIB completa (inventario físico: chasis, tarjetas, puertos, SFPs, firmware)
  * QoS / traffic shaping (vendor-specific)
  * Power supply / fans / environment sensors
  * ARP / MAC tables (para correlación L2-L3)
  * Alarmas vendor-specific (Huawei hwAlarmActive*, Cisco ciscoAlarm*)
- Sondeo inteligente: `GETNEXT` en la raíz de cada tabla antes de walk completo.
- Presupuesto adaptativo: más PDUs para un core router que para un switch de acceso.

### 10.2 Presentación al usuario (catálogo mejorado)
- Catálogo organizado por categorías con contadores: `Base (4)`, `Interfaces (48)`, `MPLS (12)`,
  `Ópticas (24)`, `Routing (6)`, `Inventario (32)`, `QoS (8)`, `Alarmas (15)`.
- Cada categoría expandible con checkboxes individuales.
- Filtros rápidos: "Solo interfaces UP", "Solo con tráfico", "Solo ópticas con valores".
- Indicador de "recomendado" basado en el perfil y en lo que monitorean otros nodos similares de la flota.

### 10.3 Selección masiva
- **Por nodo individual:** checkboxes como ahora, pero sobre el catálogo completo.
- **Por vendor/familia (política):** "Para TODOS los Huawei VRP → monitorear: interfaces UP + CPU +
  memoria + ópticas DDM + MPLS LSP + BGP peers". Se aplica a nodos existentes y futuros del mismo perfil.
- **Por POP/sitio:** "Todos los nodos del POP ZZ901 → activar CPU + RAM + interfaces + ópticas".
- **Por rol:** "Todos los PE → MPLS completo + BGP + ópticas". "Todos los acceso → interfaces + CPU".
- **Perfil de monitoreo reutilizable:** guardar una selección como "perfil estándar PE" y aplicarlo
  con un clic a nuevos nodos o a un grupo.
- Las políticas masivas se almacenan y se re-aplican en cada re-discovery (interfaz nueva → se activa
  automáticamente si la política dice "todas las interfaces UP").

### 10.4 Re-discovery mejorado
- Periódico (configurable, defecto 24h) y bajo demanda (botón en UI y API).
- Detecta: interfaces nuevas, desaparecidas, renumeradas (por ifName + ifAlias), módulos ópticos
  insertados/extraídos, VRFs nuevas, peers BGP nuevos.
- Aplica automáticamente las políticas masivas a lo recién descubierto.
- Genera evento `discovery_change` con diff detallado (qué apareció, qué desapareció).

**Terminado cuando:** un Huawei NE8000 muestra 100+ ítems descubiertos organizados en 8 categorías;
una política "todos los Huawei → interfaces + CPU + ópticas" se aplica a 10 nodos en un clic;
un re-discovery detecta una interfaz nueva y la activa automáticamente según la política.

## M11 — Perfiles de transporte (óptico, microondas, DWDM) ⏸ en pausa (ADR-044)

**En pausa por decisión de alcance (2026-11-23).** Neo4j entrega la
capa autoritativa de transporte en solo lectura. El discovery y los
perfiles existentes se conservan. Los perfiles nuevos de microondas,
óptica y DWDM quedan fuera de este bloque.

> **Objetivo:** que equipos de transporte sean ciudadanos de primera clase, no solo nodos genéricos.

### 11.1 Vendor profiles de transporte
- **Ericsson MINI-LINK (microondas):**
  * Potencia Rx/Tx, SNR, modulación adaptativa (ACM), capacidad actual vs máxima.
  * Estado de radioenlace, BER, disponibilidad del enlace.
  * Alarmas de degradación de señal y cambio de modulación.
- **Huawei OptiX OSN/RTN:**
  * Tarjetas ópticas, potencias DDM por lambda, OSNR.
  * Cross-connects, protecciones (SNCP, MSP), alarmas de cruce de umbral.
  * Para RTN (microondas): potencia, modulación, throughput.
- **Cisco NCS / ASR9K con line cards ópticas:**
  * CISCO-ENTITY-SENSOR-MIB para DOM en cada SFP/XFP/QSFP.
  * Coherent optics: pre-FEC BER, CD, PMD, OSNR.
- **DWDM genérico (basado en estándares):**
  * Potencia por canal/lambda, amplificadores (EDFA gain), VOA, multiplexores.
  * Alarmas de pérdida de señal (LOS), degradación de señal (LOF).
- **Raisecom:**
  * SFP monitoring, puertos ópticos, protección de anillo.

### 11.2 Categorías nuevas en catálogo
- `transport_radio` (microondas: potencia, modulación, BER, ACM)
- `transport_optical` (DWDM/CWDM: potencia por lambda, OSNR, amplificadores)
- `transport_protection` (SNCP, MSP, anillos, switchover count)

### 11.3 Topología de transporte
- Los equipos de transporte se integran en la topología como nodos con enlaces tipo `transport`.
- Distinción visual: enlace de transporte (óptico/MW) vs enlace L2/L3 (ethernet/MPLS).

**Terminado cuando:** un Ericsson MINI-LINK del lab muestra potencia, modulación y BER en el catálogo;
un enlace de transporte aparece en la topología diferenciado de un enlace ethernet.

**Estado (2026-11-14, ADR-044):** hecho = radio del MINI-LINK TN (potencia Tx/Rx, estado, ES/SES/UAS/BBE, capacidad; modulación adaptativa y capacidad
actual **solo en el nodo FICTICIO `.23`**), DDM de Raisecom ROS y Ericsson SSR dentro de `optics`, categoría `transport_radio` en el catálogo y las
políticas, reglas de alerta de Rx/transmisor/portadora y de modulación (solo si el equipo informa su techo), tipo de enlace `transport` (migración 0022)
con estilo punteado y filtro. **Pendiente** (sin MIB, MIB que no compila o sin datos): `transport_optical` (lambdas, OSNR, EDFA; falta OPT-IF-MIB),
`transport_protection` y su regla de conmutación (solo documentada), Huawei RTN/OptiX (las MIB de radio no compilan), Cisco óptica coherente (sin datos),
Raisecom protección de anillo, **BER/SNR/MSE de radio** (la MIB no lo expone como magnitud medida). El criterio de «terminado» se cumple a medias.

**Clasificación de topología.** Cuando el enlace se infiere a partir de
una descripción, el tipo transporte requiere evidencia de `xf_radio`
en el mismo `ifIndex` y almacenada en la misma pasada de discovery. Un
discovery sin evidencia RF vigente conserva la inferencia por descripción.
LLDP mantiene la prioridad.

**Evidencia necesaria para ampliar cobertura:** por modelo y versión de
software, sysDescr/sysObjectID, MIB revisada con descripción de unidades e
índices, y la forma de las tablas correspondientes (columnas, tipos e índices),
sin walks ni valores del equipo. Para BER/SNR/MSE,
una lectura documentada de esa magnitud y el puerto asociado. Para ACM del
MINI-LINK, comprobar dentro de la red del operador, con las filas reales de
`xfCarrierTerminationTable`, el perfil actual, el máximo seleccionado y las
capacidades. Para óptica coherente, OptiX/RTN y protección de anillo, revisar
allí mismo las tablas de sensores, inventario y estado. Ninguna fila ni muestra
del equipo sale de esa red. La protección requiere además una transición
identificada para verificar el evento y su recuperación.

**Evidencia para una eventual reanudación de M11.** Operación de Transporte (Marcel
coordina) debe identificar dentro de su red un enlace RF real conocido, con
el sitio, equipo y puerto/ifIndex de los extremos A y B, que no se entregan.
Fuera solo van, por extremo, fabricante, modelo exacto, versión de software
y `sysObjectID`. La referencia RF del enlace (portadora, banda o frecuencia y
potencia Tx/Rx, con unidades) se anota y contrasta dentro de la red. Adjuntar la MIB autorizada y sus dependencias. **El walk de
interfaz, radio y portadora no se entrega, tampoco anonimizado** (decisión
del 2026-12-08): se examina dentro de la red del operador. El enlace y los
valores todavía no han sido identificados. Para retomar, la correlación de
puerto, ifIndex y fila RF vigente de cada extremo, con sus unidades y
sentido, se comprueba dentro de esa red; fuera de ella la regresión de
clasificación usa un fixture sintético con la misma forma. El resumen sin
valores (`tools/summarize_walk.py`) hoy solo cubre las tablas Huawei del
perfil.

## M12 — Fuentes de datos externas + integración Neo4j (solo lectura) ◐ parcial para operación real
> **Hecho en M12 (ADR-045), contra un Neo4j de laboratorio con datos ficticios.** Reemplaza el diseño original (módulo `transport`,
> variables `ZTNMS_NEO4J_*`, tabla `tx_route_cache`): la fuente se configura **desde la web** y vive en la base.
- **12.1 Marco de fuentes:** tabla `data_source` (migración 0023, secreto Fernet, mapa de esquema, TTL, intervalo, estado), módulo `datasources` con la
  pestaña «Fuentes de datos» (alta/edición, *Probar conexión*, *Sincronizar ahora*), extensible por tipo (hoy `neo4j`; Zabbix y PRTG en M14), rutas de
  escritura auditadas.
- **12.2 Neo4j de laboratorio:** `zt-lab-neo4j` (`neo4j:2026.07-community`, solo 127.0.0.1) y `lab/scripts/seed_neo4j.py` (idempotente, único escritor,
  grafo **ficticio** de 15 lugares y 43 hosts con tres cadenas de microondas, doble banda, ATN/R6K/PE-RAN, 5 servicios, nulos y mayúsculas mezcladas).
- **12.3 Cliente, consultas y caché:** cliente async de solo lectura con reconexión y *health check*; consultas desde el **mapa de esquema** (nombres
  validados y citados); lugar/hosts, vecinos (`TOPOLOGY_LINK` + `RadioLink`), camino más corto físico por defecto con tope de saltos, radios, servicios por
  *hop*; cruce POP↔Lugar y nodo↔Host; caché PostgreSQL con TTL, *snapshot* del worker y «último dato con su antigüedad» si la fuente no responde.
- **12.4 Vistas y API:** «Transporte (grafo externo)» en el POP, «En el grafo externo» en el nodo, `GET /api/v1/pops/{nemonico}/transport`,
  `GET /api/v1/nodes/{id}/graph`, `GET /api/v1/datasources/health`. Sin fuentes o con Neo4j caído, avisos en vez de fallos.

**Terminado cuando (cumplido con el lab ficticio):** el POP muestra sus equipos, enlaces (físico/lógico) y el camino hacia otro sitio; el resultado se
cachea y sobrevive a Neo4j caído con su antigüedad; sin fuentes todo funciona igual; tests con Neo4j simulado y contra `zt-lab-neo4j`.
**Sin verificar:** el grafo real (propiedades atípicas, tamaño, coste de `shortestPath` con miles de nodos). **Fuera → M13:** impacto y correlación con MPLS,
rutas alternativas, estado de los equipos TX por salto.
Para validar el grafo real se necesita su versión de Neo4j, mapa de etiquetas,
propiedades y relaciones, cardinalidades e índices, una cuenta de solo lectura
y pares de sitios con enlaces y caminos conocidos que permitan medir y
contrastar resultados. Las pruebas de aislamiento y vida útil de la caché
pueden usar el mapa y los datos del laboratorio.
La sincronización conserva la última caché confirmada si falla una
escritura local. `73e7a43` separa esa escritura del resultado de
conexión y lo verifica con un fallo SQL controlado en laboratorio.
El despliegue de `bfe3575` incorpora ese cambio en desarrollo. El pase de
consultas y caché con el grafo ficticio tuvo 20 pruebas aprobadas.

Para la ruta de un sitio, Neo4j es la fuente autoritativa de la capa
de transporte en solo lectura. La caché conserva su respuesta y
antigüedad; LLDP local aporta contexto independiente.

**Implementación local y simulación.** Cliente con formas de consulta
acotadas y credenciales separadas de la URI. Cada salto expone sus
extremos ordenados. La vista informa origen y frescura de la ruta.
Verificado contra Neo4j sintético aislado. La cuenta del destino debe
tener permisos de lectura, con independencia del modo del driver.
[Cláusulas de Cypher](https://neo4j.com/docs/cypher-manual/current/clauses/).

### Propuesta futura de M12 · Fuentes SQL de inventario

La fuente actual del operador es Neo4j, único conector disponible en
**Fuentes de datos**. SQL queda como ampliación futura, sin implementación
ni dependencia para el transporte. La propuesta conserva el diseño por
etapas para PostgreSQL, MySQL/MariaDB y SQL Server y la reutilización de
la actualización masiva de M8.
[ADR-076](DECISIONS.md#adr-076--2026-11-20--propuesta--fuentes-sql-para-enriquecer-inventario).

## M13 — Correlación de ruta end-to-end + impacto (IP + TX combinado) ◐ parcial
> **Objetivo:** ver la ruta completa de un servicio combinando IP/MPLS (local) + transporte (Neo4j).

- **Implementación local OSPF.** Transporte → Topología → Comparar rutas
  OSPF calcula rutas dirigidas dentro de un área desde JSON importado.
  Muestra coste, hasta cuatro variantes ECMP, alternativa ante una
  adyacencia excluida y pérdida de alcance desde el origen. Si se elige
  un Neo4j activo, agrega el camino físico autoritativo por tramo de
  sitio con su frescura. El cálculo IP no reconstruye el grafo TX.
- **Validación simulada.** `lab/import/ospf-m13.json`, rutas de coste 20
  y 30, un router sin alcance tras el corte, fallo de fuente e
  información guardada. API y web verificadas con rol lector y CSRF.
- **Validación real.** Pendiente contrastar el SPF importado con el
  reenvío. Interárea, MPLS, BGP, impacto TX y señal de continuidad de
  servicio quedan como extensiones del criterio completo.

- Correlación de caminos MPLS: MPLS-LSR-MIB (in-label → out-label → next-hop) para trazar LSP hop-by-hop.
- Overlay de transporte: entre cada par de routers, consultar Neo4j por el camino TX.
- Vista de servicio completa: VRF o pseudowire → todos los nodos IP + todos los hops TX.
- Análisis de impacto combinado:
  * Corte de grafo IP (networkx) + corte de grafo TX (Cypher).
  * "Si cae el enlace MW entre ZZ904 y ZZ907, ¿qué PEs quedan sin conectividad?"
  * "¿Tiene ZZ904 ruta de backup de transporte?" (paths alternativos en Neo4j).
- Mapa de redundancia: mostrar caminos de backup en ambas capas.
**Disponible en el grafo local.** En el detalle de un enlace LLDP registrado,
«Buscar otro camino LLDP» excluye sus dos puertos y muestra el itinerario
conocido, o la ausencia de otro camino observado. La información por
puerto y las observaciones unilaterales quedan visibles. Esto cubre una
parte del análisis de redundancia local. Chromium en la demo confirmó
L1 + L3 con L2 disponible, perdido y recuperado. SNMP confirmó UP,
DOWN y UP en sus dos puertos. El ensayo no generó tráfico de servicio.
[ADR-077](DECISIONS.md#adr-077--2026-11-20--camino-alternativo-observado-en-lldp-m13).

**Terminado cuando:** se puede consultar la ruta de un LSP y ver cada hop IP + TX;
el análisis de impacto de un enlace MW lista los PEs y sitios afectados.

### Mapa operacional · Interfaz y verificación parcial

Desde `bfe3575`, Inicio presenta el resumen operativo y el acceso rápido
«Ver topología». Las tarjetas se muestran en una sola vista con acceso
directo a la tabla filtrada desde Interfaces.
Transporte → Topología concentra Cytoscape, el grafo guardado y el
detalle. La vista operacional conserva el canvas delimitado con o sin inventario y
usa jerarquía superior–inferior y controles superpuestos. Integra sitio
con alertas por severidad, cobertura de comprobación y fecha guardada,
enfoque de vecindad directa y detalle LLDP/puertos separado por
protocolo. La afectación total requiere comprobación de cada nodo del
sitio. Los enlaces agrupados conservan sus miembros y la expansión es
local. La primera descarga trae el grafo completo sin historial de
muestras. Quedan carga incremental de red, capacidad a escala
operacional y correlación con datos reales de transporte y servicios.
Chromium en ambas instancias probó 1440/1040/390 px (`0f6c3db`).
La proyección sintética de 100 y 1.000 nodos respondió en 227 y 429 ms
en ese ensayo; con 1.000 nodos en cadena, las etiquetas globales requieren
zoom o filtros. La medición del navegador usó un grafo interceptado y
no acredita capacidad del backend.
La revisión de composición `51efde2` separa el alcance visual, los tipos
registrados, la disponibilidad y las alertas. Las ramas de agrupación
están diferenciadas del grafo guardado. No se añadió una fuente de datos.
La composición incluye navegación global separada e iconos locales.
El mapa jerárquico ajusta altura y encuadre a las
filas visibles. Debajo, el detalle conserva la identidad de la selección
y muestra pestañas según la evidencia disponible. Los trazos de pertenencia
y de enlaces resumidos tienen rótulos y estilos distintos.
El cierre visual `9eb21ce` organizó navegación contextual y tarjetas de
Inicio con datos existentes. La decisión posterior retira su minimapa
y la carga del renderizador y del grafo desde Inicio. En Topología, el espacio
de trabajo completo entra en pantalla completa; Escape conserva la
selección al salir. Los estados vacío y filtrado tienen acciones propias.
La selección, el resaltado y el panel comparten estado. Resumen muestra
la carga o el error HTTP y las respuestas tardías se descartan tras un
cambio de selección. El cierre funcional se verificó en la demo a
1440, 1040 y 390 px. El ajuste posterior distingue función y estado
en los marcadores, separa curvas paralelas y cuenta sus miembros en
la vista resumida. La función del equipo y el tipo de ubicación
proceden de campos independientes y la vista muestra su evidencia.
Los pendientes de M13 son funcionales.

### Evolución obligatoria de M13 · Topología de enrutamiento y servicios (pendiente)

ZT-NMS es un NMS generalista, local y Zero-Template. El mapa de transporte
aporta contexto. La evolución debe contrastar vecindad física LLDP/CDP,
interfaces SNMP, IGP (OSPF e IS-IS donde corresponda), BGP/MP-BGP,
LDP/MPLS, transporte Neo4j y dependencias de servicio. Cada relación
conserva fuente, protocolo, perspectiva, fecha, confianza y evidencia.

1. **OSPF primero**, por ser el IGP principal de la red MPLS del operador.
   Aceptación con datos reales y una falla conocida: verificar router ID,
   áreas, vecinos, ABR/ASBR, métricas, árbol SPF, mejor camino, ECMP,
   alternativa y cambios en el tiempo contra la perspectiva de los routers.
2. **LDP/MPLS.** Contrastar el camino IP calculado con FEC, etiquetas,
   LFIB y siguiente salto instalado. Verificar un LSP real antes y después
   de un cambio de ruta.
3. **BGP/MP-BGP.** Verificar sesiones, ASN, reflectores, siguiente salto,
   prefijos, VRF/VPN y AS_PATH con evidencia de los equipos. BGP-LS queda
   como fuente opcional, condicionada al soporte y autorización.
4. **Servicio y transporte.** Para un servicio conocido, relacionar
   interfaces, rutas y alternativas, LSP y dependencias Neo4j. Mostrar
   métricas, alertas, antigüedad e impacto por fuente. Una sesión BGP y una
   adyacencia física son relaciones diferentes. Acreditar continuidad
   requiere evidencia de reenvío o tráfico del servicio.

Dependencias: pruebas con datos reales de equipos, inventario de servicios y acceso
autorizado a las fuentes de enrutamiento y transporte, todo dentro de la red del operador. El mapa base usa
recolectores vigentes. Los recolectores nuevos quedan pendientes.
Para el primer contraste OSPF, el catálogo actual aporta vecinos y
contadores de área. Falta un par de routers con router IDs e interfaces
conocidas, área y coste, y una captura autorizada de vecindades y siguiente
salto antes y después del mismo incidente o cambio. Esa evidencia se
revisa dentro de la red del operador, no se entrega, y allí permite comprobar dirección, ECMP y cambios de camino en el primer tramo.

**Evaluación posterior de navegación.** Comparar el menú actual con un
sidebar plegable usando Inicio, importación, alta, aplicación de política,
Topología, alertas y salud del poller. La adopción depende de resultados
en tareas reales y de preservar rutas, permisos, teclado y móvil.

## M14 — Importadores Zabbix/PRTG + migración ◐ parcial

En **Inventario → Importar nodos → Importar desde Zabbix o PRTG** se
previsualizan exportaciones JSON y se elige un sitio existente. PRTG
usa un JSON que reúne las tablas guardadas como `devices` y `sensors`.
Los fixtures están en `lab/import/`. La vista previa separa filas
incorporables, existentes, conflictivas e inválidas. El importador
existente confirma y presenta resultados por fila. Los intervalos y
umbrales reconocidos se muestran como referencia.

Referencias de formato. [Zabbix](https://www.zabbix.com/documentation/current/en/manual/config/xml_export_import/hosts),
[PRTG](https://www.paessler.com/manuals/prtg/http-api).

**Criterios históricos de migración de monitoreo pendientes.**
- Módulo `importers/`: lee hosts, ítems SNMP, umbrales e intervalos desde API de Zabbix
  (`host.get`, `item.get`, `trigger.get`) o PRTG (API v1 `sensortree` + v2).
- Normaliza en tablas `legacy_*` y alimenta recomendaciones del catálogo.
- Modo migración: importar y activar automáticamente los mismos ítems que ya se monitoreaban.
**Terminado cuando:** un Zabbix con 100 hosts se importa y los mismos ítems quedan activos en zt-nms.

## M15 — IA/ML (anomalías, RAG, agente) ◐ local implementado y desplegado

**Despliegue 2026-11-23:** `ai` activo en :8480 y :8496 con verificación en
Chromium sobre las instancias reales (ver HANDOFF). **Proveedor por defecto:
reglas deterministas; el agente con modelo local (Ollama) es opcional y
está integrado desde 2026-11-24 (ADR-081).** **Límites conocidos:** sin evaluación con corpus ni eventos
reales (dentro de la red del operador, con modelo local); OSPF solo sobre captura guardada sin pantalla
propia; documentos contradictorios sin conciliar; impacto solo por LLDP;
la demo no tiene documentos ni `datasources`.

**Asistente operacional (ADR-079, 2026-11-23).** Vista «Asistente
operacional» y `POST /api/v1/ai/ask`: resumen, evidencia, impacto,
confianza, evidencia faltante, fuentes y citas, y comprobaciones seguras.
Distingue hecho observado, dato importado, inferencia y desconocido.
Pruebas: 8 unitarias y 15 de integración (alerta con evidencia, anomalía
insuficiente, recolección degradada, interfaz caída sin nodo caído, OSPF
alternativo, Neo4j inaccesible o antiguo, documentos con instrucciones o
contradictorios, permisos, cita inexistente, sin evidencia, auditoría) y
`scripts/test_browser_ai.sh` (38 comprobaciones en escritorio y 38 en
móvil; capturas en `docs/capturas/ai/`). **Pendiente, validación
externa:** evaluar con corpus y eventos reales; no hay resultados.


El módulo opcional `ai` en `ZTNMS_MODULES` añade **Operación →
Análisis asistido**. Reutiliza las muestras guardadas y la
búsqueda documental. Explica desviación, media y dispersión para
gauges y distingue datos insuficientes, antiguos o con error.
Presenta extractos con documento y página. Las rutas son de lectura
y verifican separadamente los permisos de inventario y documentos.
La prueba aislada comprueba opt-in, permisos, citas y una anomalía.

**Criterios históricos pendientes de ampliar o validar.**
- Baselines por métrica y detección de anomalías (Z-score, isolation forest, prophet).
- RAG sobre MIBs, eventos y runbooks (pgvector + embeddings).
- Agente con herramientas de solo lectura (SQL acotado, estado de nodo, topología). **Arranque hecho (ADR-081, 2026-11-24):** servidor MCP propio con esas tres herramientas, agente con modelo que cita evidencia y respuesta con reglas si el modelo falla. Probado contra el Ollama real de esta VM (`llama3.1:8b`). **`zt-api` de dev conectado al Ollama (opt-in `make up OLLAMA=1`); la demo no.** **Hecho después (2026-11-24/25):** selector «Motor» en la vista web, demo conectada al modelo, `ZTNMS_AI_NUM_THREAD` (72 s → 30 s en la consulta de prueba), guard de afirmaciones del modelo contra la evidencia citada (`grounding.py`) y verificación en Chromium contra la demo. **Pendiente:** herramienta de documentos en MCP, MPLS (sin datos); el guard no lee cifras en letras y el error original no se reprodujo con el modelo real.
- Backend de inferencia configurable: GPU local / Ollama externo / API. **Ollama hecho** (`ZTNMS_AI_OLLAMA_URL`, `ZTNMS_AI_MODEL`); otro backend es otra clase.
**Terminado cuando:** con IA desactivada todo funciona igual; con IA activa, responde preguntas sobre
eventos del lab citando los datos usados; detecta anomalía en una métrica sin regla estática.

## M16 — Optimización de escala (1.000+ nodos) ◐ cerrado a 50 destinos; 1.000+ y 24 h pendientes

**Alcance vigente.** Reutilizar «Cómo recolectar» para frecuencias
individuales y masivas, días, horas y zona IANA, con herencia y
excepciones. Las métricas habituales sin configuración parten de
300 s. Los intervalos activos se conservan hasta un cambio explícito.
El operador debe ver el impacto y próximas ejecuciones antes de
confirmar. Rediscovery e inventario se programan por separado del
monitoreo y de las ventanas de mantenimiento de alertas. Fuera de
horario, mostrar pausa y antigüedad de la última muestra.

**Implementado y verificado en desarrollo.**

- Admisión acotada por carril, replanificación al liberar reservas,
  prioridad de Base y Alarmas en empates de vencimiento, y arranques
  espaciados. La admisión se limita antes de preparar accesos y crear
  tareas. El resultado no cambia los límites configurados.
- **Monitoreo → Cómo recolectar** dispone de intervalos y horarios
  semanales de monitoreo y redescubrimiento automático. Alcance global,
  por sitio, rol o nodo. La vista previa muestra el alcance, el origen
  efectivo, excepciones y ejemplos de apertura o intervalo. El
  intervalo de los ítems que ya existen permanece en su valor guardado.
- **Inventario → Nodos → Datos** distingue «Fuera de horario» y muestra
  la antigüedad de la última muestra. Base y Alarmas continúan, y el
  chequeo SNMP de disponibilidad cubre nodos sin lecturas continuas.
  La pausa no es mantenimiento de alertas. En reapertura o reinicio
  cada ítem tiene un vencimiento pendiente, no un historial por recuperar.
- **Sistema → Poller → Cupos avanzados del recolector** muestra cupos,
  activos y espera admitida por carril y recolector en instantáneas de
  un minuto. Los cupos se ajustan en la configuración del servicio.

**Escala de laboratorio.** El preflight verificó los 1.000 agentes.
Con cupo 16 se recibieron 1.180/8.000 muestras, p99 de atraso 51,29 s,
y el arnés terminó con 2. Con cupo 128 hubo timeout del pool y salida 1.
La corrección posterior de la ventana y del GET numérico obtuvo
8.000/8.000 muestras en dos pruebas cortas de cuatro shards. Se
conserva el presupuesto global. Queda pendiente el ensayo sostenido
de 24 h y el contraste con equipos reales.

**Pendiente de escala.** La consulta de candidatos aún puede leer
todos los vencidos del shard. Falta medir presión de PostgreSQL,
equidad sostenida y dispersión de arranques con carga representativa,
y cumplir el ensayo de 1.000 nodos durante 24 h. Las importaciones
siguen siendo disparadas por el operador. La vista previa muestra
ejemplos, no garantiza la hora exacta a la que habrá un cupo.

El poller conserva las métricas de trabajos completados mientras se
confirma otra ventana de estadísticas. La prueba de PostgreSQL cubre
confirmación demorada y fallo previo a confirmar. La corrección permite
medir las ventanas posteriores. La cadencia, el ensayo sostenido y la
guía de dimensionamiento siguen pendientes.
[Resultados históricos y límites](bench/poller-m6.md).

- Connection pooling avanzado, bulk inserts optimizados, compression policies agresivas.
- Sharding del poller por partición de nodos.
- Caché de resultados de discovery y catálogo.
- Benchmark documentado: 1.000 nodos a 60s durante 24h — CPU, RAM, disco, lag.
- Guía de dimensionamiento actualizada con datos reales.
**Terminado cuando:** benchmark de 1.000 nodos sostenido 24h sin degradación; guía publicada.

## M17 — Detección continua de loops L2 mediante traps ◐

El alcance actualizado empieza por correlacionar traps y vecindades o
interfaces guardadas. La correlación original con contadores SNMP queda
como ampliación sujeta a evidencia. Los ensayos sostenidos de M16 se
registran en su propio apartado.

- **Implementación local · completada.** Reutiliza receptor, almacenamiento de traps,
  alertas, permisos y auditoría. Normaliza BRIDGE-MIB e IF-MIB, y admite
  mapeos explícitos de OID para protección, movimiento MAC, tormentas y
  recuperación. Una ventana de 120 s correlaciona contexto compatible
  de sitio, VLAN, nodo, puerto, MAC o vecindad LLDP observada. Dos familias
  fuertes distintas en puertos relacionados permiten confirmar. STP
  aislado y ráfagas de cambios de interfaces tienen su propio tratamiento.
- **Validación simulada · completada.** Fixtures BER y emisor UDP en loopback.
  PostgreSQL desechable para señales aisladas y duplicadas, orden,
  vecindades LLDP guardadas, inundación, recuperación y reapertura, roles y
  auditoría. [Reproducción](LAB.md#m17--traps-de-loop-l2-en-laboratorio).
- **Validación en red real.** Pendiente. Operación de Red revisa las señales
  dentro de su red y entrega solo los mapeos de OID de definición (no los de instancia) con modelo y versión
  (sin puertos, VLAN, MAC ni vecinos reales). El criterio operativo incluye un
  incidente conocido, su recuperación y un control de broadcast normal.

## M18 — Vista de afectación por sitio y por tecnología (3G, 4G, 5G) ⬜
> **Hito posterior.** Se registra al final del roadmap; no forma parte del cambio de «Sitio como dato del nodo» (ADR-063).

- Una vista por **sitio** que muestre qué servicio queda afectado cuando caen uno o varios de sus nodos, **por tecnología (3G, 4G, 5G)**: qué nodos/equipos sirven cada tecnología en ese sitio (según su tipo de nodo, familia y las interfaces/portadoras que el equipo expone; zero-template: solo lo que el catálogo descubrió, sin listas por modelo).
- **Declarar una caída completa del sitio exige considerar la cobertura disponible:** el sitio solo está «caído» si **ninguna** de sus tecnologías tiene un equipo medido en servicio **y** ningún otro sitio cercano cubre la zona con esa tecnología (cobertura por sectores/solapamiento, a partir de las coordenadas del sitio y de la fuente de datos externa de transporte cuando exista). Si un sitio pierde una tecnología pero otra sigue en servicio, o su zona queda cubierta por un sitio vecino, la vista dice «afectado parcialmente» / «cubierto por…», no «caído».
- Reutilizar lo que ya existe: estado de sitio por nodos medidos (`core/site_status.py`, ADR-048: un sitio está «caído» solo si todos sus nodos medidos lo están), impacto de un nodo vía LLDP (`core/impact.py`) y las asociaciones de transporte del grafo externo (M12/M13). La cobertura es un dato **nuevo** que hoy no existe en el modelo: se define y valida con datos reales antes de implementarla (no se supone).
**Terminado cuando:** con nodos de laboratorio de distintas tecnologías en un sitio, la vista muestra la afectación por tecnología al caer cada uno, y solo declara «sitio caído» cuando ninguna tecnología tiene equipo en servicio y la cobertura vecina no lo cubre; los casos intermedios se dicen como tales.

## Operación de fallas y reglas de traps (ADR-084, transversal a M5, M15 y M17) ◐

- **Hecho (2026-11-26, dev):** filtro de alarmas por tipo en chat, Inicio y Alertas; panel único «Resumen de red y asistente»;
  reglas de traps del operador (una recepción, N en ventana o umbral numérico; agrupación; recuperación; vista previa; activación).
- **Aceptado (2026-11-27):** demo ronda4 (Inicio, tabla y chat), con aceptación visual del usuario.
- **Certificado (2026-11-27):** `v0.16.0` con instalación limpia, actualización desde 0.15.4 y retorno ensayado; sin desplegar.
- **Certificado (2026-11-27):** `v0.17.0` suma el diagnóstico documental del chat (ADR-085); sin desplegar.
- **Pendiente:** validar OID y varbinds Huawei reales con capturas revisadas dentro de la red del operador; reglas sobre traps v1/v3 (M7b);
  permisos por sitio (no existen).

## Pendientes transversales

**Estado al 2026-11-26:** `make test` completo pasa (1284 pasadas, 7 omitidas) y `make test-volume` pasa. El detalle, las causas
corregidas y lo no reproducido están en [ESTADO-HITOS.md](ESTADO-HITOS.md) («Salud de las pruebas»). La lista de excepciones medida el
2026-11-23 (fallos previos y cuelgues) queda superada; se conserva en la historia de git.
