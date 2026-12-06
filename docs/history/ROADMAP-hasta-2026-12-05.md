# Secciones de estado retiradas del ROADMAP (hasta 2026-12-05)

Historia; manda [ROADMAP.md](../ROADMAP.md).

## Flujo principal: el operador elige qué monitorear (2026-12-05, `0cc2f42`)

| Estado | Qué |
|---|---|
| Demostrado con simuladores | Alta «descubrir y elegir después», nombre manual, resultado en el catálogo, confirmación, primera muestra, política elegida, lote mixto, conservación al redescubrir |
| **No aprobado** | Codex no aprueba; Antigravity con observaciones en laboratorio (HANDOFF) |
| **Pendiente** | Catálogos grandes (límite de 1000 campos), políticas heredadas junto a la elegida, activaciones de un paso en la ficha, caminos del lote; selector de episodio; hostname/FQDN |
| En espera | Revisión visual del usuario; decisión sobre qué corregir; sin candidata nueva |

## Candidata de PoC 0.19.0-rc.2 (2026-12-04)

| Estado | Qué |
|---|---|
| Comprobado desde el paquete, con simuladores | Instalación, actualización desde 0.18.0, alta por IP → primera muestra, confirmación en el chat |
| Aceptado por el usuario para la PoC | Limitaciones de las consultas históricas ([guía](../POC-0.19.0-rc.2.md)); Codex no cerró, Antigravity sí |
| En curso | Revisión web del usuario |
| **Pendiente** | **Selector explícito de episodio** en las consultas históricas; alta por hostname/FQDN; salto anterior por LLDP o descripción |
| Sin validar en terreno | Equipos y servidores de consola reales (no aprobada) |

## Preguntas históricas del chat (2026-12-04, `3c7e426`)

Sin sesiones sin confirmación (ambos revisores). Abiertos defectos de alcance de solo lectura (HANDOFF); Codex no cierra:
**0.19.0-rc.2 sin generar**, a la espera de la decisión del usuario.

## Confirmación explícita desde el chat (2026-12-04, `2b995ec`, ADR-105)

| Estado | Qué |
|---|---|
| Comprobado con simuladores | Escribir no conecta; el botón sobre un id abre una sola sesión en el equipo mostrado; suite 1695/0 |
| **Abierto** | Codex no cierra (carrera de IP y dos preguntas históricas); **0.19.0-rc.2 no generada** |
| Sin validar en terreno | Equipos y servidores de consola reales |
| Pendiente funcional | Alta por hostname/FQDN; salto anterior por LLDP o descripción |

## Selección del destino del diagnóstico (2026-12-04, `f9cc346`, ADR-104)

| Estado | Qué |
|---|---|
| Comprobado con simuladores | A seleccionado y «Diagnostica B ahora»: cambio, confirmación y solo la línea de B; consultas históricas sin sesiones |
| **Abierto** | Codex no cierra el defecto (HANDOFF); **0.19.0-rc.2 no generada**; falta la decisión sobre confirmar siempre con un clic |
| Sin validar en terreno | Todo lo anterior: no hay equipos ni servidores de consola reales |
| Pendiente funcional | Alta por hostname/FQDN; diagnóstico por vías alternativas, con revisión del puerto vecino por LLDP o descripción (salto anterior) |
| Motor | «Reglas» sigue por defecto en la PoC; los resultados de OTel quedan como experimento |

## Candidata de PoC 0.19.0-rc.1 (2026-12-03)

| Estado | Qué |
|---|---|
| Comprobado en laboratorio, desde el paquete | Instalación, actualización desde 0.18.0, reinicios, alta por IP, CLI, consola SAFE por Telnet, CSV/Excel, primera muestra, alarma y diagnóstico |
| Pendiente en la VM piloto | Instalar con `--web-bind`/`--https-proxy`, reinicio de VM, recursos, revisión visual, retorno a 0.18.0 |
| Pendiente con equipos reales (**no aprobada**) | Hallazgo del chat que diagnostica el nodo del contexto, credencial SAFE antes de verificar, fabricantes, consola y traps reales |
| Pendiente funcional | **Alta por hostname/FQDN** (hoy solo IP) |

