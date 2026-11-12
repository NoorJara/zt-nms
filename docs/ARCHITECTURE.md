# Arquitectura — zt-nms

Versión 0.2 · 2026-11-11 · Estado: base aprobada; cambios pre-M1 aplicados (ADR-007 a ADR-013)

## 0. Principio rector: sin templates (ADR-024)
zt-nms **no tiene templates**. Funciona como LibreNMS/PRTG (el equipo se identifica y se descubre solo) con la
visión amplia de Zabbix (discovery de red, alertas, escala, flexibilidad). Tres piezas, con roles separados:
- **Perfiles** (`profiles/*.yaml`): describen **cómo entender** un equipo (cómo reconocerlo, qué tablas tiene
  sentido mirar y cómo interpretarlas). No dicen qué monitorear.
- **Catálogo**: muestra **lo que el equipo realmente tiene**, descubierto en vivo.
- **Políticas**: dicen solo **cómo y cuándo** recolectar (perfil de credencial, método CLI, etapas de
  discovery, frecuencia, modo del catálogo).
**Ninguna política ni configuración puede contener listas de OIDs o de métricas por tipo de equipo.** Un test
lo verifica (`tests/unit/test_zero_template.py`). Principio general: núcleo bien estructurado y todo lo demás
como módulos que se agregan de a poco, sin rehacer lo existente.

## 1. Objetivo y alcance

zt-nms monitorea redes de transporte multi-vendor **sin templates**: el operador agrega un nodo, el
sistema lo identifica (fingerprint), descubre lo que expone y presenta un catálogo de métricas para
elegir con un clic qué recolectar y cada cuánto.

**Dentro del alcance**
- Descubrimiento y polling **SNMP v2c y v3** dirigidos por vendor (Cisco, Huawei, Ericsson, Raisecom, genérico
  MIB-II), con perfiles de credencial reutilizables (ADR-019).
- Base de MIBs compilada propia (estándar + propietarias), sin `snmptranslate`.
- Polling programado, almacenamiento de series de tiempo, umbrales y alertas.
- Receptor de traps **v1 y v2c** con traducción de OIDs y vínculo al nodo.
- Topología automática (LLDP/CDP, vecindades OSPF/BGP/LDP, sesiones MPLS).
- Instalación offline en otro servidor, web con usuarios y roles (prioridad principal, ADR-008).
- Acceso CLI por nodo (SSH/Telnet) solo lectura, para datos que SNMP no da (§5.1).
- IA + RAG como parte del producto, activable por configuración (§6.6, M12).
- **Autosuficiencia:** zt-nms descubre y recolecta todo por sí mismo. Las bases externas (MySQL,
  PostgreSQL, SQLite, CSV/Excel) son solo respaldo o referencia opcional mediante conectores (§10, M11).

**Fuera del alcance (por ahora)**
- Gráficos estilo dashboard general (solo gráficos puntuales de condiciones específicas).
- Agentes en servidores, monitoreo web/apps, VMware, NetFlow.
- Configuración de equipos (zt-nms es **solo lectura** sobre la red).

**Supuestos de escala**
- Desarrollo: 30–50 nodos simulados. Diseño: hasta ~10.000 nodos con varios pollers.
- Servidor destino: modesto (8–16 vCPU, 16–32 GB RAM), posiblemente **sin internet** → instalación offline.

## 2. Vista general

```
                ┌───────────────────────── imagen zt-nms (un código, varios roles) ─────────────────────────┐
Operador ──HTTP─► api     FastAPI + UI (Jinja/HTMX)   alta de nodos, catálogo, estado, eventos, topología │
                │   │                                                                                     │
                │   ├─► discovery (en worker)  fingerprint → walks dirigidos → catálogo                    │
                │                                                                                         │
Equipos ◄─SNMP──┤ poller  scheduler async, GetBulk, rate-limit por nodo → muestras + estado               │
Equipos ──trap──► trapd   UDP 162 → decodifica con mibdb → eventos                                         │
                │ worker  alertas (umbrales), topología, discovery, ML/RAG (opcional), tareas periódicas  │
                └──────────────┬───────────────────────────────────────────────────────────────────────────┘
                               ▼
              PostgreSQL 16 + TimescaleDB + pgvector   (volumen de datos fuera de los contenedores)
```

Un **monolito modular**: un repositorio, una imagen Docker, un rol por contenedor (`ZTNMS_ROLE`).
Las funciones se empaquetan como **módulos** con manifiesto (§3.1), activados con `ZTNMS_MODULES`;
el núcleo nunca importa un módulo directamente.
Los módulos se comunican por la base de datos (tablas + `LISTEN/NOTIFY` de Postgres para avisos).
Sin colas externas (no Kafka/Redis/RabbitMQ) para mantener la instalación simple. Si en el futuro
hiciera falta, la interfaz `bus` (§6) permite cambiar la implementación.

## 3. Módulos del código

```
src/ztnms/
  core/        config (env), logging, db, crypto (Fernet), bus (LISTEN/NOTIFY), modules (cargador + contrato),
               workers (tareas del núcleo), auth (usuarios, roles, sesiones), inventory (sitios, nodos,
               credenciales), documents + doc_extract/doc_ocr/doc_index/doc_search (texto y búsqueda),
               audit (registro append-only), backups (estado de zt-backup)
  web/         aplicación FastAPI: login, layout, menú, /health; monta las rutas de los módulos activos
  modules/
    snmp/        adaptador de fuente SNMP v2c (pysnmp 7): get, getbulk, walk acotado, timeouts, presupuesto
    cli/         adaptador de fuente CLI (SSH/Telnet), solo lectura con lista permitida de comandos
    mibdb/       compilación pysmi→JSON, carga a BD, importación de MIBs de vendor, resolución OID↔nombre
    discovery/   fingerprint, walkers dirigidos por perfil, constructor de catálogo
    poller/      scheduler, ejecución por lotes, cálculo de tasas, escritura por lotes (COPY)
    trapd/       receptor UDP v1/v2c, decodificación, deduplicación, eventos
    alerting/    reglas de umbral por tipo de métrica, máquina de estados, histéresis, notificaciones
    topology/    recolectores de vecindad, construcción del grafo, versionado temporal
    validators/  validaciones declarativas (enlace, nodo, sitio, MPLS) con evidencia
    mcp/         (opcional) servidor MCP: expone el registro de herramientas de solo lectura (§9.2)
    ai/          (opcional) embeddings, RAG, agente de solo lectura (usa el mismo registro de herramientas)
    connectors/  conectores de datos externos de solo lectura (MySQL, PostgreSQL, SQLite, CSV/Excel)
profiles/      perfiles declarativos YAML por vendor/familia (datos, no código)
mibs/ietf/     MIBs estándar IETF/IANA incluidas (texto + SHA256SUMS; se compilan en el build de la imagen)
validations/   definiciones YAML de validaciones (datos, no código; §7.1)
```
Las migraciones viven en el paquete (`src/ztnms/migrations/`, rama Alembic `core`) para viajar en la imagen;
las de cada módulo en `modules/<nombre>/migrations/versions/` (rama `<nombre>`). `ztnms migrate` aplica `core`
y las ramas de los módulos activos; Alembic conoce las ramas de todos los módulos instalados para que un módulo
desactivado no rompa las migraciones.

Regla de dependencias: `core` no depende de nadie; `web` depende de `core`; un módulo depende de `core`
y solo de los módulos que declara en `depends_on`. La lógica de un módulo no importa `web`; solo sus rutas
usan los utilitarios de `web` (`render`, `deps`, `audit`). `ai` solo lee datos y
nunca es requisito de otro módulo.

### 3.1 Contrato de módulos (manifiesto)
Contrato simple, no un framework. Cada módulo es un paquete `ztnms.modules.<nombre>` con un archivo
`manifest.py` que expone una constante `MODULE` (dataclass `ModuleManifest` definida en `core/modules.py`):

| Campo | Contenido |
|---|---|
| `name`, `version`, `description` | identificación; `name` = nombre del paquete |
| `kind` | `feature` o `source_adapter` |
| `depends_on` | lista de módulos requeridos (el cargador valida que estén activos) |
| `router` | opcional: función que devuelve el `APIRouter` de páginas (HTMX); se monta en `/m/<nombre>` |
| `api_router` | opcional: función que devuelve el `APIRouter` REST; se monta en `/api/v1/<nombre>` |
| `templates` | opcional: carpeta de plantillas Jinja del módulo |
| `menu` | entradas de menú `(etiqueta, ruta, rol mínimo)` |
| `migrations` | opcional: carpeta de versiones Alembic del módulo (rama propia, `branch_label = nombre`) |
| `workers` | tareas de fondo `(nombre, rol de proceso: poller/trapd/worker, fábrica async)` |
| `permissions` | permisos que define el módulo y rol mínimo por defecto (`admin`/`operador`/`lectura`) |
| `settings` | opcional: clase pydantic con prefijo `ZTNMS_<NOMBRE>_` |
| `topology_layers` | opcional: capas que el módulo aporta al mapa de topología (§3.4) |
| `pipeline_stages` | opcional: etapas del pipeline de incorporación que aporta el módulo (§4.9; desde M4) |
| `tools` | opcional: herramientas **de solo lectura** que el módulo aporta al registro común que usan el servidor MCP y el agente de IA (§3.5; desde M7) |
| `post_migrate` | opcional: carga idempotente de datos semilla que corre `ztnms migrate` tras las migraciones (p. ej. `mibdb` carga las MIBs estándar incluidas solo si cambiaron) |

