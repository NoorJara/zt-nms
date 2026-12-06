# Roadmap — zt-nms

Regla: un hito a la vez. Un hito se cierra solo cuando cumple **todos** sus criterios y `make test` pasa.
Estado: ⬜ pendiente · ◐ parcial · ✅ terminado

> **Nota de numeración:** Claude Code mantiene su propia secuencia interna de milestones (con sub-commits).
> Este roadmap es la referencia canónica del alcance; la implementación puede agrupar o dividir hitos.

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
| Aceptado por el usuario para la PoC | Limitaciones de las consultas históricas ([guía](POC-0.19.0-rc.2.md)); Codex no cerró, Antigravity sí |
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

Detalle: [POC-0.19.0-rc.1.md](POC-0.19.0-rc.1.md).

## Estado vigente (2026-12-03)

**Último cierre (`d1f97d7`):** suite 1627 pasadas, 0 fallidas; Codex y Antigravity aprueban con observaciones los cuatro
pendientes de `a08c0ab` ([HANDOFF](HANDOFF.md)). **Primer enlace de la revisión visual:**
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
Lo que depende de datos reales sigue en [BLOQUEOS.md](BLOQUEOS.md). Las ideas futuras permanecen en el backlog de este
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

## Estado verificable de M0–M16

El estado funcional se refiere a los criterios del hito. Las verificaciones
de entrega corresponden a una versión y se registran en
[CIERRE-V1](CIERRE-V1.md). La última regresión recuperada tiene exclusiones,
detalladas en el [HANDOFF](HANDOFF.md#4-pruebas-históricas-de-claude-code-probado-en-sesión-anterior).

| Hito y objetivo | Estado real | Implementado y evidencia | Qué falta para aceptar | Datos o decisión |
|---|---|---|---|---|
| M0 · Esqueleto y laboratorio mínimo | Terminado | Paquete, configuración, Compose, migraciones, herramientas y simuladores. Base y migraciones verificadas por readiness de desarrollo. | Cumplido en desarrollo. | Ninguna para el hito. |
| M1 · SNMP e identificación | Terminado | Cliente async, credenciales v2c/v3, identificación por perfil y validador. Regresión y simuladores SNMP del HANDOFF. | Cumplido en laboratorio. | sysObjectID/sysDescr y muestras reales para validar variantes de la red. |
| M2 · Base de MIB compilada | Terminado | Compilación, búsqueda, resolución y carga vía módulo mibdb; migración de módulo reportada en HANDOFF. | La cobertura de MIB privadas se amplía con los perfiles que las requieren. | MIB autorizadas de cada versión y sus dependencias. |
| M3 · Discovery dirigido y catálogo | Terminado | Sondeo, walks presupuestados y catálogo persistente. Flujo multifamilia, timeout y discovery parcial en `70706bb`. | Cumplido en laboratorio para las tablas soportadas. | Grabaciones reales para ampliar cobertura. |
| M4 · Poller y series temporales | Terminado | Planificador, reservas, contadores, COPY e hypertables. Resiliencia 20/20 en `6abf61f`. | Cadencia bajo carga y escala se siguen en M16. | Ventanas de recolección y presupuesto operativo para dimensionar. |
| M5 · Alertas y traps | Terminado | Reglas, estados, eventos, receptor v2c y decodificación. La caída y recuperación del simulador abrieron y resolvieron alertas en `6abf61f`. | La recepción de un trap de equipo real sigue pendiente para V1. | Confirmar versiones emitidas, canales y alcance M7b. |
| M6 · UI de operación | Terminado | Alta, catálogo, alertas, eventos, login y validación SNMP. Recorridos Chromium en HANDOFF. | Quedan mejoras de legibilidad y lotes. El ensayo de cadencia de una hora quedó por debajo del objetivo. | Tamaño representativo de lotes y criterio de capacidad de V1. |
| M7 · Topología, laboratorio y bundle | Terminado | LLDP por CLI y topología. Laboratorio interconectado `da7e521`; instalación y actualización histórica del bundle 0.12.0. | RC.2 aceptado como base limpia del piloto. Faltan candidato operativo y certificación histórica. | Alcance, destino y origen de actualización. |
| M8 · Sitios e importación masiva | Terminado | v0.9.0. Excel, mapeo, asignación por nemónico y discovery escalonado; recorrido Chromium en `2781eb9` y mejoras en `9996362`. [Volumen histórico](bench/import-m8.md) de 1.000 y 10.000 filas sin discovery. | Importación y asignación a escala de 500 verificadas. La última regresión completa recuperada excluyó el test de volumen. | Muestra representativa y reglas reales de nombres y sitios. |
| M9 · Salud del NMS | Parcial | Nodo interno, métricas y alerta de atraso `939a43c`. v0.10.0 se cerró con excepciones. | Volcado concurrente corregido en `68dcf10`. Recursos por contenedor y profundidad de NOTIFY quedaron fuera. | Excepciones cerradas el 2026-11-25 (ADR-042, adenda): cola NOTIFY medida; recursos por contenedor, excepción permanente. Nada pendiente de tu parte salvo objetar la decisión. |
| M10 · Discovery por perfil y selección masiva | Parcial (alcance V1 reducido, ADR-043) | Tablas ampliadas, catálogo, políticas reutilizables con ventanas semanales, redescubrimiento y diff (`45da526`, `900d6d8`, `618c75f`, `f23f3eb`). | QoS, ARP/MAC, LSDB y recomendación por flota fuera de ADR-043; validar tablas propietarias y evidencia completa de aceptación. | MIB y walks reales de Huawei; confirmar alcance original o reducido. | **2026-11-25:** recomendación por flota hecha; ARP/MAC, QoS y LSDB fuera de la V1; las 7 tablas Huawei se resuelven desde el texto de la MIB (`make profiles-check`); falta verificarlas con un equipo real.
| M11 · Perfiles de transporte | En pausa por decisión de alcance | Radio MINI-LINK TN, DDM y representación de enlace de transporte (ADR-044). | BER/SNR, ACM real, óptica coherente y protección; verificar tipo de enlace con evidencia RF por puerto vigente. | MIB y muestras anonimizadas de transporte; decidir familias de la primera entrega. |
| M12 · Neo4j de solo lectura | Parcial | Criterio de laboratorio cumplido. Fuente web, mapa de esquema, caminos y caché tolerante a caídas (`e2c95e3`, `231d160`, `e15c712`). | Verificar correspondencias, exactitud y coste en grafo real. | Cuenta de solo lectura, esquema, cardinalidad, índices y caminos de referencia. |
| M13 · Ruta IP/MPLS y TX con impacto | Parcial | Impacto de nodo y camino alternativo por puerto en LLDP local. El detalle separa actualización LLDP por SSH/Telnet y lectura SNMP de puertos en ambos extremos, verificado en laboratorio. OSPF dirigido con caminos alternativos e impacto por una adyacencia, más dependencias Neo4j por tramo, verificado con fixtures. | Verificar OSPF con datos reales, agregar soporte interárea y validar LSP, impacto de servicio combinado y redundancia. | Datos MPLS y grafo TX real con rutas conocidas; depende de M12. | **2026-11-25:** OSPF interárea y trazado de LSP hechos contra fixtures (ADR-082); BGP/VRF no construidos; ver `BLOQUEOS.md`.
| M14 · Migración Zabbix/PRTG | Parcial | Importadores offline con vista previa, conflictos y resultados por fila. | Activación equivalente de monitoreo y paridad con 100 hosts. | Exportaciones autorizadas y equivalencias de ítems, unidades y condiciones. | **2026-11-25:** lectura por API de Zabbix y PRTG, tablas `legacy_*`, equivalencia por OID y activación (ADR-082); falta la prueba con 100 hosts reales y la elección del origen; ver `BLOQUEOS.md`.
| M15 · Anomalías, RAG y agente | Local implementado y desplegado (dev y demo); agente con modelo real (Ollama `llama3.1:8b`) en ambos | Anomalías explicables, recuperación con citas y asistente operacional de solo lectura con herramientas cerradas, evidencia verificada, permisos, auditoría y vista en Chromium (ADR-079); agente con modelo sobre un servidor MCP de solo lectura, selector de motor, guard de afirmaciones contra la evidencia y hilos configurables (ADR-081); motor elegido desde la web (Ollama o API de Anthropic, clave cifrada, reglas si falla; adenda ADR-081, migración 0036, desplegado en dev y demo). | Evaluación con corpus y eventos reales (validación externa); herramienta de documentos en MCP; MPLS sin datos; API de Anthropic sin probar contra el servicio real; el módulo `ai` no está en el `ZTNMS_MODULES` de fábrica y no se probó dentro del bundle. Tag `v0.14.0`: instalación limpia y actualización desde `0.13.0-rc.2` certificadas (2026-11-25), sin certificar desde 0.12.0. | Corpus y eventos autorizados, backend y presupuesto. | **2026-11-25:** herramientas MCP de documentos, MIB y eventos, detectores adicionales de anomalías, resumen proactivo de inicio, `ai` en la lista de fábrica y motor configurable desde la web (ADR-081, adendas); falta validación con corpus real y probar la API de Anthropic en vivo.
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
2. **Validar transporte y Neo4j.** Obtener MIB, walks y puertos RF de
   referencia, más un grafo de solo lectura con caminos contrastables.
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
| M7b · Actualización histórica y rollback | Bloqueado por procedencia y clave originales del origen 0.12.0. | Marcel y custodio de respaldos identifican origen y facilitan un respaldo autorizado con la clave por el canal privado. Codex realiza actualización y rollback con la imagen anterior y el respaldo previo en un motor desechable. |
| M11 · RF, ACM, BER/SNR/MSE, óptica y protección | En pausa por decisión de alcance. Se conserva la cobertura existente. | Retomar únicamente por decisión explícita de Marcel. La lista de evidencia histórica queda en M11. |
| M12 · Neo4j autoritativo de solo lectura | Interfaz, consulta, caché y degradación verificadas en laboratorio. Esquema y coste reales bloqueados. | Dueño del grafo entrega versión, esquema, índices, cardinalidad y pares de sitios con caminos conocidos. Autoriza una cuenta de solo lectura y un presupuesto de consulta. |
| M13 · LLDP e impacto local | Alcance local verificable con puertos, observaciones por extremo y rutas alternativas. | Codex conserva la separación de las perspectivas. |
| M13 · OSPF, LDP/MPLS, BGP y servicio IP+TX | OSPF de área única implementado con dos caminos simulados y dependencias Neo4j por tramo. Quedan contraste real, interárea y el alcance de LDP/MPLS, BGP y servicios. | Operación IP aporta el par OSPF de referencia y el incidente de §M13. Después aporta FEC/LFIB, sesiones/VRF y un servicio con evidencia de reenvío. Transporte identifica a qué dependencias Neo4j corresponde. |
| M14 · Importadores y paridad | Vista previa y creación offline disponibles. Paridad de monitoreo y prueba de 100 hosts pendientes. | Marcel selecciona Zabbix o PRTG. Responsable del sistema origen aporta versión, exportación anonimizada con hosts, ítems, triggers e intervalos y las equivalencias que se deben mantener. |
| M15 · Anomalías, RAG y agente | Módulo opcional de solo lectura, anomalía explicable y citas de página verificados con datos sintéticos; agente con Ollama local (`llama3.1:8b`) verificado en dev y demo. Corpus operativo por decidir. | Marcel confirma si el Ollama local basta como backend y fija presupuesto si se usa otro. Dueños del corpus entregan MIB/runbooks/eventos permitidos y ejemplos de citas y anomalías reproducibles. |
| M16 · Caché, cadencia y dimensionamiento | Reutilización v2c verificada; v3 usa sesiones separadas. El plan de 1.000 destinos y el procedimiento de 24 h están en el benchmark. | Ventana anclada y GET numérico v2c verificados. Cuatro shards completaron 8.000/8.000 en dos corridas cortas con cupo total 16. Operación de Laboratorio debe reservar hardware y autorizar el ensayo sostenido, con evidencia de RSS, colas y capacidad. |
| M17 · Loop L2 | Implementación local y fixture UDP documentados en M17. | Operación de Red proporciona capturas autorizadas de control, incidente y recuperación para validar los mapeos propietarios por modelo y versión. |
| M18 · Afectación tecnológica | Estado de sitio por nodos medidos e impacto LLDP disponibles. Modelo de cobertura y vista pendientes. | Operación RAN aporta asociaciones nodo/sector/tecnología, geometría o referencia de cobertura y casos de solapamiento. Codex valida afectación parcial y total con ese contrato. |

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
con instalación offline limpia y restauración verificadas en ia-rag.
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
- **Por POP/sitio:** "Todos los nodos del POP ZM982 → activar CPU + RAM + interfaces + ópticas".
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
índices, y walk anonimizado de las tablas correspondientes. Para BER/SNR/MSE,
una lectura documentada de esa magnitud y el puerto asociado. Para ACM del
MINI-LINK, filas reales de `xfCarrierTerminationTable` que permitan comprobar
perfil actual, máximo seleccionado y capacidades. Para óptica coherente,
OptiX/RTN y protección de anillo, muestras del equipo con sus tablas de
sensores, inventario y estado. La protección requiere además una transición
identificada para verificar el evento y su recuperación.

**Evidencia para una eventual reanudación de M11.** Operación de Transporte (Marcel
coordina la entrega) debe identificar un enlace RF real conocido y
entregar el sitio, equipo y puerto/ifIndex de los extremos A y B. Para
cada extremo se requiere fabricante, modelo exacto, versión de software
y `sysObjectID`/`sysDescr`, más la referencia RF fechada del mismo enlace
(portadora, banda o frecuencia y potencia Tx/Rx cuando conste, con
unidades). Adjuntar la MIB autorizada y sus dependencias, y el walk
anonimizado autorizado de interfaz, radio y portadora, preservando los
índices. El enlace y los valores todavía no han sido identificados.
Para retomar, Codex correlaciona en un fixture offline el puerto, el
ifIndex y la fila RF vigente de cada extremo, contrasta unidades y
sentido, y ejecuta la regresión de clasificación con y sin evidencia.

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
  * "Si cae el enlace MW entre FS792 y ZM431, ¿qué PEs quedan sin conectividad?"
  * "¿Tiene FS792 ruta de backup de transporte?" (paths alternativos en Neo4j).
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

Dependencias: datos reales de equipos, inventario de servicios y acceso
autorizado a las fuentes de enrutamiento y transporte. El mapa base usa
recolectores vigentes. Los recolectores nuevos quedan pendientes.
Para el primer contraste OSPF, el catálogo actual aporta vecinos y
contadores de área. Falta un par de routers con router IDs e interfaces
conocidas, área y coste, y una captura autorizada de vecindades y siguiente
salto antes y después del mismo incidente o cambio. Con esa evidencia se
pueden comprobar dirección, ECMP y cambios de camino en el primer tramo.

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
reales (validación externa); OSPF solo sobre captura guardada sin pantalla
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
- **Validación en red real.** Pendiente. Operación de Red entrega señales
  y mapeos autorizados con modelo, versión y contexto de puerto, VLAN,
  MAC y vecindad cuando existan. El criterio operativo incluye un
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
- **Pendiente:** validar OID y varbinds Huawei reales con capturas autorizadas; reglas sobre traps v1/v3 (M7b);
  permisos por sitio (no existen).

## Pendientes transversales

**Estado al 2026-11-26:** `make test` completo pasa (1284 pasadas, 7 omitidas) y `make test-volume` pasa. El detalle, las causas
corregidas y lo no reproducido están en [ESTADO-HITOS.md](ESTADO-HITOS.md) («Salud de las pruebas»). La lista de excepciones medida el
2026-11-23 (fallos previos y cuelgues) queda superada; se conserva en la historia de git.