Detalle: [POC-0.19.0-rc.1.md](../POC-0.19.0-rc.1.md).

## Estado vigente (2026-12-03)

**Último cierre (`d1f97d7`):** suite 1627 pasadas, 0 fallidas; Codex y Antigravity aprueban con observaciones los cuatro
pendientes de `a08c0ab` ([HANDOFF](../HANDOFF.md)). **Primer enlace de la revisión visual:**
`http://192.168.0.222:8497/m/discovery/nodes/new`.

Esta sección manda sobre las tablas históricas de más abajo cuando difieran.

### Qué código sirve cada entorno (comparado archivo por archivo con Git)

| Entorno | Código | Base | Tiene | No tiene |
|---|---|---|---|---|
| `:8480` desarrollo | `88d7c87` | 0040 | Recolector con muestras vivas, `selfhealth`, `ai` con Ollama, diagnóstico y MCP `diagnosticar_nodo` | ADR-097–103: correlación, credencial SAFE propia, identidad, tres flujos |
| `:8497` aislado sintético | `d1f97d7` | 0043 | api y worker, consolas simuladas, datos sintéticos | Recolector, `selfhealth`, modelo de IA |
| `:8496` demo (solo `127.0.0.1`) | `c6ad7ae` | — | Demo aceptada (ronda4) | Todo lo posterior |
| Último bundle certificado | `v0.18.0` | 0038 | Sin desplegar | Migraciones 0039–0043 y ADR-088–103 |

### Capacidades

| Capacidad | Qué puede hacer hoy el operador | Entorno | Comprobado | Abierto | Cómo se verifica el cierre |
|---|---|---|---|---|---|
| Monitoreo de punta a punta | Alta o importación, descubrir, elegir, recolectar, ver muestras | `:8480` (`:8497` no recolecta) | Suite y laboratorio; muestras llegando en `:8480` el 2026-12-03 | No se recorrió con el código `a08c0ab` en un entorno con recolector; cadencia a escala; equipos reales | Recorrido web 1 sobre `a08c0ab` con recolector; walks reales |
| Salud de ZT‑NMS | Pestaña Sistema, aviso por incidente y recuperación | `:8480` | ADR-093, suite | Recursos por contenedor excluidos; 1.000 nodos/24 h | Recorrido en Sistema; ensayo autorizado |
| Alarmas y traps | Reglas, estados, recuperación por evidencia, reglas de traps | `:8480` | Suite, recorrido de ciclo con fixtures | 8–10, E, F, G5–G8; sin trap de equipo real; M7b diferido | Prueba por hallazgo; trap real |
| Consola SAFE | Servidores y líneas, tres flujos, identidad antes de comandos | `:8497` (parcial en `:8480`) | Suite, simulador, demo | Ver grupos 1–3; nunca contra hardware | Prueba con equipo y servidor de consola reales autorizados |
| MCP | Herramientas de lectura y `diagnosticar_nodo` | `:8480` (salida limpiada solo en `:8497`) | Suite, cliente HTTP contra dev, error fijo en `:8497` | Texto externo por título documental y contexto del chat (grupo 8) | Dictámenes sin bloqueantes y cliente real |
| Correlación con Neo4j | «Tramo probable» o «no determinada» en la alarma de nodo sin gestión | `:8497` | Suite y episodios sintéticos | Ver grupo 4; grafo real | Pares de sitios y caminos reales conocidos |
| Documentos y asistente | Subir guías, preguntas con evidencia y citas | `:8480` (modelo), `:8497` (reglas) | Suite, fixtures sintéticos | Recuperación **textual**, sin semántica; corpus real; API externa sin probar | Preguntas de control sobre guías reales |
| Preparación del piloto | Bundle `v0.18.0` instalable | sin desplegar | Instalación, actualización y retorno (v0.18.0) | Lo posterior no está empaquetado; actualización desde 0.12.0 sin certificar | `make bundle`, `test-install`, `test-upgrade` del candidato elegido, con autorización |

### Problemas abiertos, agrupados