Funcionamiento:
- `ZTNMS_MODULES` (lista separada por comas) define los módulos activos. El cargador (`core/modules.py`)
  hace `importlib.import_module("ztnms.modules.<nombre>.manifest")`, valida dependencias y versiones, y
  falla al arrancar con un error claro si algo no cuadra. Nada fuera del cargador importa módulos.
- `web` monta routers, plantillas y menú solo de los módulos activos; cada proceso (`ZTNMS_ROLE`) arranca
  solo los `workers` de su rol.
- `zt-migrate` aplica las migraciones del núcleo y de los módulos activos. Desactivar un módulo **no**
  borra sus tablas ni datos; reactivarlo los recupera.
- Los permisos se resuelven por rol; un módulo no implementa autenticación propia. Los permisos de un
  módulo empiezan con `<nombre>.`; el núcleo define los suyos (`core.users.manage`, `core.documents.*`).
- Las plantillas de un módulo se referencian con su prefijo (`<nombre>/pagina.html`) y extienden `base.html`.
- Ejemplo de referencia: el módulo `about` (M1) usa páginas, API, plantillas, menú, permiso y rama de migraciones;
  `mibdb` (M3) además usa `workers` (rol `worker`), `post_migrate` y su propio `settings` (`ZTNMS_MIBDB_*`).
- Los workers reciben `WorkerContext` con `settings`, una fábrica de sesiones de BD (`db`) y el bus (`bus`).
  El núcleo también tiene tareas propias del rol `worker` (`core/workers.py`: extracción de documentos,
  retención de auditoría) que corren junto a las de los módulos.
- Toda ruta web que escribe (núcleo o módulo) registra la acción en la auditoría con `web.audit.audit_action`
  en la misma transacción; un test recorre todas las rutas de escritura y falla si alguna no lo hace (§12.1).

### 3.2 Adaptadores de fuente
Un módulo `kind = source_adapter` obtiene información de los equipos por un medio concreto: SNMP (M2),
CLI SSH/Telnet (M5) y, a futuro, NETCONF/gNMI o interfaces northbound de gestores de vendor.
Todos **alimentan el mismo modelo**: nodos, componentes, métricas (catálogo/muestras) y enlaces (§6), y
registran la fuente (`source`) de cada dato. Ningún otro módulo depende de cómo se obtuvo un dato.
Interfaz mínima (Protocol en `core`): `kind`, `capabilities` (identify, inventory, metrics, neighbors…),
`identify(node)` y `collect(node, request)` que devuelve observaciones normalizadas.

### 3.3 Documentos: almacenamiento, texto completo y RAG
Desde M1 el núcleo guarda documentos subidos por los usuarios (manuales, runbooks, procedimientos) en la
BD (tabla `document`, §6.7), con control de acceso por rol. Los **manuales de vendor son la fuente
principal del RAG** (ADR-020), por eso cada documento lleva metadatos de aplicabilidad:
`vendor`, `family`/`model`, `sw_version` (p. ej. VRP V800R022C00) y `doc_type`
(`configuration`/`alarms`/`troubleshooting`/`installation`/`product`/`runbook`/`other`), además de idioma
(`auto` = se detecta al extraer). Las sugerencias de vendor/familia/modelo/versión salen del inventario y
de los documentos existentes.

**Extracción de texto y búsqueda de texto completo (M3, ADR-027/028)**, página por página para citar
documento y página, sin IA:
- Formatos: PDF (pypdfium2; se guarda también la etiqueta impresa de la página, p. ej. «959»), Word `.docx`
  y OpenDocument `.odt` (biblioteca estándar, saltos de página del editor; se rechazan DTD/entidades XML),
  HTML (sin scripts/estilos), texto, y ayuda compilada **`.chm`** (7-Zip; un tema = una sección, en el orden
  del índice `.hhc` y con su ruta de títulos; se quita la navegación repetida). Texto/HTML sin páginas se
  cortan en secciones. `.hdx` pendiente de una muestra (ADR-028). Otros formatos se guardan sin texto.
- **OCR offline** con el binario Tesseract (eng+spa) de la imagen para páginas PDF sin capa de texto
  (render a 300 dpi con pypdfium2; una página que falla no detiene las demás).
- La extracción corre en el rol `worker` (`core/doc_index.py`), despertada por el bus (canal `documents`) y
  cada 60 s; estado por documento (pendiente/procesando/extraído/OCR/error/sin formato) y número de páginas.
  Los documentos de versiones anteriores se procesan solos tras actualizar.
- Búsqueda (`core/doc_search.py`): configuraciones `ztnms_english`/`ztnms_spanish`/`ztnms_simple` (= las de
  PostgreSQL + `unaccent`), columna generada `tsv` con índice GIN; la consulta (`websearch_to_tsquery`:
  palabras, "frases", `or`, `-exclusión`) se interpreta con la configuración del idioma de cada página. `<` y
  `>` se indexan como `‹ ›` para que los parámetros de CLI (`<interface-type>`) no se pierdan como etiquetas.
  Resultados: documento, página (y etiqueta impresa o tema), fragmentos resaltados (escapados) y enlace al
  PDF en `#page=N`.
- La búsqueda filtra por metadatos (vendor, familia, versión, tipo) y, desde la ficha de un nodo,
  propone los filtros de su fingerprint.

En M12 el módulo `ai` agrega **embeddings sobre esa misma base** (`doc_chunk` referencia la página de
`document_page`): búsqueda híbrida texto completo + vector, filtrada por el fingerprint del nodo
consultado, y respuestas que **citan documento y página**.

### 3.4 Capas (overlays) de topología
Punto de extensión del manifiesto, definido desde M1 aunque ningún módulo lo use todavía. Un módulo puede
aportar **capas** de datos sobre nodos y enlaces del mapa de topología: p. ej. el poller aporta potencias
ópticas y errores; los validadores aportan estado OK/ADV/FALLA.

Cada capa (`TopologyLayer`, dataclass en `core/modules.py`) declara:

| Campo | Contenido |
|---|---|
| `key`, `label` | identificador único (`<módulo>.<capa>`) y nombre visible |
| `applies_to` | `node`, `link` o ambos |
| `min_role` | rol mínimo para verla |
| `provider` | función async `(session, ids) -> {id: LayerValue}`; se llama solo con los ids visibles |
| `default_on` | si aparece activada al abrir el mapa |

`LayerValue` = `status` (`ok`/`warn`/`fail`/`unknown`), `badge` (texto corto sobre el elemento), `fields`
(pares etiqueta/valor para el panel de detalle; en enlaces, por extremo A/B) y `as_of` (timestamp del dato).

Reglas: la vista de topología pide a cada capa activa solo los elementos visibles; muestra únicamente las
capas de los módulos activos; sin capas funciona con lo básico (enlaces LLDP y nombres de interfaz). Una capa
que falla o tarda se omite con aviso, nunca rompe el mapa. El color del elemento sale de la capa de estado
elegida por el usuario (por defecto la de validadores, si está activa).

### 3.5 Registro de herramientas de solo lectura (ADR-030, desde M7)
Las capacidades que un cliente automático puede usar (servidor MCP §9.2 en M7; agente de IA §6.6 en M12) se
definen **una sola vez**, como herramientas que aporta cada módulo en el campo `tools` del manifiesto.
Cada herramienta (`Tool`, dataclass en `core/tools.py`) declara:

| Campo | Contenido |
|---|---|
| `name`, `description` | `<módulo>.<herramienta>` y texto para el cliente (en inglés) |
| `input_model`, `output_model` | modelos pydantic: el esquema JSON que ve el cliente sale de ahí; no hay argumentos libres |
| `permission`, `min_role` | permiso del módulo (`<módulo>.…`) y rol mínimo, resueltos igual que en la web |
| `cost` | `query` (lee la BD), `live_snmp` o `live_cli` (toca un equipo): define qué límites aplican |
| `handler` | función async `(ctx, input) -> output`; `ctx` trae usuario, sesión de BD de **solo lectura** y límites |

Reglas: **no existen herramientas de escritura** — el registro rechaza cualquier `cost` que no sea de lectura y
un test recorre todas las herramientas registradas; la sesión de BD del handler es `READ ONLY`. Lo que viene
de equipos, manuales y MIBs se devuelve marcado como **dato** (`source`, `untrusted: true`), nunca como
instrucción para el cliente. Herramientas iniciales (M7): `inventory.node_status`, `inventory.site_status`,
`validators.run`, `validators.get_run`, `topology.lldp_neighbors`, `topology.site_links`, `mibdb.resolve`,
`mibdb.search`, `documents.search`, `cli.list_commands`, `cli.run`. Solo se registran las de módulos activos.

## 4. Flujo zero-template

### 4.1 Alta de nodo y pista de vendor/modelo (ADR-025)
Entrada: IP, sitio, rol (PE, P, agregación, acceso, transporte), opcionalmente un **perfil de credencial
SNMP** propio (v2c o v3; herencia por política, §4.8) y opcionalmente una **pista** de vendor/modelo.
- Si el equipo responde, zt-nms **verifica** con `sysObjectID`/`sysDescr` (§4.2). Si lo detectado no coincide
  con la pista, **avisa la discrepancia** en el nodo y **usa lo detectado**.
- Si todavía no responde, usa la pista (perfil y familia "supuestos", marcados como no verificados) hasta poder
  verificar; el nodo queda `unreachable` con el motivo y se re-intenta según su política.
- El formulario ofrece **"Probar credenciales"** (GET de `sysObjectID.0`/`sysDescr.0` con el perfil efectivo,
  sin guardar) y el **método de acceso CLI** (`ssh`/`telnet`/`none`, heredable; §5.1).
Otras formas de entrada (masiva, escaneo de rangos, vecinos LLDP, conectores) se describen en §4.7.

### 4.2 Fingerprint (1–2 PDUs, módulo `discovery`)
1. `GET sysObjectID.0, sysDescr.0, sysName.0, sysUpTime.0` con el perfil de credencial efectivo.
2. Perfiles candidatos = los que cumplen su `match` (OID exacto/prefijo, regex de `sysDescr`). Si alguno
   necesita **sondas** (OIDs extra que distinguen sistemas, p. ej. Raisecom ROS vs. ROAP), se piden todas en
   **una** PDU adicional.
3. Gana el perfil más específico: prioridad → arcos del OID que coincidió (OID exacto > prefijo largo >
   enterprise) → cantidad de condiciones. Siempre existe el perfil `generic` (vendor por número IANA).
4. El perfil extrae con regex SO, **versión**, release (p. ej. VRP `8.200` / `V800R012C10SPC300`), modelo y
   plataforma, y elige la **familia** (primera que coincide; las escritas por convención sin grabación quedan
   marcadas `validated: false`).
5. Errores SNMP clasificados (timeout, usuario desconocido, autenticación, privacidad, nivel); el nodo guarda
   estado `ok`/`unreachable`/`auth_error`/`error` y el motivo. Un nodo inalcanzable se guarda igual.
El motor no conoce vendors: todo está en los YAML (`ZTNMS_PROFILES_DIR`, en la imagen `/opt/ztnms/profiles`).
Se relee en cada identificación: editar un perfil no requiere reiniciar.

### 4.3 Discovery: base genérica + lo propietario del perfil (ADR-025)
- **Base genérica siempre**: MIBs estándar que cualquier equipo puede exponer — SNMPv2-MIB (system),
  IF-MIB (ifTable/ifXTable), ENTITY-MIB, ENTITY-SENSOR-MIB, LLDP-MIB, y cuando existan BGP4-MIB, OSPF-MIB,
  MPLS-*-STD-MIB, PW-STD-MIB. **Ningún equipo queda sin monitoreo por falta de perfil.**
- El **perfil de vendor suma** lo propietario: CPU/memoria/temperatura, ópticas (DDM) y MPLS propietario,
  con su interpretación (índices, unidades, escalas, umbrales que reporta el transceptor).
- Sondeo de existencia: un `GETNEXT` sobre la raíz de cada tabla antes de recorrerla; si no existe, se salta.
- Walks con GetBulk (max-repetitions adaptativo), una consulta concurrente por nodo, **presupuesto** por nodo
  (máx. PDUs y segundos) y solo las columnas necesarias, nunca el árbol completo.
- Las etapas que corren (interfaces, protocolos, ópticas, MPLS, LLDP) las decide la política del nodo (§4.8).
- **Implementación (M4, ADR-031 D2/D3):** un solo motor declarativo (`modules/discovery/engine.py`) recorre
  primero la base genérica (`profiles/base/standard.yaml`: system, IF-MIB, ENTITY-MIB, ENTITY-SENSOR-MIB,
  HOST-RESOURCES, LLDP-MIB, BGP4-MIB, OSPF-MIB, MPLS-LDP/TE/L3VPN-STD-MIB, PW-STD-MIB) y luego la sección
  `discover` del perfil del nodo. Cada tabla declara entrada (OID numérico; el nombre de la MIB es etiqueta),
  columnas, clave/instancia (plantillas con `{a|b}`, `_index`, `_index.N`, `_index_str` y búsquedas publicadas por
  tablas anteriores como `@ifname` o `@entity`), filtros, componente y `readings` (métrica, tipo, unidad,
  categoría, recomendado o `recommended_when`, escala, valores inválidos y **umbrales que reporta el equipo**).
  Sondeo de existencia = GETBULK de 1 PDU con max-repetitions 1. Presupuesto PDUs/segundos/max-repetitions de
  la política; al agotarse el resultado queda «incompleto» con la tabla donde se detuvo. Un timeout en tres
  tablas corta el discovery. Las interfaces reciben banderas derivadas `up`, `physical`, `traffic` y
  `lldp_neighbor` para los filtros del catálogo.
- Persistencia (`store.py`): componentes por (tipo, clave) — un índice SNMP distinto es renumeración —, ítems
  por (métrica, instancia); lo que deja de verse se cierra (`valid_to` / `gone_at`) solo si su tabla se leyó
  completa en esta pasada. `make profiles-check` compara además los conteos por categoría de cada grabación
  (`discover:` en el caso de validación) y, con `--check-mib-names`, que la etiqueta MIB de cada tabla
  corresponda a su OID cuando la MIB está disponible localmente.
- Etapas del pipeline: **identificar → descubrir → catálogo** (la última activa según el modo).

### 4.4 Catálogo (ADR-025)
Lo encontrado se normaliza en ítems agrupados por **categoría con conteos**:

| Categoría | Contenido | Filtros |
|---|---|---|
| Base | CPU, memoria, temperatura, uptime, sensores | — |
| Interfaces | tráfico, errores, descartes, estado, velocidad | solo `up`, con tráfico, con vecino LLDP, físicas/subinterfaces |
| Ópticas | Tx/Rx DDM, temperatura/bias del transceptor, con los **umbrales que reporta el propio transceptor** | solo con DDM |
| MPLS | LDP (sesiones), LSP/túneles TE, pseudowires, BGP VPN (VRFs, peers VPNv4) | — |
| LLDP | vecinos por puerto | — |

Cada ítem trae: métrica, instancia (ej. `GE0/1/0`), cómo leerla (OID/tabla descubierta en ESTE equipo), tipo
(gauge/counter32/counter64/enum), unidad, intervalo sugerido y si es **recomendado** (lo indica el perfil para
su categoría y, a futuro, el uso real en la flota). En la web: **"Activar recomendados"**, selección por ítem y
por categoría, e **intervalo por categoría** (sobrescribible por ítem).
- **Implementación (M4):** página *Catálogo* del nodo (`/inventory/nodes/<id>/catalog`, permiso
  `core.catalog.manage` = operador): pestañas por categoría con total / recomendados / activos, ítems agrupados
  por instancia con el valor y los umbrales leídos en el discovery, filtros de interfaces (up, con tráfico, con
  vecino LLDP, físicas, subinterfaces); acciones sobre lo mostrado: guardar selección, activar recomendados,
  activar o desactivar la categoría, intervalo de la categoría o por ítem. Desactivar deja un
  `monitored_item` con `enabled=false`, así el modo automático nunca reactiva lo que el operador apagó. La
  lista de nodos muestra el estado de incorporación y cuántos ítems tiene cada catálogo.

### 4.5 Activación y modo del catálogo
Dos modos, elegidos por la política (§4.8):
- **Preguntar**: el operador elige en el catálogo; se crean `monitored_item` solo para lo marcado.
- **Activar recomendados automáticamente**: al terminar el discovery se crean los `monitored_item` de los ítems
  recomendados; el catálogo queda para excepciones (agregar o quitar).
El poller toma los ítems activos en su siguiente ciclo.

### 4.6 Re-discovery
Periódico (frecuencia por política; por defecto 24 h) y bajo demanda: detecta interfaces nuevas, desaparecidas
o renumeradas (un cambio de `ifIndex` se resuelve por `ifName` + `ifAlias`). En modo automático, lo nuevo
recomendado se activa solo; lo desaparecido se marca, no se borra (historia).

### 4.7 Incorporación de nodos: fuentes de candidatos (ADR-026)
Todas las fuentes producen **candidatos** que entran al **mismo pipeline** (§4.9):
- **Alta manual** (§4.1).
- **Alta masiva**: pegar una lista o subir un CSV (`ip, nombre, sitio, rol, vendor/modelo (pista),
  perfil`); **vista previa** con validación y **detección de duplicados** (IP ya existente o repetida) antes de
  confirmar.
- **Escaneo de rangos** (estilo *network discovery* de Zabbix): rangos IP definidos por el admin; ping + GET
  SNMP de `sysObjectID`/`sysDescr` probando los perfiles de credencial indicados para el rango; ejecución
  programada con **límite de velocidad** (pps y concurrencia); **reglas de acción**: agregar automáticamente
  (p. ej. vendor + rango → sitio, rol y política) o dejar como **sugerencia** para aprobar. En desarrollo solo
  contra rangos del laboratorio (regla de red de CLAUDE.md).
- **Vecinos LLDP desconocidos** (§6.5, `node_suggestion`).
- **Conectores externos** (§10): lo importado entra como candidato "no verificado".
Tabla `node_candidate` (fuente, IP, datos propuestos, estado pendiente/aprobado/rechazado/agregado, regla que lo
generó, decidido por). `node_suggestion` de §6.5 es un caso de candidato.
- **Implementación (M4, `core/candidates.py`):** *Alta masiva* (`/m/discovery/bulk`): lista pegada o CSV (hasta
  5000 líneas, 2 MB; encabezado opcional con alias; separador coma, punto y coma o tabulador). La vista previa
  crea solo candidatos (`pending` / `invalid` con motivo / `duplicate`: IP ya existente o repetida en la lista);
  confirmar crea los nodos válidos (y los sitios que falten, si se pidió), encola su pipeline y deja cada
  candidato `added` con su nodo; descartar los deja `rejected`. Todo auditado.