1. **Cuánto prueba que la línea es la del nodo** (decisiones de producto): renombrar cambia el nombre que autoriza; la lista
   de revisión no bloquea; la credencial viaja antes de ver el prompt (Telnet en claro); Enter y paginación antes de verificar;
   alias DNS e IP cuentan como servidores distintos; sin restricción única de línea.
2. **Ciclo de vida de la sesión de línea:** señales de cierre y latencia sin comprobar en hardware; sin liberación manual;
   renovación de reserva y auditoría al cancelar (AG106-03).
3. **Registro de verificación e identidad en pantalla:** editor de nombre puede mostrar uno que el modelo descarta (A106-03);
   revisión de consola sin revalidar `sysName` (AG106-06); método heredado y A105-03 sin prueba propia.
4. **Correlación:** nota de recuperación sin tramo caído (AG106-04); traps, ifIndex, ifAdminStatus y Neo4j sin validar en real.
5. **Alarmas:** hallazgos 8–10 (ADR-090), E y F, G5–G8 (ADR-091).
6. **Límites de entrada:** tiempos de CLI sin tope y rangos de enteros.
7. **Escala y empaquetado:** 1.000 nodos/24 h; actualización desde 0.12.0; M7b diferido.
8. **Texto externo hacia el modelo fuera de `missing`:** título documental como fuente de la evidencia y contexto que el chat
   antepone a la pregunta; detección por patrones. Cierre: prueba por cada camino con una instrucción sintética.
9. **Permisos y pruebas (bajas):** `core.inventory.view` en seguimiento del chat y `topology_neighbors`; `mibdb.view` en
   `mib_lookup`; A105-03 y AG104-03 sin prueba propia. Los cuatro pendientes de `a08c0ab` quedaron cerrados en `d1f97d7`.
Lo que depende de datos reales sigue en [BLOQUEOS.md](../BLOQUEOS.md). Las ideas futuras permanecen en el backlog de este
documento (M13 evolución, M12 SQL, M18, navegación).

## Siguiente hito: revisión web

Objetivo: recorrer las pantallas antes de decidir cambios visuales. **Hito cerrado** cuando cada recorrido tenga anotado
«aprobado», «con observaciones» o «bloqueado», en escritorio (1440 px) y móvil (390 px).

**Bases:** `A` = `http://192.168.0.222:8497` (código `d1f97d7`, datos sintéticos, usuario `revisor`/admin; archivo de acceso
`dist/proofs/correlacion-aislada/acceso-revision.txt`; también existe `lector`, rol lectura, cuya contraseña no está en ese
archivo: un admin la restablece en `A/admin/users`). `D` = `http://192.168.0.222:8480` (desarrollo, código `88d7c87`, **anterior**
a ADR-097–103, con recolector). En `D` los recorridos que guardan datos modifican la base de desarrollo.

Los enlaces de `D` no se comprobaron con sesión iniciada. Las comprobaciones del 2026-12-03 sobre `A` fueron peticiones GET con sesión de administrador (responden 200); **no** hubo una
pasada visual nueva ni de móvil sobre todos los enlaces. El «resultado esperado» es lo que debe confirmar la revisión.

En móvil, en todos: sin barra horizontal de página, tablas como fichas, menú por toque y los botones de confirmar visibles.

**Empezar por** `A/m/discovery/nodes/new` (pantalla de alta; respondió 200 el 2026-12-03 con `d1f97d7`), seguir con
`A/m/alerting/alert/32`, las fichas de consola y el asistente. El recorrido 1 completo necesita `D`.

### 1. Agregar o importar → descubrir → elegir qué monitorear → primera muestra (primero)

`A` **no puede completar este recorrido**: no tiene recolector, sus nodos quedan «new» sin catálogo y no hay muestras. Se
recorre completo en `D`, con la revisión anterior.