### 4.8 Políticas (ADR-026)
Heredables **global → sitio → rol → nodo** (gana la más específica, campo por campo). Una política define
**solo cómo y cuándo**, nunca qué OIDs o métricas:
- perfil de credencial SNMP y método CLI (`ssh`/`telnet`/`none`, puerto);
- **etapas de discovery** que corren: identificar, interfaces, protocolos (BGP/OSPF), ópticas, MPLS, LLDP;
- frecuencia de re-discovery y de refresco de topología;
- **modo del catálogo**: preguntar / activar recomendados automáticamente; intervalo por categoría.
Tabla `policy` (alcance global/sitio/rol/nodo, campos JSONB validados por un esquema que **no admite** listas
de OIDs ni de métricas) y vista de la política efectiva de cada nodo con el origen de cada valor.
- **Implementación (M4, `core/policy.py`):** `PolicySettings` (pydantic, `extra=forbid`, solo escalares) con
  partes de discovery (`discover_base/interfaces/optics/protocols/mpls/lldp`), `rediscovery_hours` (0 = solo
  bajo demanda), `topology_refresh_hours`, `catalog_mode` (`ask`/`auto`), `interval_<categoría>_s` y el
  **presupuesto** (`discovery_max_pdus`, `discovery_max_seconds`, `discovery_parallel`, `snmp_max_repetitions`,
  `snmp_timeout_s`, `snmp_retries`). Los cuatro primeros del presupuesto **solo se pueden bajar**: los techos
  son `ZTNMS_DISCOVERY_MAX_PDUS/SECONDS/PARALLEL/REPETITIONS` (ADR-031 D4). `discovery_parallel` limita los
  nodos descubiertos a la vez entre los que comparten el alcance que fijó el valor.
- Perfil SNMP y método/puerto CLI conservan su lugar (columnas de `node` y `site`, perfil por defecto); una
  política de **rol** también puede fijarlos. Cadena del perfil SNMP: nodo → rol → sitio → por defecto.
- Web: *Políticas* (admin), edición por alcance y "Política efectiva" en la ficha del nodo; todo auditado.

### 4.9 Pipeline de incorporación (ADR-026)
Al entrar un nodo por cualquier fuente pasa, en el rol `worker`, **solo por las etapas que indica su política**:
`identificar → descubrir (interfaces/protocolos/ópticas/MPLS) → catálogo (y activación según modo) → LLDP →
topología → validación inicial`.
- **Cada etapa la aporta un módulo** mediante el contrato de módulos (`pipeline_stages` en el manifiesto:
  nombre, orden, dependencias, función async idempotente). El pipeline crece con los hitos sin rehacerse:
  M2 aporta *identificar*, M4 *descubrir* y *catálogo*, M5 *LLDP* y *topología*, M6 *validación inicial*.
- Estado por nodo y etapa (`node_stage`: pendiente / en curso / ok / falló con motivo / omitida por política,
  hora, duración, intentos); la web lo muestra por nodo y permite **reintentar** una etapa o todo.
- Una etapa que falla no bloquea las independientes; las dependientes quedan "pendiente (bloqueada por X)".
- **Implementación (M4, `core/pipeline.py`):** `node_stage` es estado y cola a la vez; el alta, la
  re-identificación, el reintento y el re-discovery solo encolan (`pending` + aviso por el bus, canal
  `pipeline`); la tarea `pipeline` del rol `worker` reclama cada etapa con un `UPDATE … WHERE status='pending'`
  atómico, la corre con tiempo máximo (presupuesto + 60 s) y guarda estado, motivo, intentos, duración y un
  resumen. Etapas apagadas por la política quedan `skipped` («omitida por política»); las que dependen de una
  fallida, `blocked`. Al arrancar, las `running` interrumpidas vuelven a `pending`. Concurrencia: techo
  `ZTNMS_DISCOVERY_MAX_PARALLEL` y `discovery_parallel` de la política entre los nodos del alcance que lo fijó.
  Re-discovery: cada 10 min se encolan los nodos cuyo `rediscovery_hours` venció. Se asume **un** contenedor
  `zt-worker` (la reclamación atómica evita dobles ejecuciones, no reparte carga).
- El alta individual es asíncrona: la ficha del nodo muestra «Incorporación» con refresco HTMX mientras haya
  etapas en curso, y botones de reintento por etapa o completo (auditados).

## 5. Perfiles de vendor (reemplazan a los templates)
Un perfil **no** es un template: no dice qué monitorear, dice **cómo entender** al equipo. Archivo YAML por
vendor/sistema en `profiles/`, versionado en git, sin código. **Agregar un vendor o modelo = un YAML + una
grabación de prueba**; un test lo demuestra con un vendor ficticio y `make profiles-check` valida todos.
Parte de identificación (M2; la parte de discovery de tablas llega en M4):

```yaml
id: huawei-vrp
vendor: Huawei
os: VRP
priority: 50
match:                                  # todas las claves presentes deben cumplirse
  sys_object_id_prefix: ["1.3.6.1.4.1.2011"]
  sys_descr_regex: ["Versatile Routing Platform", "\\bVRP\\b"]
probes: {}                              # OIDs extra opcionales: {nombre: oid}
extract:                                # grupos con nombre: os_version, os_release, model, platform
  - {from: sys_descr, regex: "Version (?P<os_version>\\d+\\.\\d+)\\s*\\((?P<model>[^()]*?)\\s+(?P<os_release>V\\d{3}R\\d{3}\\w*)\\)"}
families:                               # la primera que coincide
  - id: ne8000
    label: NetEngine 8000
    match: {any: [{sys_descr_regex: ["NetEngine 8000"]}, {sys_object_id_prefix: ["1.3.6.1.4.1.2011.2.360"]}]}
  - {id: atn, label: ATN (acceso), validated: false, match: {sys_descr_regex: ["\\bATN\\s?\\d{3}"]}}
models: {}                              # sysObjectID exacto -> modelo (respaldo)
validation:                             # casos de prueba: grabación + valores esperados
  - recording: librenms/vrp_ne8000-m8.snmprec
    expect: {family: ne8000, model: NetEngine 8000 M8, os_version: "8.200"}
```
`match` admite `sys_object_id`, `sys_object_id_prefix`, `sys_descr_regex`, `sys_descr_not_regex`,
`probe_exists`, `probe_missing` y `any` (lista de alternativas). El esquema es estricto: un error indica archivo
y campo. Perfiles de M2: `huawei-vrp` (familias NE8000, NE40E/CX600, NE05E/NE08E, ATN, CX, S, CE, AR),
`cisco-iosxe`/`ios`/`iosxr`, `raisecom-ros`/`raisecom-legacy`, `ericsson-ipos`, `ericsson-minilink-tn`,
`net-snmp-linux` y `generic`. La parte `discover` (tablas a recorrer) se agrega a estos mismos archivos en M4.

### 5.1 Acceso CLI (SSH/Telnet), solo lectura
Algunos datos no salen por SNMP o salen mal (inicialmente vecinos LLDP/CDP; después otros
`show`/`display` que se definan). El adaptador de fuente `cli` (§3.2) los obtiene por CLI:
- **Método por nodo:** `ssh` (puerto 22 por defecto), `telnet` (23) o `none`. Herencia:
  nodo → sitio → global (`app_setting cli.default_method`, `cli.default_port_ssh`, `cli.default_port_telnet`).
- **Credenciales CLI:** usuario, contraseña y, si aplica, contraseña de `enable`, cifradas con Fernet igual
  que las comunidades (`cli_credential`), con el mismo esquema de herencia. Nunca en logs.
- **Solo lectura con lista permitida:** cada perfil declara los comandos permitidos para su familia
  (solo `show`/`display` y equivalentes). El adaptador rechaza cualquier comando fuera de la lista, nunca
  entra a modo configuración y no expone una consola libre. `enable` solo si el perfil lo exige para un
  comando de lectura.
  ```yaml
  cli:
    prompt_regex: '<[\w.-]+>|\[[\w.-]+\]'
    session_setup: ["screen-length 0 temporary"]   # solo para quitar paginación; nunca entra a config
    allowed:                                       # clave -> comando de lectura, parser y parámetros tipados
      lldp_neighbors:   {command: "display lldp neighbor", parser: huawei_vrp.lldp_neighbor}
      mpls_ldp_session: {command: "display mpls ldp session", parser: huawei_vrp.mpls_ldp_session}
      mpls_l2vc:        {command: "display mpls l2vc", parser: huawei_vrp.mpls_l2vc}
      bfd_sessions:     {command: "display bfd session all", parser: huawei_vrp.bfd_session}
      interface_brief:  {command: "display interface brief", parser: huawei_vrp.interface_brief}
      transceiver:      {command: "display transceiver interface {ifname} verbose",
                         parser: huawei_vrp.transceiver_verbose, params: {ifname: interface}}
  ```
- **Clave, parser y parámetros (ADR-029):** quien pide un comando (validador, herramienta MCP) nombra la
  **clave**, nunca el texto. Los parámetros tienen tipo (`interface` = un nombre de interfaz del inventario de
  ESE nodo; `vrf`, `peer_ip`… igual) y se validan antes de armar el comando: no hay texto libre ni
  caracteres de control/separadores. El esquema del perfil exige que cada comando empiece por un verbo de
  lectura de la familia (`display`/`show`) y que `session_setup` solo contenga comandos de paginación
  conocidos (`screen-length 0 temporary`, `terminal length 0`). Cada lote de comandos pasa por la misma
  función de verificación justo antes de enviarse.
- **Límites:** timeout por comando, reintentos y sesiones concurrentes por nodo (defecto 1) y globales
  (`ZTNMS_CLI_*`).
- **Telnet** viaja en texto plano: la UI lo permite pero muestra una advertencia en el nodo.
- Librería (Netmiko vs Scrapli) se decide con un ADR en M5, probando contra el laboratorio.
- Las salidas se interpretan con **parsers** propios por vendor/familia (`modules/cli/parsers/`, funciones
  puras texto → registros pydantic con el mismo esquema que produce el colector SNMP del mismo dato). Pruebas:
  fixtures **sintéticos** versionados en `tests/fixtures/cli/` (escritos para el formato, sin datos reales) y
  **salidas reales anonimizadas** fuera de git (`lab/cli-samples/real/` + `cases.yaml`, como los walks; sin
  ellas el test queda *skipped*). Un parser ante una salida que no reconoce devuelve error de parseo con la
  línea, nunca datos inventados.
- **Muestras reales:** `tools/collect_cli.py` (lista cerrada de comandos de lectura por vendor, Python estándar)
  y `tools/anonymize_cli.py` (mismo `mapping.json` que `anonymize_walk.py`, verificación de fugas) — LAB.md.

## 6. Modelo de datos (PostgreSQL)

Principios para que la IA/ML pueda alimentarse del histórico:
- **Eventos append-only**: nunca se actualizan ni se borran (salvo retención).
- **Topología y configuración versionadas** con `valid_from/valid_to`.
- **IDs estables** entre métricas, eventos y nodos.
- **Etiquetas humanas** (ack, causa raíz, falso positivo) como datos de primera clase.

### 6.1 Inventario y catálogo
| Tabla | Campos clave |
|---|---|
| `site` | id, name, region, lat, lon, snmp_credential_id (NULL = heredar el perfil por defecto), cli_method, cli_port, cli_credential_id (NULL = heredar global), attrs JSONB |
| `node` | id, origin (discovered/imported), verification (confirmed/unverified/conflict), site_id, mgmt_ip, sys_name, sys_object_id, vendor, model, family, os, os_version, role, profile_id, snmp_credential_id (NULL = heredar del sitio / por defecto), cli_method (ssh/telnet/none, NULL = heredar), cli_port, cli_credential_id (NULL = heredar), status, created_at, last_discovery_at, attrs JSONB |
| `snmp_credential` | Perfil reutilizable. id, name, version (`v2c`/`v3`), v3: username, security_level (`noAuthNoPriv`/`authNoPriv`/`authPriv`), auth_protocol (`SHA`/`SHA-224`/`SHA-256`/`SHA-384`/`SHA-512`), priv_protocol (`AES-128`/`AES-192`/`AES-256` = Blumenthal; `AES-192-C`/`AES-256-C` = Reeder "Cisco"), context_name (opcional); secret_enc (bytea, Fernet: comunidad en v2c; claves auth/priv en v3), use_for_traps (bool), created_at, updated_at |
| `cli_credential` | id, name, username, secret_enc (bytea, Fernet: contraseña y contraseña de enable), created_at |
| `app_setting` | key (PK), value JSONB, updated_by, updated_at — valores operativos editables por el admin (p. ej. `snmp.default_credential_id`) |
| `node_component` | id, node_id, kind (interface/optic/cpu/sensor/lsp/pw/bgp_peer…), key (ej. ifName), index (OID index actual), name, attrs JSONB, valid_from, valid_to |
| `catalog_item` | id, node_id, component_id, metric_key, oid, value_type, unit, category, recommended, suggested_interval_s, discovered_at, attrs JSONB |
| `monitored_item` | id, catalog_item_id, interval_s, enabled, created_by, created_at, thresholds_override JSONB |

### 6.2 MIBs
| Tabla | Campos clave |
|---|---|
| `mib_module` | id, name (único), origin (builtin = IETF incluidas / imported = de la instalación), status (compiled/partial), missing JSONB, source_sha256, last_updated, organization, objects, compiled_at |
| `mib_object` | id, module_id, name, oid (NULL en convenciones textuales), kind, nodetype (scalar/table/row/column), syntax_type, syntax_module, base_type, access, units, status, display_hint, enum_values JSONB, index_cols JSONB, augments, description |
| `mib_notification` | id, module_id, name, oid, objects JSONB, description |
| `mib_source` | id, module_name (único), filename, sha256, content (texto de la MIB importada), import_id, status (pending/compiled/partial/failed/missing), error, missing JSONB |
| `mib_import` | id, kind (files/zip/folder), label, payload (ZIP, se borra al terminar), requested_by, status, summary JSONB (conteos, problemas, archivos ignorados, duplicados), error |

Resolución en memoria por proceso (`modules/mibdb/resolver.py`) por **prefijo más largo** (instancias),
recargada cuando cambia `app_setting['mibdb.generation']`. Si dos módulos definen el mismo OID gana el SMIv2
con `LAST-UPDATED` más reciente (IF-MIB sobre RFC1213-MIB). Las fuentes se identifican por la cabecera
`DEFINITIONS ::= BEGIN` (no por el nombre de archivo), las definiciones repetidas dentro de un módulo se
renombran y se informan (HUAWEI-MIB), y pysmi corre con `ignoreErrors` y `genTexts`.

### 6.3 Series de tiempo (TimescaleDB)
| Tabla | Campos clave |
|---|---|
| `sample` (hypertable) | time, item_id, value DOUBLE — compresión a partir de 7 días |
| `sample_status` (hypertable) | time, item_id, value_text — para enums/estados que cambian poco (solo se escribe al cambiar) |
| `sample_1h` (continuous aggregate) | bucket, item_id, avg, min, max, p95 |

Contadores: el poller guarda la **tasa** (por segundo) con manejo de wrap 32/64 bits y reinicio
(`sysUpTime` menor al anterior = descartar muestra). Retención configurable (por defecto: crudo 30 días,
1 h por 1 año).

### 6.4 Eventos, alertas y etiquetas
| Tabla | Campos clave |
|---|---|
| `event` (hypertable, append-only) | time, id, node_id, component_id, source (trap/poll/threshold/system), severity, type, oid, message, payload JSONB, dedup_key |
| `alert` | id, rule_id, item_id/node_id, state (ok/warning/critical/unknown), opened_at, closed_at, last_event_id |
| `alert_rule` | id, metric_key/category, condition, warning, critical, hysteresis, for_s, scope JSONB |
| `label` | id, target_type (event/alert), target_id, kind (ack/root_cause/false_positive/note), value, author, created_at |

Las reglas de alerta se definen **por tipo de métrica**, no por equipo (ej. "CPU > 85% por 5 min"),
con excepciones por nodo en `thresholds_override`.

### 6.5 Topología
| Tabla | Campos clave |
|---|---|
| `link` | id, origin (discovered/imported), verification (confirmed/unverified/conflict), a_node_id, a_component_id, b_node_id, b_component_id, kind (physical/lldp/cdp/ospf/bgp/ldp/pw), source (fuente ganadora), confidence, last_seen_at, needs_review (bool), attrs JSONB, valid_from, valid_to |
| `link_observation` | id, link_id, source (lldp_snmp/cdp_snmp/cli/imported), seen_at, local_port, remote_chassis_id, remote_port_id, remote_sys_name, remote_mgmt_ip, raw JSONB |
| `node_suggestion` | id, mgmt_ip, sys_name, chassis_id, seen_from_node_id, seen_from_port, source, first_seen_at, last_seen_at, status (pending/added/ignored), decided_by |

El grafo se arma en memoria (networkx) desde los `link` vigentes. Consultas de impacto
("si cae X, ¿qué sitios quedan aislados?") se hacen en Python. Apache AGE queda como opción futura (ADR).

**Topología física por LLDP (prioridad alta, M5).**
- Fuente principal: LLDP-MIB por SNMP (`lldpRemTable`, `lldpLocPortTable`, `lldpRemManAddrTable`);
  CDP (`cdpCacheTable`) como complemento en equipos Cisco.
- Fuente alternativa: CLI (SSH/Telnet según el nodo, §5.1), p. ej. `display lldp neighbor` /
  `show lldp neighbors detail`, para equipos donde LLDP-MIB falta o viene incompleta.
- Fuente importada (opcional, M11): base LLDP existente del usuario vía conectores (módulo `connectors`, §10).
- **Precedencia por enlace:** LLDP por SNMP > CLI > importado. Cada fuente deja una `link_observation`
  con su hora; el `link` guarda la fuente ganadora y `last_seen_at`. Si dos fuentes vigentes discrepan
  (otro vecino u otro puerto), el enlace se marca `needs_review` y se muestra para revisión; no se decide solo.
- **Vecinos desconocidos:** un vecino LLDP/CDP cuya IP de gestión o chassis no corresponde a un nodo genera
  una **sugerencia de alta** (`node_suggestion`) que el operador acepta (crea el nodo) o ignora.