| Paso | Enlace | Rol | Escritorio | Móvil |
|---|---|---|---|---|
| 1a Alta | `D/m/discovery/nodes/new` (IP libre del simulador `172.31.10.11`, credencial `lab-huawei`) | operador | Se crea el nodo y se ve el avance de identificación | Formulario en una columna |
| 1b Importación (alternativa) | `D/m/discovery/bulk` | operador | Plantilla, vista previa por fila y resultado | Filas como fichas |
| 2 Descubrimiento | `D/inventory/nodes` → el nodo nuevo | lectura | Nombre completo e IP, familia identificada, etapas | Ficha legible |
| 3 Elegir | `D/inventory/nodes/{id}/catalog` | operador | Capacidades que el equipo expone; activar selección | Casillas accionables |
| 4 Primera muestra | `D/inventory/nodes/{id}/data` | lectura | Valor y hora tras el intervalo (hasta 300 s por defecto) | Tarjetas por ítem |

Solo la pantalla de alta e importación **nueva** (con «Consola SAFE») se mira en `A/m/discovery/nodes/new`,
`A/m/discovery/bulk` y `A/m/discovery/bulk?mode=update`.

### 2. Alarma → diagnóstico → evidencia → ficha del nodo (en `A`)

| Enlace | Rol | Resultado esperado (escritorio; móvil igual en columna) |
|---|---|---|
| `A/m/alerting/` | lectura | Condición técnica, tendencia y atención separadas |
| `A/m/alerting/alert/32` | lectura; admin ve auditorías | Diagnóstico por vías, identidad comprobada, episodio vigente separado del anterior |
| `A/m/alerting/alert/4`, `/3` | lectura | «Tramo probable» solo con caída observada, con pro, contra y faltante |
| `A/m/alerting/alert/5` | lectura | «Causa no determinada» y qué falta |
| `A/inventory/nodes/41` | lectura | Ficha enlazada desde la alarma |

### 3. Los tres flujos de consola SAFE (en `A`)

| Flujo | Enlace | Rol | Resultado esperado |
|---|---|---|---|
| Alta manual | `A/inventory/nodes/40#consola` | operador | Servidor, puerto, identidad de referencia y estado de verificación |
| Importación con consola | `A/inventory/nodes/45#consola` (sin consola: `/44#consola`) | operador | La línea importada «Pendiente de verificación»; el otro nodo sin línea |
| Actualización por planilla | `A/m/discovery/bulk?mode=update` | operador | Vista previa por fila; repetir da «Sin cambios»; guardar no abre sesiones |
| Línea correcta | `A/inventory/nodes/41#consola` | lectura | Verificada, con fecha |
| Otro equipo en la línea | `A/inventory/nodes/43#consola` | lectura | Dice quién respondió y que no se enviaron comandos |
| Lista de revisión | `A/m/cli/consoles#console-names` | admin | Líneas cuyo nombre conviene revisar (informativa, no bloquea) |

### 4. Consulta libre del asistente

| Enlace | Rol | Resultado esperado |
|---|---|---|
| `A/m/ai/assistant?nodo=41` | lectura (el diagnóstico en vivo exige `cli.run`) | Responde con reglas (sin modelo en `A`), con evidencia y «Cómo se obtuvo esta respuesta» |
| `D/m/ai/assistant` | lectura | Con modelo local (Ollama), revisión anterior |
| `D/documents` | lectura | Guías sintéticas; la búsqueda es textual |

### Pantallas que dependen de un defecto abierto

Todas las de arriba se pueden mirar. Estas no permiten dar por bueno su **resultado** hasta cerrar lo indicado:

| Pantalla | Se puede revisar | Depende de |
|---|---|---|
| Recorrido 1 completo en `A` | No (sin recolector; límite del entorno) | Un entorno con recolector y `d1f97d7` |
| Asistente con modelo ante texto de equipos con forma de orden | Disposición sí | Grupo 8 (título documental y contexto del chat); `A` no tiene modelo |
| Editor de nombre de nodo con nombres heredados (`unknown`, `<private>`) | Sí | A106-03 |
| Alarmas en `D`: título y umbral al abrir, «sin lectura reciente», texto de cierre por linkUp | Sí | ADR-090 nº 8 y 10; ADR-091 G6 |
| Salud de ZT‑NMS: `D/m/selfhealth/` (lectura) | Sí, solo en `D` | Revisión anterior |