- **Refresco:** cada 12 h por defecto (`ZTNMS_TOPOLOGY_LLDP_REFRESH_H`) y bajo demanda por nodo; el trap
  `lldpRemTablesChange` dispara una recolección anticipada del nodo (con antirrebote).
- Un enlace que deja de verse no se borra: se cierra su `valid_to` (historia para IA y auditoría).

### 6.6 IA + RAG (módulo `ai`, activable, M12)
| Tabla | Campos clave |
|---|---|
| `doc_chunk` | id, source (mib/document/event/alert/inventory/topology), ref (id de origen; para documentos, `document_page.id`), text, metadata JSONB (node_id, site_id, time, severity, labels…), embedding VECTOR(n), embed_model, created_at |
| `ai_query_log` | id, user_id, question, answer, sources JSONB (referencias citadas), backend, model, created_at |

- **Fuente principal: manuales de vendor** (§3.3), filtrados por los metadatos que coinciden con el
  fingerprint del nodo consultado (vendor, familia/modelo, versión de software, tipo de documento); cada
  respuesta cita documento y página.
- Otras fuentes del RAG: MIBs, eventos y alertas **con sus etiquetas** (ack, causa raíz, falso positivo),
  inventario y topología, y documentos subidos (§6.7).
- Búsqueda **híbrida**: texto completo de PostgreSQL (la base de §3.3) + similitud pgvector, **combinada con filtros SQL** sobre `metadata` (nodo, sitio, rango de tiempo,
  severidad, tipo de fuente).
- Backend de embeddings y LLM configurable (`ZTNMS_AI_BACKEND`): GPU local, Ollama externo o API.
  Nunca se usa el contenedor `ollama-general` de la VM de desarrollo salvo configuración explícita del usuario.
- Agente con herramientas **de solo lectura** del **registro común** (§3.5, el mismo que expone el servidor
  MCP: consultas SQL acotadas y parametrizadas, estado de nodo, topología, búsqueda de documentos,
  **validadores** §7.1, CLI en vivo de la lista permitida) que **cita sus fuentes** en cada respuesta.
  Para diagnosticar usa los validadores y explica su resultado; nunca inventa chequeos propios.
- Fuente adicional del RAG: historial de validaciones (`validation_run`/`validation_result`).
- Con `ZTNMS_AI_ENABLED=false` el módulo no se carga y todo lo demás funciona igual.

### 6.7 Núcleo: documentos y módulos
| Tabla | Campos clave |
|---|---|
| `document` | id, title, filename, content_type, size_bytes, sha256 (único), content (bytea), tags JSONB, uploaded_by, uploaded_at, **vendor, family, model, sw_version, doc_type, language** (aplicabilidad, ADR-020), extract_status (pending/processing/done/ocr/error/unsupported), extract_error, pages, ocr_pages, extracted_at, indexed_at (NULL hasta que `ai` lo procese) |
| `document_page` | id, document_id, page_no, label (etiqueta impresa del PDF), title (tema de un `.chm`), text, ocr (bool), ts_config (regconfig del idioma), tsv (`tsvector` generado, índice GIN) — texto por página para búsqueda y citas |
| `audit_log` | id, at, user_id, username, ip, action, object_type, object_id, summary, before/after JSONB — append-only (trigger), §12.1 |
| `backup_run` | id, kind (scheduled/manual), status (requested/running/ok/error/pruned), scheduled_for (único), requested_by, requested_at, started_at, finished_at, filename, size_bytes, error |
| `module_state` | name (PK), version, enabled_at, last_seen_at — qué módulos estuvieron activos y con qué versión |
| `app_user` | id, username (único), password_hash (argon2id), role (admin/operador/lectura), active, must_change_password, created_at, last_login_at |
| `user_session` | id, token_hash (sha256 del token de la cookie), user_id, created_at, expires_at, last_seen_at, ip, user_agent |
| `api_token` | id, user_id, name, prefix (visible), token_hash (sha256), created_at, expires_at, last_used_at, last_ip, revoked_at — para MCP y la API REST; el rol es el del usuario (M7, ADR-030) |

Tamaño máximo por documento configurable (`ZTNMS_DOCS_MAX_MB`, por defecto 200: un manual de vendor puede
superar 90 MB; hasta 20 000 páginas). Tipos permitidos: PDF, texto, Markdown, HTML, Office/OpenDocument y
`.chm`. Los documentos viajan en el respaldo de la BD.

### 6.8 Validaciones (módulo `validators`)
| Tabla | Campos clave |
|---|---|
| `validation_run` | id, definition_id, definition_version, scope_type (link/node/site/mpls), scope_id, mode (stored/live), requested_by (user_id / api / ai), started_at, finished_at, status (ok/warn/fail/no_data/error), counts JSONB |
| `validation_result` | id, run_id, check_id, target (nodo/interfaz/extremo A-B), status, value JSONB, threshold JSONB, source (snmp/cli/stored), observed_at, message |

Append-only, como los eventos: una validación nueva no reemplaza a la anterior (permite antes/después).

## 7. Poller y validadores

- Scheduler async: agrupa `monitored_item` por (nodo, intervalo) → un "job" por nodo e intervalo.
- Un job hace **un GetBulk/GET por lote de OIDs** (máx. 20–40 varbinds por PDU, configurable).
- Límites: `ZTNMS_POLLER_MAX_INFLIGHT` (global, defecto 500), 1–2 consultas simultáneas por nodo,
  timeout + reintentos con backoff, nodo marcado `unreachable` tras N fallos (deja de saturar).
- Distribución en el tiempo (jitter) para no disparar todo al segundo 0.
- Escritura por lotes con `COPY` cada 1–2 s.
- Escalado horizontal: varios contenedores `poller` con particionado por `node_id % N` (`ZTNMS_POLLER_SHARD`).
- Métricas propias del poller (lag, tiempo por job, timeouts) guardadas como un nodo interno `zt-nms`.
- Aporta la capa de topología de potencias ópticas y errores (§3.4).

### 7.1 Validadores (módulo `validators`, M6)
El operador (o la IA) pide "valida el sitio X", "valida MPLS del nodo Y" o "valida el enlace de la
interfaz Z"; el sistema reúne datos, evalúa reglas y entrega un diagnóstico con evidencia.
- **Determinísticos:** reglas fijas y verificables. Funcionan desde la web y la API con la IA apagada.
- **Declarativos en YAML** (`validations/*.yaml`, datos versionados como los perfiles): alcance + datos a
  reunir + reglas. Agregar una validación no toca el núcleo. Las reglas son expresiones de un mini-lenguaje
  seguro (comparaciones, aritmética, `between`, `any`/`all`, acceso a campos por extremo `a.`/`b.`) evaluado
  sin `eval()`; los chequeos que no caben en una expresión referencian funciones registradas por nombre en
  el módulo.
  ```yaml
  id: link-p2p
  scope: link
  collect: [lldp_neighbor, oper_admin, speed_duplex, optics, errors]
  params: {max_loss_db: 6.0}
  checks:
    - id: lldp_coherent
      rule: "a.lldp_neighbor_node == b.node and b.lldp_neighbor_node == a.node"
    - id: rx_power
      per_end: true
      warn: "not rx_dbm between (thr.rx_low_warn, thr.rx_high_warn)"
      fail: "not rx_dbm between (thr.rx_low_alarm, thr.rx_high_alarm)"
    - id: loss_a_to_b
      fail: "a.tx_dbm - b.rx_dbm > params.max_loss_db"
  ```
- **Validaciones iniciales:**
  - *Enlace P2P:* vecino LLDP coherente; Tx de A vs Rx de B y viceversa y pérdida por sentido; umbrales DOM
    que reporta el transceptor (si no hay, umbrales configurables por tipo de óptica, `validations/optics.yaml`
    con sobrescritura del admin); oper/admin de ambos extremos; errores/CRC; coherencia velocidad/dúplex.
  - *Nodo:* alcanzable, uptime (detecta reinicios), CPU, memoria, temperatura, interfaces críticas,
    ópticas fuera de rango.
  - *Sitio:* todos los nodos del sitio + sus uplinks validados como P2P.
  - *MPLS:* vecinos LDP, sesiones BGP VPNv4/VPN, BFD, pseudowires/LSP, interfaces MPLS con vecino LLDP coherente.
- **Datos SNMP + CLI (ADR-029):** cada dato (`fact`) que una validación reúne declara su fuente SNMP y, por
  vendor/familia, el comando CLI (clave de la lista permitida del perfil, §5.1) y el parser:
  ```yaml
  collect:
    ldp_sessions:
      snmp: mpls_ldp_session            # colector SNMP registrado (MPLS-LDP-STD-MIB o la tabla del perfil)
      cli:
        huawei-vrp:   {command: mpls_ldp_session, parser: huawei_vrp.mpls_ldp_session}
        cisco-iosxr:  {command: mpls_ldp_neighbor, parser: cisco_iosxr.mpls_ldp_neighbor}
  ```
  **Regla: lo que SNMP entrega bien se lee por SNMP; CLI solo para lo que SNMP no da o da mal.** Orden: SNMP si
  el nodo expone el dato (según su discovery) → CLI si no lo expone, o si su perfil marca ese dato como poco
  confiable por SNMP (`snmp_unreliable: {ldp_sessions: "<motivo>"}`, con un caso de prueba que lo demuestre)
  → `SIN DATOS`. El selector de familia es `perfil` o `perfil/familia` (gana el más específico). Al cargar,
  se verifica que cada `command` exista en la lista permitida de esa familia y que el parser esté registrado;
  si no, la validación no carga (error con archivo y campo). Las validaciones no contienen OIDs ni texto de
  comandos, solo claves (test de ADR-024 extendido). La evidencia registra la fuente (`snmp`/`cli`/`stored`)
  y, para CLI, la clave del comando.
- **Fuente de datos:** por defecto lo último almacenado; **modo en vivo** opcional (SNMP v2c/v3 o CLI según la
  regla anterior), solo lectura, con los límites de concurrencia de cada adaptador. Antes de que exista el poller (M8),
  las métricas se obtienen en vivo.
- **Resultado:** cada chequeo = `OK` / `ADVERTENCIA` / `FALLA` (o `SIN DATOS`) + evidencia (valor, umbral,
  fuente, timestamp). Historial en `validation_run`/`validation_result` (§6.8) para comparar antes/después
  y alimentar al RAG.
- **Interfaz:** botón "Validar" en las vistas de nodo, sitio y enlace; `POST /api/v1/validators/runs`;
  reporte exportable (HTML imprimible, JSON y CSV).
- Aporta la **capa de estado** a la topología (§3.4).

## 8. Receptor de traps

- UDP 162 (en el laboratorio 1162). Acepta **SNMPv1 y v2c** (algunos equipos envían v1); los traps v1 se
  normalizan al formato v2c (RFC 3584: `snmpTrapOID` derivado de enterprise/generic/specific).
  **Traps/informs SNMPv3** se agregan en M9 con los mismos perfiles de credencial (ADR-019).
- Decodifica `snmpTrapOID` y varbinds con `mibdb` → nombre legible + valores con enums.
- **Validación:** la comunidad debe ser una de las `snmp_credential` con `use_for_traps`, y la IP de origen
  (o `snmpTrapAddress` / `agent-addr` en v1) debe corresponder a un nodo conocido.
  - Origen desconocido → evento `unknown_source` con el trap completo en `payload`. **Nunca se descarta.**
  - Comunidad inválida → evento `invalid_community` (sin guardar la comunidad recibida en claro).
- Deduplicación por `dedup_key` en ventana corta (tormentas de traps) y límite de tasa por origen; lo que
  se agrega se cuenta, no se pierde en silencio.
- Traps conocidos (`linkDown/linkUp`, BGP `backwardTransition`, alarmas Huawei/Cisco) actualizan estado
  del componente además de generar evento.

## 9. API y UI
- FastAPI, rutas REST bajo `/api/v1` (todo lo que hace la UI es consumible por API).
- UI server-side (Jinja2 + HTMX + Alpine.js): alta de nodo, catálogo con checkboxes, estado de nodos,
  eventos, alertas, topología (Cytoscape.js). Sin build de frontend.
- Autenticación local (M1): usuarios en BD con contraseñas argon2id; sesión por cookie (`HttpOnly`,
  `SameSite=Lax`, `Secure` si hay HTTPS) con token aleatorio cuyo hash se guarda en `user_session`;
  expiración por inactividad; protección CSRF en formularios; límite de intentos de login.
- Roles (en código `admin` / `operator` / `viewer`): `admin` (usuarios, configuración, módulos), `operador` (nodos, catálogo, acknowledges, documentos),
  `lectura` (solo ver). Los módulos declaran sus permisos con rol mínimo (§3.1).
- **Primer admin:** lo crea la instalación (`install.sh` pide o genera la contraseña y la muestra una sola
  vez; `must_change_password` obliga a cambiarla en el primer login). Sin usuario por defecto conocido.
- `GET /health` (proceso vivo) y `GET /health/ready` (BD accesible y migraciones al día), sin autenticación.
- Estáticos vendorizados en la imagen con versión y sha256 (`web/static/vendor/VENDOR.md`, verificado por tests):
  la web no depende de internet. M1 trae htmx; Alpine.js y Cytoscape.js se agregan en el hito que los use.
- CSP estricta (`script-src 'self'; style-src 'self'`): sin scripts ni estilos inline en las plantillas.
- Las plantillas reciben una instantánea inmutable del usuario (nunca objetos ORM), para que las páginas de
  error funcionen aunque la transacción del request se haya revertido.
- LDAP como mejora futura.

### 9.1 Vista web de topología (M5)
**Principio:** zt-nms tiene su propio sistema LLDP y es **autosuficiente**; los datos externos son solo
respaldo o referencia opcional (§10, ADR-017).
- Cytoscape.js vendorizado (offline, versión y sha256 anotados, igual que htmx/Alpine.js).
- **Etiqueta de enlace:** nombre de interfaz de ambos extremos, normalizado y abreviado
  (ej. `Gi0/0/1 ↔ GE0/1/0`). La abreviatura sale de reglas por familia en el perfil
  (`interface_abbrev`: `GigabitEthernet`→`Gi`, `TenGigabitEthernet`→`Te`, Huawei `GigabitEthernet`→`GE`…);
  el nombre completo se conserva en el panel.
- **Clic en enlace** → panel con **ambos extremos lado a lado**: nodo, interfaz, estado oper/admin,
  velocidad/dúplex, potencia óptica Tx/Rx de cada lado y **pérdida calculada** por sentido
  (Tx de A − Rx de B y Tx de B − Rx de A, en dB), errores de entrada/salida y CRC, fuente del enlace
  (SNMP/CLI/importado) y última vez visto. Botón **"Validar enlace"** (módulo de validadores, §7.1).
- **Clic en nodo** → resumen (vendor, modelo, SO, uptime, sitio, rol), interfaces con vecino LLDP y botón
  **"Validar nodo"**.
- **Color por estado:** verde/amarillo/rojo/gris según la última validación o las últimas métricas
  (capa de estado elegida, §3.4); gris = sin datos.
- Filtros por sitio, vendor y rol; búsqueda por nombre o IP; resaltar enlaces con problemas o `needs_review`.
- Disposición guardada por usuario (posiciones de nodos) para que el mapa no cambie entre visitas.
- **Entrega progresiva:** en M5 se ve la topología LLDP con nombres de interfaz y estado oper/admin.
  Potencias, errores y estado de validación llegan después como capas (§3.4) de validadores (M6) y poller
  (M8), sin rehacer la vista. Los campos del panel sin capa activa se muestran como "sin datos".

### 9.2 Servidor MCP (módulo `mcp`, M7, activable — ADR-030)
Permite que clientes MCP (asistentes de IA externos, scripts) usen zt-nms con las **mismas capacidades** que
el agente de IA interno, sin que zt-nms dependa de un LLM.
- **Transporte:** MCP sobre HTTP (*Streamable HTTP*) en el rol `api`, ruta `/mcp`, mismo puerto que la web
  (detrás del mismo HTTPS si lo hay). Sin estado de servidor más allá de la sesión MCP. Librería con ADR en M7.
- **Herramientas:** las del registro común (§3.5) de los módulos activos, filtradas por el rol del token.
- **Autenticación:** `Authorization: Bearer <token>`. Tokens por usuario (`api_token`, §6.7) creados desde la
  web (perfil del usuario; el admin puede revocar los de cualquiera), mostrados una vez, guardados como hash,
  con vencimiento. El rol es el del usuario (`admin`/`operador`/`lectura`), igual que en la web. Ejecutar un
  validador en vivo o un comando CLI requiere `operador`; consultar, `lectura`.
- **CLI en vivo:** `cli.run(node, command_key, params)` pasa por el adaptador `cli` (§5.1): clave de la lista
  permitida del perfil del nodo, parámetros tipados contra el inventario, misma verificación antes de enviar,
  límites del adaptador. Devuelve el texto y, si hay parser, los registros. **Nunca** comandos de
  configuración ni modo config; no hay consola libre. Un futuro módulo de cambios de configuración sería
  aparte, con aprobación humana por cambio, y queda fuera de alcance.
- **Auditoría:** cada llamada (también las de lectura y las rechazadas) queda en `audit_log` con usuario,
  token (prefijo), herramienta, argumentos sin secretos, resultado (ok/denegado/limitado/error) y duración.
- **Límites** (`ZTNMS_MCP_*`): llamadas por minuto por token, sesiones CLI concurrentes abiertas por el MCP
  (además de los límites del adaptador por nodo y globales), comandos CLI por minuto por token y tamaño
  máximo de respuesta. Al superarlos responde error de límite sin tocar el equipo.
- Con `mcp` fuera de `ZTNMS_MODULES`, `/mcp` no existe y los tokens siguen sirviendo para la API REST.

## 10. Conectores de datos externos (módulo `connectors`, M11, opcional)
**Principio: zt-nms es autosuficiente.** Descubre y recolecta todo por sí mismo, como si no existiera nada
afuera. Las bases externas son solo **respaldo o referencia opcional**, nunca una dependencia: si un dato
útil existe en otro lado, se trae, se evalúa si aplica y recién ahí entra a la BD.

- **Fuentes:** MySQL, PostgreSQL, SQLite y archivos CSV/Excel subidos. **Solo lectura** sobre la fuente
  (usuario de lectura recomendado; el conector solo ejecuta `SELECT` sobre las tablas mapeadas).
  Credenciales cifradas con Fernet. Drivers a elegir con ADR en M11.
- **Flujo web:** conectar → explorar tablas con vista previa → mapear columnas a entidades (sitio, nodo,
  enlace, inventario) → **simular** (muestra qué se crearía, confirmaría o entraría en conflicto) → importar.
  Mapeos guardados; importación única o programada.
- **Lo importado entra como "no verificado"** y se contrasta con lo descubierto:
  - coincide → `confirmed`;
  - aporta algo que zt-nms no ve → se agrega con `origin = imported`, `verification = unverified`;
  - contradice → **gana lo descubierto** y la diferencia queda en `import_discrepancy` para revisión.
- **Precedencia general:** descubierto por zt-nms (SNMP > CLI) > importado. Un dato importado nunca pisa uno
  descubierto; cuando zt-nms descubre algo que estaba importado, pasa a `confirmed` o `conflict`.
- **Trazabilidad:** cada dato importado guarda fuente, mapeo y fecha; columnas sin destino → atributos JSONB.
- **Servidor sin acceso a la fuente:** exportar un paquete (CSV/JSON + mapeo) donde sí hay acceso e
  importarlo en el servidor de zt-nms.
- **Alcance acotado:** no es un ETL general (sin transformaciones arbitrarias ni escritura en la fuente).

| Tabla | Campos clave |
|---|---|
| `external_source` | id, name, kind (mysql/postgresql/sqlite/csv/excel), conn_enc (bytea, Fernet), file_document_id (CSV/Excel), created_by, created_at |
| `import_mapping` | id, source_id, name, entity (site/node/link/inventory), source_table, column_map JSONB, match_keys JSONB, schedule, version |
| `import_run` | id, mapping_id, mode (simulate/import), started_at, finished_at, counts JSONB (created/confirmed/unverified/conflict), status |
| `import_discrepancy` | id, run_id, entity, entity_id, field, imported_value, discovered_value, status (open/accepted/dismissed), decided_by |

Casos de uso previstos: base LLDP existente del usuario (esquema a definir con su muestra anonimizada;
alimenta `link_observation` con `source = imported` y `node_suggestion`); a futuro, inventarios de Zabbix/PRTG.

## 11. Despliegue

### 11.1 Contenedores (docker-compose)
| Servicio | Imagen | Notas |
|---|---|---|
| `zt-db` | `timescale/timescaledb-ha:pg16.15-ts2.31.0` (incluye pgvector 0.8.7; verificado en M0, ADR-006) | volumen `zt-nms_pgdata` |
| `zt-migrate` | `zt-nms:<ver>` rol `migrate` | corre Alembic (núcleo + módulos activos) y termina; `zt-api` espera a que termine bien |
| `zt-api` | `zt-nms:<ver>` rol `api` | puerto web (8480); healthcheck sobre `/health/ready` |
| `zt-worker` | `zt-nms:<ver>` rol `worker` | desde M3: extracción de texto/OCR (Tesseract, 7-Zip en la imagen), compilación de MIBs importadas, retención de auditoría; luego alertas, topología, discovery, IA. `/tmp` tmpfs de 1 GB |
| `zt-backup` | la misma imagen de `zt-db` | `pg_dump -Fc` diario + "respaldar ahora" (script `packaging/zt-backup.sh` montado); escribe en el directorio del host `ZTNMS_BACKUP_DIR` (ADR-027 D2) |

Contenedores de la app: usuario no root (uid 10001), sistema de archivos de solo lectura, `no-new-privileges`,
`pull_policy: never` (las imágenes vienen del bundle). Dentro de la red de compose la BD es siempre
`zt-db:5432`; `.env` guarda la vista desde el host. La versión se graba en la imagen (`ZTNMS_IMAGE_VERSION`).
Desarrollo: `docker-compose.dev.yml` agrega el `build` (imagen `zt-nms:dev`).
| `zt-poller` | `zt-nms:<ver>` rol `poller` | escalable |
| `zt-trapd` | `zt-nms:<ver>` rol `trapd` | UDP 162 |

### 11.2 Instalación offline
`make bundle` genera `zt-nms-<ver>-offline.tar.gz` con: imágenes (`docker save`), `docker-compose.yml`,
`.env.example`, `install.sh`, `packaging/zt-backup.sh` y `zt-restore.sh` e `INSTALL.md` (los perfiles y las MIBs
estándar compiladas van dentro de la imagen). En el servidor destino:
`install.sh` verifica requisitos (Docker, Compose, puertos), genera `.env` (contraseña de BD y
`ZTNMS_SECRET_KEY` aleatorias) si no existe, hace `docker load`, `docker compose up -d` y crea el primer
admin. Actualizar = nuevo bundle sobre el mismo directorio: conserva `.env` y el volumen de datos,
respalda la BD (`pg_dump`) antes de migrar, y las migraciones corren solas. Guía en `docs/INSTALL.md`.

### 11.3 Dimensionamiento orientativo (a validar en M10)
| Nodos | vCPU | RAM | Disco (30 d crudo) |
|---|---|---|---|
| ≤ 500 | 4 | 8 GB | 100 GB |
| ≤ 2.000 | 8 | 16 GB | 300 GB |
| ≤ 10.000 | 16 | 32 GB | 1 TB, 2–4 pollers |

## 12. Seguridad
- zt-nms es **solo lectura**: no implementa `SET` ni comandos de configuración.
- CLI: solo comandos de la lista permitida del perfil, por clave y con parámetros tipados contra el
  inventario; nunca modo configuración; sin consola libre (tampoco por MCP).
- MCP y API: tokens por usuario con el rol del usuario, guardados como hash, revocables; cada llamada
  auditada; límites de frecuencia y de sesiones CLI. Ninguna herramienta escribe.
  Telnet permitido con advertencia visible.
- Credenciales cifradas (Fernet), clave solo en entorno. Logs sin secretos.
- SNMP v2c viaja en texto plano: se recomienda una red de gestión aislada o migrar a SNMPv3 `authPriv`
  cambiando el perfil por defecto. Las claves v3 se guardan cifradas y nunca se muestran ni se registran.
- Postgres sin puerto expuesto fuera del host salvo configuración explícita.

## 12.1 Operación del producto (ADR-023)
Componentes que un NMS en producción necesita, con su hito:

| Componente | Hito | Diseño |
|---|---|---|
| Auditoría | M3 | Tabla append-only `audit_log` (time, user_id, username, ip, action, object_type, object_id, summary, before/after JSONB **sin secretos**: campos con nombre de secreto se enmascaran y las credenciales solo dicen si cambió el secreto). Se escribe desde todas las rutas que modifican datos, ingresos y pruebas SNMP (helper `web.audit`, misma transacción); un trigger rechaza UPDATE/DELETE/TRUNCATE salvo la purga de retención (`ZTNMS_AUDIT_RETENTION_DAYS`, tarea del `worker`). Solo admin la ve, con filtros y CSV. |
| Respaldos programados | M3 | Servicio `zt-backup` con la imagen de la BD (ADR-027 D2; `pg_dump` siempre de la misma versión): `pg_dump -Fc` diario a la hora `ZTNMS_BACKUP_TIME` (`ZTNMS_TZ`) y "respaldar ahora" desde la web, en un **directorio del host** (`ZTNMS_BACKUP_DIR`, archivos 600), retención de `ZTNMS_BACKUP_KEEP` correctos, registro `backup_run` y latido en `app_setting`; restauración con `packaging/zt-restore.sh` (INSTALL.md §6), probada sobre un servidor borrado en `make test-install`. |
| Exportación de inventario | M4 | CSV (`/inventory/export.csv?what=nodes\|sites\|components\|interfaces`) y Excel (`/inventory/export.xlsx`, un libro con las cuatro hojas; **openpyxl**, ADR-031 D6) con los filtros de la lista de nodos (sitio, vendor, rol). Disponible para el rol `lectura`; las celdas que parecen fórmulas se neutralizan. |
| Auto-monitoreo | M8 | Nodo interno `zt-nms`: lag/duración de ciclos del poller, consultas en vuelo, timeouts, tareas pendientes del worker, tamaño/conexiones de la BD, edad del último respaldo. Página de estado. |
| Notificaciones | M9 | `notification_channel` (email SMTP, Telegram, Teams, webhook JSON; secretos cifrados con Fernet), `notification_rule` (severidad, sitio, tipo de alerta, horario), `notification_log` (envíos, reintentos, errores). Sin internet: SMTP o webhook internos. |
| Ventanas de mantenimiento | M9 | `maintenance_window` (alcance nodo/sitio, inicio/fin, recurrencia, motivo, autor). Silencia alertas y notificaciones; los eventos se guardan marcados `in_maintenance` (útil para IA y disponibilidad). |
| Alerta de auto-monitoreo | M9 | Reglas sobre las métricas del nodo `zt-nms` con los mismos canales. |
| Reportes de disponibilidad | M9 | Disponibilidad por nodo/sitio en un período desde los intervalos de alerta (descontando mantenimiento), exportable a CSV/Excel/HTML. |

## 13. Decisiones abiertas
- Librería SNMP definitiva: pysnmp 7 vs alternativa con mejor rendimiento (benchmark en M2).
- Librería CLI: Netmiko vs Scrapli (ADR en M5); parsers propios vs TextFSM (ADR en M5, recomendación: propios).
- Librería del servidor MCP (SDK oficial `mcp` u otra) y versión de protocolo — ADR en M7.
- Modelo de embeddings y LLM para RAG y dónde corre (GPU local / Ollama externo / API) — M12.
- AGE vs networkx para consultas de grafo grandes.
