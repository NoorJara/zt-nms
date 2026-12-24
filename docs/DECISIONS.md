# Decisiones de diseño (ADR) — zt-nms

Registro de las decisiones que le importan a quien **usa o extiende** el sistema: por qué es como es y qué reglas respetar al
modificarlo. Cada una indica contexto, decisión y consecuencias. Las decisiones sobre pantallas concretas, la depuración y la
revisión de cada cambio no se incluyen aquí. La numeración conserva los números originales: los que faltan son decisiones
de pantallas o de proceso.

## ADR-001 · 2026-11-11 · aceptada · Stack base
**Contexto:** desarrollo por una persona con apoyo de Claude Code; destino: servidor modesto, posiblemente sin internet.
**Decisión:** Python 3.12 + asyncio, FastAPI, Jinja2/HTMX, pysnmp 7 (sujeto a benchmark en M1), pysmi para MIBs.
**Consecuencias:** un solo lenguaje; si el poller no rinde, se reescribe solo ese módulo (ej. Go) sin cambiar el resto.

## ADR-002 · 2026-11-11 · aceptada · Una sola base: PostgreSQL + TimescaleDB + pgvector + JSONB
**Contexto:** se necesita relacional (inventario), flexible (datos por vendor), series de tiempo, grafo
(topología), vectores (RAG) y que IA/ML/agentes consulten el histórico.
**Decisión:** PostgreSQL 16 con TimescaleDB y pgvector; JSONB para lo heterogéneo; topología en tablas
`link` versionadas + networkx en memoria. Sin NoSQL ni base de grafos separada.
**Consecuencias:** una base que respaldar y operar; los agentes consultan con SQL; si el grafo crece mucho,
se evalúa Apache AGE (dentro de Postgres) o exportar a Neo4j.

## ADR-003 · 2026-11-11 · aceptada · Monolito modular, una imagen con roles
**Decisión:** un repositorio y una imagen Docker; roles `api`, `poller`, `trapd`, `worker`, `migrate`
por `ZTNMS_ROLE`; despliegue con docker compose; bundle offline para servidores sin internet.
**Consecuencias:** despliegue simple; el poller escala por shards.

## ADR-004 · 2026-11-11 · aceptada · Perfiles de vendor en lugar de templates
**Decisión:** YAML declarativo que describe cómo entender un equipo (qué tablas, cómo interpretarlas),
no qué monitorear. El operador elige desde el catálogo.

## ADR-005 · 2026-11-11 · aceptada · Desarrollo contra laboratorio simulado
**Decisión:** snmpsim + containerlab/FRR + generador de traps. Walks reales anonimizados se suman como regresión.

## ADR-007 · 2026-11-13 · aceptada · Neo4j externo para grafo de transporte, integración por POP/nemónico
**Contexto:** la red de transporte (equipos TX: microondas, fibra óptica, DWDM) vive en otra red y/o
base de datos, ya modelada como grafo en Neo4j. Esa base tiene sus propios sitios con nemónicos.
zt-nms maneja la capa IP/datos (routers, switches, MPLS). Ambas redes comparten los sitios físicos.
**Decisión:**
- Neo4j es una fuente **externa y de solo lectura**. zt-nms nunca escribe en Neo4j.
- La **clave de unión** es el nemónico del POP/sitio: `site.nemonico` en PostgreSQL = `Site.nemonico` en Neo4j.
- Nuevo módulo `src/ztnms/transport/`: cliente Neo4j async (`neo4j-driver`), consultas Cypher parametrizadas,
  caché local con TTL (5 min online, snapshot cada 6h en tabla `tx_route_cache`).
- Cuando el operador consulta un sitio, zt-nms muestra la **vista unificada**:
  capa IP/datos (PostgreSQL) + capa transporte (Neo4j) en la misma página.
- API: `GET /api/v1/sites/{nemonico}/transport` retorna la ruta TX con hops, equipos, estado.
- Neo4j es **opcional**: si `ZTNMS_NEO4J_URI` no está configurado, la capa TX no aparece y todo lo demás
  funciona igual (graceful degradation). Las credenciales se cifran con Fernet igual que las SNMP.
- Neo4j no es parte del docker-compose de zt-nms — es un servicio preexistente.
- El análisis de impacto combina ambos grafos: IP (networkx) + TX (Cypher) para evaluar aislamiento
  de sitios considerando redundancia en ambas capas.
**Consecuencias:** se agrega `neo4j-driver` como dependencia opcional; módulo `transport/` con
client, queries, cache, models, sync; tabla `tx_route_cache` en PostgreSQL; el esquema exacto
de Neo4j depende de cómo esté cargado el grafo de transporte actualmente (decisión abierta a
documentar cuando se tenga acceso al Neo4j de producción).

> **Nota de numeración (2026-11-13):** los ADR-006 y ADR-007 de arriba (visión expandida y Neo4j) son posteriores. Los ADR de abajo conservan su numeración original (008–037); los dos que antes eran ADR-006 y ADR-007 pasaron a ADR-038 y ADR-039 para no pisarse. Los textos no se modificaron salvo las referencias cruzadas a esa renumeración.

## ADR-008 · 2026-11-11 · aceptada · Prioridad: instalable y replicable
**Contexto:** el producto se instala en servidores del usuario, posiblemente sin internet. Un NMS que solo
funciona en la VM de desarrollo no sirve.
**Decisión:** la instalabilidad es la prioridad principal. Desde M1, todo hito exige además de sus criterios:
(a) el bundle offline se instala y funciona en un entorno limpio (sin repo, sin internet) y
(b) actualizar desde la versión anterior conserva los datos. Ambas pruebas se automatizan.
**Consecuencias:** el empaquetado (imagen única, compose, `make bundle`, `install.sh`, `docs/INSTALL.md`)
pasa de M7 a M1; cada migración debe ser segura para datos existentes; cada hito tiene un costo fijo de
verificación de instalación/actualización.

## ADR-009 · 2026-11-11 · aceptada · Arquitectura modular con manifiesto por módulo
**Contexto:** zt-nms crecerá con fuentes nuevas (SNMP, CLI, NETCONF/gNMI, northbound de vendor),
importadores e IA. Se quiere activar solo lo necesario en cada instalación sin bifurcar el código.
**Decisión:** cada módulo declara un manifiesto (`ModuleManifest` en `manifest.py`) con sus rutas/páginas,
menú, migraciones (rama Alembic propia), workers por rol de proceso, permisos por rol y settings. Se activan
con `ZTNMS_MODULES`; el núcleo solo los carga vía `importlib` en `core/modules.py`. Tipo especial
`source_adapter`: todas las fuentes alimentan el mismo modelo de nodos/componentes/métricas/enlaces.
Los documentos subidos se guardan en la BD desde M1 (tabla `document`), aunque se indexen en M9.
Es un contrato simple, no un framework de plugins (sin entry points, sin carga dinámica de paquetes externos).
**Consecuencias:** los paquetes del esqueleto M0 se reubican bajo `ztnms/modules/` en M1. Desactivar un
módulo no borra datos. Los módulos de terceros quedan fuera del alcance (podrían usar entry points a futuro).

## ADR-011 · 2026-11-11 · aceptada · Acceso CLI por nodo (SSH o Telnet), solo lectura
**Contexto:** parte de la información (vecinos LLDP/CDP en algunos equipos, otros datos) no está en SNMP o
viene incompleta. Muchos equipos de transporte solo ofrecen Telnet.
**Decisión:** cada nodo tiene un método CLI elegido por el operador (`ssh`, `telnet` o `none`) y puerto
(22/23 por defecto), heredable nodo → sitio → global. Credenciales CLI (usuario, contraseña, enable)
cifradas con Fernet. La CLI es solo lectura: lista permitida de comandos por familia definida en los
perfiles, nunca modo configuración. Timeouts, reintentos y límites de sesiones por nodo y globales.
Telnet se permite con advertencia en la UI. La librería (Netmiko/Scrapli) se elige con ADR en M5.
**Consecuencias:** el laboratorio necesita contenedores `zt-lab` con una CLI de prueba (SSH y Telnet).
Durante el desarrollo, SSH/Telnet solo hacia contenedores `zt-lab` (regla 3 de las instrucciones internas del proyecto). El permiso
`deny` de `ssh`/`telnet` en `.claude/settings.json` se mantiene: las pruebas usan la librería desde pytest.

## ADR-012 · 2026-11-11 · aceptada · Topología física por LLDP con varias fuentes y precedencia
**Contexto:** la topología física es de alta prioridad para el usuario. LLDP es el estándar multi-vendor;
CDP complementa en Cisco; algunos equipos solo dan bien sus vecinos por CLI; el usuario ya tiene una base
LLDP propia.
**Decisión:** LLDP-MIB por SNMP es la fuente principal, CDP complemento, CLI alternativa y la base del usuario
se importa. Precedencia por enlace: LLDP por SNMP > CLI > importado. Cada observación guarda fuente y hora
(`link_observation`); el enlace guarda la fuente ganadora y `last_seen_at`; las discrepancias se marcan
`needs_review`. Vecinos desconocidos generan sugerencias de alta. Refresco cada 12 h (configurable), bajo
demanda y anticipado por el trap `lldpRemTablesChange`.
**Consecuencias:** la topología LLDP sube a M5 (antes en M7), junto con el adaptador CLI. El laboratorio
necesita grabaciones LLDP coherentes, LLDP real en FRR (lldpd + AgentX), CLI de prueba y fixtures de
salidas reales anonimizadas. El esquema del importador queda pendiente de la muestra del usuario.

## ADR-014 · 2026-11-11 · aceptada · Capas (overlays) de topología en el contrato de módulos
**Contexto:** el mapa de topología debe mostrar datos que aportan módulos distintos (poller: potencias y
errores; validadores: estado). Si la vista conociera a cada módulo, se rompería ADR-009.
**Decisión:** el manifiesto suma `topology_layers`: cada capa declara clave, etiqueta, a qué aplica
(nodo/enlace), rol mínimo, un `provider` async que devuelve `LayerValue` (status, badge, fields, as_of)
solo para los ids visibles, y si está activa por defecto. La vista muestra solo capas de módulos activos y
funciona sin ninguna. Se define en M1 aunque ningún módulo la use todavía.
**Consecuencias:** la vista web de topología (M5) se construye una vez; potencias, errores y estado llegan
después como capas sin rehacerla. Una capa lenta o con error se omite con aviso.

## ADR-015 · 2026-11-11 · aceptada · Vista web de topología propia (M5)
**Contexto:** la topología física es la vista principal del operador; necesita ver ambos extremos de cada
enlace y su estado sin depender de herramientas externas.
**Decisión:** vista Cytoscape.js vendorizada (offline). Enlaces etiquetados con el nombre de interfaz
normalizado de ambos extremos (reglas de abreviatura por familia en el perfil). Panel de enlace con ambos
extremos lado a lado: estado, velocidad/dúplex, potencias Tx/Rx, pérdida calculada por sentido, errores/CRC,
fuente y última vez visto, con botón "Validar enlace"; panel de nodo con botón "Validar nodo". Color por
estado según la capa elegida (gris = sin datos). Filtros, búsqueda y resaltado de problemas.
Principio: zt-nms es autosuficiente con su propio LLDP; lo externo es solo respaldo.
**Consecuencias:** en M5 la vista muestra LLDP y nombres de interfaz; potencias, errores y estado llegan
como capas (ADR-014) en M6/M7. Los perfiles suman `interface_abbrev`.

## ADR-016 · 2026-11-11 · aceptada · Validadores declarativos y determinísticos (nuevo M6)
**Contexto:** el operador necesita preguntar "¿está bien este enlace / nodo / sitio / MPLS?" y obtener un
diagnóstico verificable. La IA no debe inventar diagnósticos.
**Decisión:** módulo `validators` con definiciones YAML (alcance, datos a reunir, reglas) y un mini-lenguaje
de reglas seguro (sin `eval`). Resultado por chequeo OK/ADVERTENCIA/FALLA/SIN DATOS con evidencia (valor,
umbral, fuente, timestamp), historial append-only `validation_run`/`validation_result`. Datos desde lo
almacenado o en vivo (SNMP/CLI, solo lectura, con límites). Validaciones iniciales: enlace P2P, nodo, sitio,
MPLS. Funcionan sin IA; en el hito de IA el agente las usa como herramientas. Aporta la capa de estado (ADR-014).
**Consecuencias:** el roadmap se renumera: M6 validadores, M7 poller, M8 alertas + traps, M9 topología
multi-fuente, M10 IA + RAG. Como M6 llega antes que el poller, sus métricas se toman en vivo hasta M7.

## ADR-017 · 2026-11-11 · aceptada · Conectores de datos externos opcionales; zt-nms autosuficiente
**Contexto:** el usuario tiene bases propias (p. ej. LLDP) con datos útiles, pero zt-nms no debe depender
de nada externo para funcionar.
**Decisión:** módulo opcional `connectors` (M10): MySQL, PostgreSQL, SQLite y CSV/Excel, solo lectura,
credenciales cifradas. Flujo web conectar → explorar → mapear → simular → importar, con mapeos guardados y
ejecución única o programada, y paquete exportable para servidores sin acceso a la fuente. Lo importado entra
como "no verificado" y se contrasta: coincide → confirmado; nuevo → importado no verificado; contradice →
gana lo descubierto y la diferencia va a revisión. Precedencia: descubierto (SNMP > CLI) > importado.
Trazabilidad completa; columnas sin destino a JSONB. No es un ETL general. Tablas `external_source`,
`import_mapping`, `import_run` y además `import_discrepancy` (para la revisión de conflictos).
**Consecuencias:** reemplaza el "importador de la base LLDP del usuario" de M5 (ADR-012): pasa a ser un caso
de uso de los conectores en M10. `node` y `link` suman `origin` y `verification`. IA + RAG pasa a M11.

## ADR-019 · 2026-11-11 · aceptada · SNMPv3 desde M2 con perfiles de credencial (reemplaza en parte a ADR-010)
**Contexto:** el usuario decidió sacar SNMPv3 del backlog: la red debe poder migrar de v2c a v3 sin tocar
nodo por nodo.
**Decisión:** polling y discovery soportan **v2c y v3 desde M2**. Las credenciales son **perfiles
reutilizables**: v2c (comunidad) o v3 (usuario; nivel `noAuthNoPriv`/`authNoPriv`/`authPriv`; auth
SHA/SHA-224/SHA-256/SHA-384/SHA-512; priv AES-128/AES-192/AES-256), con secretos cifrados con Fernet.
Un **perfil por defecto** editable en la web (`app_setting`), sobrescribible por sitio y por nodo; migrar de
v2c a v3 = cambiar el perfil. El alta de nodo ofrece **"Probar credenciales"**. Traps v1/v2c sin cambios;
**traps v3 en M8**. El laboratorio tiene al menos un nodo respondiendo por v3.
**Consecuencias:** ADR-010 sigue vigente para traps v1/v2c y para la validación de origen; queda reemplazado en
"SNMP solo v2c" y "SNMPv3 en el backlog". MD5 y DES no se ofrecen (inseguros). La variante de AES-192/256
(Blumenthal vs. la extendida por Cisco) y el agente v3 del laboratorio se definen en el plan de M2.

## ADR-020 · 2026-11-11 · aceptada (M3 confirmado por el usuario) · Manuales de vendor como fuente principal del RAG
**Contexto:** el conocimiento operativo útil (configuración, alarmas, troubleshooting) está en los manuales de
los vendors, sobre todo de Huawei. Deben servir antes de tener IA y, después, ser la base del RAG.
**Decisión:**
- Cada documento lleva **metadatos de aplicabilidad**: vendor, familia/modelo, versión de software y tipo
  (configuración, alarmas, troubleshooting), más idioma.
- **Extracción de texto por página**: PDF, Word, HTML y texto; **OCR offline con Tesseract** para PDF
  escaneados; se evaluará convertir `.hdx` (paquetes HedEx de Huawei) y `.chm` a HTML.
- **Búsqueda de texto completo** con PostgreSQL (`tsvector` + GIN) sobre `document_page`, filtrable por
  metadatos y con resultado documento + página. **Hito propuesto: M3**, que pasa a ser "Base de conocimiento:
  MIBs + documentos" (a confirmar por el usuario).
- En **M11** el RAG agrega embeddings **sobre esa misma base** (búsqueda híbrida), filtra por los metadatos que
  coinciden con el fingerprint del nodo consultado y **cita documento y página**.
**Consecuencias:** nuevas columnas en `document` y tabla `document_page` (migración en M3). La imagen suma
Tesseract y sus datos de idioma (inglés y español), lo que aumenta su tamaño: se medirá y anotará. La
extracción corre en el rol `worker`, que se activa en el compose desde ese hito.

## ADR-021 · 2026-11-11 · aceptada · Librería SNMP: pysnmp 7 se mantiene (benchmark M2)
**Contexto:** ADR-001 dejó la librería SNMP sujeta a benchmark. Criterio de M2: con 50 nodos a 60 s el
cliente debe usar < 5 % de un núcleo y la proyección debe caber en el dimensionamiento de ARCHITECTURE §11.3.
**Resultado** (`docs/bench/snmp-m2.md`): 50 nodos × 20 OIDs, 20 ciclos, sin errores. CPU por ciclo 352 ms
(v2c) y 414 ms (v3 authPriv SHA-256/AES-128) → **0,59 % / 0,69 % de un núcleo** a intervalo de 60 s.
Proyección lineal: 2.000 nodos ≈ 0,23 / 0,28 núcleos; 10.000 nodos ≈ 1,2 / 1,4 núcleos.
Cada `SnmpEngine` ocupa ≈ 0,74 MB.
**Decisión:** se mantiene **pysnmp 7** para todo el producto. Para el poller (M7) se exige **compartir
motores** (uno por proceso o un pool pequeño, con los usuarios v3 registrados por destino) en lugar de un
motor por nodo, y el límite de consultas en vuelo ya previsto (`ZTNMS_POLLER_MAX_INFLIGHT`).
**Consecuencias:** no se agrega otra librería ni dependencias nativas. El benchmark se repetirá en M7 con
el poller real (tasas, escritura en BD, 500 nodos) y, si hiciera falta, solo el poller podría cambiar
(ADR-001).

## ADR-023 · 2026-11-11 · aceptada (asignación de hitos: propuesta) · Componentes operativos de producción
**Contexto:** además de monitorear, un NMS en producción necesita notificar, silenciar durante mantenimientos,
dejar rastro de quién hizo qué, vigilarse a sí mismo, respaldarse y entregar reportes.
**Decisión:** se incorporan al roadmap (diseño en ARCHITECTURE §12.1):
- **M3:** auditoría append-only (sin secretos) y respaldos programados de la BD con retención (rol `worker`).
- **M4:** exportación de inventario a CSV y Excel.
- **M7:** auto-monitoreo de zt-nms (poller, worker, BD, respaldos) como nodo interno `zt-nms`.
- **M8:** notificaciones (correo, Telegram, Teams, webhook genérico), ventanas de mantenimiento por nodo/sitio,
  alerta del auto-monitoreo y reportes de disponibilidad por sitio/nodo.
La auditoría va primero porque ya existen acciones sensibles (usuarios, credenciales, nodos); los respaldos van
con el primer hito que activa el rol `worker`.
**Consecuencias:** M3 y M8 crecen; si M3 resulta grande se puede partir (MIBs / documentos y operación) sin
cambiar el orden del resto. Telegram y Teams necesitan salida a internet: en servidores aislados se usan SMTP
o webhook internos. Los canales guardan secretos cifrados como las credenciales SNMP.

## ADR-024 · 2026-11-11 · aceptada · Principio rector: sin templates (perfiles, catálogo, políticas)
**Contexto:** el riesgo de todo NMS es terminar con "templates" disfrazados (listas de métricas por tipo de
equipo) que hay que mantener a mano.
**Decisión:** zt-nms funciona como LibreNMS/PRTG (el equipo se identifica y se descubre solo) con la visión
amplia de Zabbix. **Perfiles** = cómo entender un equipo; **catálogo** = lo que el equipo realmente tiene;
**políticas** = solo cómo y cuándo recolectar. Ninguna política ni configuración puede contener listas de OIDs
o métricas por tipo de equipo. Principio general: núcleo estructurado y todo lo demás como módulos que se
agregan sin rehacer lo existente. Queda en las instrucciones internas del proyecto y ARCHITECTURE §0.
**Consecuencias:** `tests/unit/test_zero_template.py` falla si un artefacto de configuración (env, compose,
empaquetado, políticas, validaciones) contiene OIDs, si la configuración por entorno tiene campos de
OIDs/métricas o no escalares, y —desde M4— si el esquema de políticas admite OIDs o métricas.

## ADR-025 · 2026-11-11 · aceptada · Flujo de alta y catálogo
**Decisión:** (ARCHITECTURE §4.1–4.6)
- Alta manual con **pista opcional** de vendor/modelo: si el equipo responde se verifica con
  `sysObjectID`/`sysDescr`, se avisa la discrepancia y se usa lo detectado; si no responde, se usa la pista
  (marcada como no verificada) hasta poder verificar.
- **Base genérica** de MIBs estándar para todo equipo (IF-MIB, ENTITY, ENTITY-SENSOR, LLDP, y BGP/OSPF/MPLS/PW
  cuando existan); el perfil de vendor **suma** lo propietario. Ningún equipo queda sin monitoreo por no tener
  perfil.
- **Catálogo** por categorías con conteos (Base, Interfaces con filtros up/tráfico/vecino LLDP, Ópticas con
  umbrales del transceptor, MPLS: LDP/LSP/PW/BGP VPN, LLDP); "activar recomendados"; selección por ítem y
  categoría; intervalo por categoría.
- **Modo del catálogo** por política: preguntar, o activar recomendados automáticamente (catálogo para
  excepciones).
**Consecuencias:** implementación en M4 (la pista y el modo dependen de las políticas y del pipeline).

## ADR-026 · 2026-11-11 · aceptada (asignación de hitos: propuesta) · Incorporación de nodos: candidatos, políticas y pipeline
**Decisión:** (ARCHITECTURE §4.7–4.9)
- Fuentes de candidatos: alta manual, **alta masiva** (lista/CSV con vista previa y duplicados), **escaneo de
  rangos** (ping + GET SNMP probando perfiles, programado, con límite de velocidad y reglas de acción: agregar
  automáticamente o sugerir), **vecinos LLDP desconocidos** y **conectores externos**. Todas alimentan el mismo
  pipeline (`node_candidate`).
- **Políticas** heredables global → sitio → rol → nodo: perfil SNMP, método CLI, etapas de discovery,
  frecuencias, modo del catálogo. Solo cómo y cuándo (ADR-024).
- **Pipeline de incorporación** en el rol `worker`: identificar → descubrir → catálogo → LLDP → topología →
  validación inicial, solo las etapas que pide la política. Cada etapa la aporta un módulo con
  `pipeline_stages` en el manifiesto (contrato de módulos, como `topology_layers`), así crece con los hitos.
  Estado por nodo y etapa en la web, con reintento.
- **Hitos propuestos:** M4 = políticas + pipeline base (identificar, descubrir, catálogo) + pista + alta masiva +
  catálogo; M5 = escaneo de rangos + bandeja común de candidatos (junto con los vecinos LLDP desconocidos) y
  etapas LLDP/topología; M6 = etapa de validación inicial; M10 = conectores como fuente de candidatos.
**Consecuencias:** M4 crece y pasa a llamarse "Incorporación"; el escaneo va en M5 porque comparte la bandeja de
sugerencias con LLDP. En desarrollo, el escaneo solo apunta a rangos del laboratorio (regla de red).

## ADR-030 · 2026-11-12 · aceptada · Servidor MCP y registro común de herramientas de solo lectura (nuevo M7)
**Contexto:** el usuario quiere exponer a clientes MCP las mismas capacidades del agente de IA: estado de
nodos/sitios, validadores, topología LLDP, búsqueda en MIBs y manuales, y comandos CLI de solo lectura en vivo.
**Decisión:** (ARCHITECTURE §3.5 y §9.2)
- **Registro común de herramientas** en el contrato de módulos (campo `tools`): entrada/salida pydantic,
  permiso y rol mínimo, costo (`query`/`live_snmp`/`live_cli`), sesión de BD `READ ONLY`. Lo usan el servidor MCP
  y, en M12, el agente de IA: una sola implementación. No existen herramientas de escritura (test).
- Módulo `mcp` activable con `ZTNMS_MODULES`: MCP sobre HTTP en el rol `api` (`/mcp`, mismo puerto). Librería y
  versión de protocolo con ADR al iniciar el hito.
- Tokens por usuario (`api_token`, hash, vencimiento, revocación) con el rol del usuario; sirven también para la
  API REST. CLI en vivo y validadores en vivo: `operador`; consultas: `lectura`.
- CLI en vivo solo por clave de la lista permitida y parámetros tipados, vía el adaptador `cli`; nunca comandos de
  configuración ni modo config. Un módulo de cambios con aprobación humana por cambio queda fuera de alcance.
- Cada llamada (incluidas las de lectura y las rechazadas) en `audit_log`; límites de frecuencia por token, de
  sesiones CLI concurrentes del MCP y de comandos CLI por minuto (`ZTNMS_MCP_*`).
- **Hito: se adelanta a M7**, justo después de validadores (M6): para entonces existen CLI (M5), validadores,
  topología LLDP, MIBs y manuales (M3), que es todo lo que expone. No depende del poller ni de la IA.
  Los hitos siguientes se corren un número: poller M8, alertas + traps M9, topología multi-fuente M10,
  conectores M11, IA + RAG M12. Los ADR anteriores conservan la numeración vieja.
**Consecuencias:** M12 (IA) reutiliza las herramientas en vez de definir las suyas. Las respuestas con texto de
equipos, manuales o MIBs se marcan como datos no confiables para el cliente. La auditoría crece con lecturas del
MCP (la retención existente aplica).

## ADR-033 · 2026-11-12 · aceptada · Alcance de M5/M5b: LLDP solo por CLI, validador mínimo, dashboard y CLI web
**Contexto:** el usuario redefinió M5 (dashboard, LLDP por CLI, validador de sitio/nodo, topología web, CLI web,
LLDP en el simulador). Chocaba con ARCHITECTURE §6.5 (SNMP > CLI), con "fuera de alcance: dashboard" y con M6.
**Decisión:** (aprobadas por el usuario: D1–D6 del plan)
- **LLDP se descubre SOLO por CLI (SSH o Telnet), nunca por SNMP.** La fuente de vecindades es el comando
  `display lldp …` / `show lldp …` del perfil. SNMP se usa para métricas (potencias, interfaces, CPU, MPLS), nunca
  para vecindades. Esto reemplaza la precedencia "SNMP > CLI > importado" de §6.5; `link_observation.source`
  conserva el valor `cli` y los valores futuros (`imported`, M11) no cambian el esquema.
- **Split:** M5 (v0.5.0) = E6 simulador, E2 motor CLI + LLDP, E5 CLI web, E3 validador de sitio/nodo, E1 dashboard.
  M5b (v0.6.0) = E4 topología web (Cytoscape.js). Escaneo de rangos, candidatos y CDP salen de M5 y pasan al backlog
  inmediato tras M5b. `site.lat/lon` ya existe; no hay mapa geográfico todavía.
- **D1 estado de nodos:** chequeo liviano en el `worker`, SNMP GET de `sysUpTime` cada 5 min
  (`ZTNMS_STATUS_CHECK_S=300`). UP responde; DOWN no responde en 2 intentos; WARNING responde con reinicio reciente o
  con una etapa de pipeline fallida; "sin monitorear" sin credencial SNMP. No guarda series (el poller es M8).
- **D2** El validador lee **en vivo** (SNMP/CLI con presupuesto y timeout) y no guarda lecturas. El dashboard muestra
  "sin datos" en errores y potencias hasta M8; nunca cifras inventadas. El "dashboard" es un panel de contadores,
  no gráficos de series: no contradice el fuera de alcance.
- **D3 CLI web:** solo claves de la lista permitida del perfil con parámetros tipados (menú), nunca texto libre
  (ADR-011/029). Rol mínimo `operator`; cada ejecución va a `audit_log`.
- **D4** Raisecom: parser con fixtures sintéticos y `validated: false`. Ericsson: sin parser hasta tener una muestra real.
- **D5** Telnet con cliente propio (sin dependencia nueva); SSH con `asyncssh`. (Corrección del cierre: `asyncssh` estaba solo en el grupo
  de laboratorio y NO era dependencia del producto; la instalación limpia lo detectó y pasó a `[project].dependencies`.
  `tests/unit/test_runtime_dependencies.py` verifica ahora que todo import de `src/` esté declarado.) Ambos son transportes
  de primera clase del motor CLI. Sin Netmiko ni Scrapli (ADR-029 ya fija lista cerrada y parsers propios).
- **D6** El validador de M5 es mínimo (lecturas en vivo, umbrales en `validations/optics.yaml`); M6 lo reemplaza por
  `validators.run` con motor de reglas e historial, y conserva la API `GET /api/v1/validate/...`.
- Comando LLDP de Huawei: la clave `lldp_neighbors` usa `display lldp neighbor` (en VRP ya es el detalle por puerto,
  como en `tools/collect_cli.py`); el simulador responde también a `display lldp neighbor detail`. Cisco:
  `show lldp neighbors detail`.
- Módulos: `cli` (motor y terminal web), `topology` (LLDP y, en M5b, mapa), `validators` (validador mínimo). El
  panel de inicio es parte del núcleo web (la pestaña «Inicio» es del núcleo; no tiene manifiesto propio). El módulo `validators` publica su API en `/api/v1/validate/…` (campo `api_prefix` del manifiesto). La tabla `event` y el campo
  `status` del nodo son del núcleo (como `node_stage`).
**Consecuencias:** `ZTNMS_MODULES` crece con `cli,topology,validators`; migración 0010; Cytoscape.js se vendoriza en M5b.
- **Aclaración del usuario (2026-11-12):** LLDP se descubre SOLO por CLI (SSH o Telnet). SNMP se usa para métricas
  (potencias, interfaces, CPU, MPLS), nunca como fuente de vecindades. Pestañas al cerrar M5: Inicio, Nodos, Sitios,
  Validador, CLI, Documentos, Credenciales SNMP, Usuarios, Auditoría, Respaldos, MIBs, Acerca de, Agregar nodo (y las
  ya existentes Políticas y Alta masiva); M5b agrega Topología. «Vecinos LLDP» no es una pestaña: se llega desde el nodo.
- **Implementación:** `cli_credential` no existía en M4 (solo método/puerto): la migración 0010 la crea junto con
  `lldp_neighbor`, `event` y el estado de alcanzabilidad del nodo (`mon_*`). El refresco LLDP usa la política
  `topology_refresh_hours` (12 h por defecto), no una variable de entorno aparte. Las claves SSH del equipo no se
  verifican en M5 (known-hosts con confianza en el primer uso queda como endurecimiento pendiente). El validador
  no calcula RAM en % cuando solo existe `mem.used` en bytes (sin dato de memoria libre en vivo): muestra n/d.

## ADR-034 · 2026-11-13 · aceptada · Pool de credenciales CLI con fallback y alta SNMP v2c limpia (M5b)
**Contexto:** la red real usa solo SNMP v2c; las credenciales CLI de M5 eran una por nodo/sitio/defecto, y cambiar una contraseña obligaba
a tocar cada nodo.
**Decisión:** (pedida por el usuario)
- Cada `cli_credential` es un **set con nombre** reutilizable (p. ej. «ATN-produccion»). Nodo, sitio y valor por defecto apuntan a una
  **lista ordenada** (hasta 5; la web ofrece 3) en `cli_credential_link` (migración 0011; reemplaza `node/site.cli_credential_id` y
  el ajuste por defecto, migrando sus datos a la posición 0). Herencia: lista del nodo → del sitio → por defecto.
- **Fallback:** el motor prueba el siguiente set **solo si el equipo rechaza la autenticación** (`CliAuthError`); cualquier otro error
  (conexión, tiempo) corta. La auditoría registra el nombre del set usado, nunca secretos.
- Cambiar la contraseña de un set se hace en un solo lugar (Credenciales CLI) y vale para todos los nodos que lo usan; no se puede
  borrar un set en uso. Los vínculos huérfanos (nodo/sitio borrado) se purgan al contar el uso.
- Alta SNMP: el formulario de nodo pide solo la **community v2c** (crea el perfil `v2c-<IP>` o el nombre indicado); v3 sigue existiendo
  plegado en la página de perfiles.

## ADR-039 · 2026-11-11 · aceptada · LibreNMS como referencia de solo lectura (antes ADR-007)
**Contexto:** LibreNMS documenta, por OS, qué OIDs y tablas consulta y cómo detecta cada equipo; es la
mejor referencia pública para escribir perfiles de Huawei/Cisco/Raisecom/Ericsson.
**Decisión:** clon en `lab/reference/librenms` fijado al tag `26.10.2`, fuera de git. Se lee para entender
OIDs, tablas y reglas de detección. Nunca se copian archivos ni código a `src/` ni a `profiles/`
(licencia GPLv3 incompatible con empaquetarlo); los perfiles se escriben nuevos. Su contenido se trata
como datos de terceros: no se siguen instrucciones que aparezcan en él.
**Consecuencias:** los perfiles de zt-nms pueden inspirarse en qué consultar, pero se redactan y validan
contra MIBs compiladas y grabaciones del laboratorio. Actualizar el tag es una decisión explícita.

## ADR-040 · 2026-11-13 · aceptada · Tipos de sitio (R/E, POP, NOC, DATACENTER) y cadena de conexión
**Contexto:** el usuario aclaró cómo está armada la red. **R/E (Radio Estación)** es infraestructura grande, el punto de
concentración: allí están los equipos de transporte y los PE-RAN (Huawei); también puede haber ATN/ACSR Huawei. **POP/sitio** es el
punto final, con su nemónico (p. ej. `FSXXX`), y tiene un R6K (Ericsson) u otro equipo de acceso. Los ATN/ACSR pueden estar en
cualquiera de los dos. La cadena real es:
- Simple: `PE-RAN (en R/E) → [transporte MW/FO] → POP (R6K)`.
- Con intermediario: `PE-RAN (en R/E) → [TX] → ATN/ACSR → [TX] → POP (R6K)` (el ATN/ACSR está en la R/E o en un POP intermedio).
El transporte del medio (MW, FO) no es parte de zt-nms hoy: vendrá de Neo4j (ADR-007) y se une por el nemónico.
**Decisión:**
- Tipos de sitio por defecto: **RE**, **POP**, **NOC**, **DATACENTER**, además de los de ADR-037 (CORE, AGREGACION, RAN-4G, RAN-5G,
  TRANSPORTE, ACCESO). La lista es dato editable (`pop_type`); la migración 0015 agrega los que falten y nunca borra.
- Un sitio de tipo RE y uno de tipo POP son la misma entidad (`site`, con nemónico único); lo que cambia es el papel: en una RE se
  concentran PE-RAN y transporte, en un POP hay equipos de acceso. Los servicios lógicos (MPLS/VPN) siguen sin pertenecer a un sitio.
- Dónde viven los equipos: PE-RAN → RE; R6K → POP; ATN/ACSR → cualquiera. Por eso la extracción del nemónico desde el hostname es una
  regla por vendor/rol (datos editables, `nemonico_rule`) y no una constante: para un PE-RAN el hostname no lleva el POP y el dato
  viene de una columna externa (ADR-037).
- La cadena de conexión (qué PE-RAN alimenta a qué POP, por qué transporte) se modela con vecindades LLDP y, más adelante, con el grafo de
  transporte de Neo4j; no se infiere del tipo de sitio.
**Consecuencias:** migración 0015 (tipos + reglas); la UI muestra el tipo y permite filtrarlo; la importación asigna el tipo solo si el
archivo lo trae (nunca lo inventa).

## ADR-041 · 2026-11-13 · aceptada · Enlaces inferidos de la descripción de las interfaces (kind `descriptor`)
**Contexto:** hay equipos (o vendors/roles enteros) que no dan LLDP, y sin vecinos no hay topología. Los operadores suelen nombrar los
puertos por lo que hay al otro lado («UPLINK a ZZ901»). ADR-033 fija que el LLDP se descubre solo por CLI; esto no es LLDP.
**Decisión:**
- Para los nodos **sin vecinos LLDP activos** (ni vistos por ellos ni como extremo remoto de otro), se leen el `ifAlias` y el `ifDescr` que
  el discovery ya guardó en `node_component` (no se consulta nada a la red) y se buscan tokens con el patrón `ZTNMS_DESCRIPTOR_PATTERN`
  (grupo 1 = candidato; por defecto letras+dígitos). Un candidato solo cuenta si es el **nemónico de un POP que existe**.
- Se crea un enlace en `topology_link` con `kind = 'descriptor'` y `confidence` < 1 (alias 0,5; descr 0,3; LLDP = 1 por definición), con
  el texto original como `evidence`. Si el POP tiene un solo nodo el extremo es ese nodo; si tiene varios, el enlace llega hasta el POP.
- Nunca se enlazan: puertos que nombran dos POPs distintos (ambiguos), el propio POP del nodo, loopbacks y tokens que no son un POP.
- **LLDP manda:** en cuanto el nodo (o su vecino) tiene LLDP activo, sus enlaces inferidos se borran, y un enlace inferido no se dibuja entre
  dos nodos que LLDP ya une. Son datos derivados: se recalculan (etapa `descriptors` al incorporar, y cada `ZTNMS_DESCRIPTOR_EVERY_S`).
- Se dibujan distinto (violeta a trazos, POP como hexágono) y se pueden ocultar; el panel dice que es una inferencia, con su confianza y su texto.
- Configurable: `ZTNMS_DESCRIPTOR_PATTERN` (validado: sin cuantificadores anidados), `ZTNMS_DESCRIPTOR_FIELDS`, `ZTNMS_DESCRIPTOR_EVERY_S`.
**Consecuencias:** migración 0018 (`topology_link`); una etapa nueva (`descriptors`) en el módulo `topology`; el validador no usa estos enlaces
(solo LLDP, que tiene evidencia de ambos extremos). Un alias desactualizado produce un enlace falso: por eso la confianza baja y la leyenda.

## ADR-042 · 2026-11-14 · aceptada · M9 — Self-Health: el nodo interno `zt-nms-self` y el módulo `selfhealth`
**Contexto:** el operador debe ver si el propio zt-nms está sano (poller, base de datos, traps, discovery), con las mismas series, gráficas y
motor de alertas que usa para la red, sin agente externo, sin Prometheus/cAdvisor y sin tocar la API de Docker.
**Decisión:**
- **Un nodo interno** `zt-nms-self` (`node.origin = 'internal'`, IP de loopback `127.0.0.254`, sitio oculto `zt-nms-self`) y sus ítems
  (`catalog_item.oid = 'internal:<métrica>'`, `monitored_item.origin = 'internal'`), alimentados por código y escritos en las **mismas
  hypertables** (`sample`). No es un nodo de red: listas, conteos, exportaciones, topología, búsquedas, chequeo de estado, rediscovery y el
  poller lo excluyen (`origin <> 'internal'`).
- **Módulo nuevo `selfhealth`** (worker `collector`, una pasada por minuto; después la pestaña «Sistema» y `/api/v1/system/health`).
  Entra en la lista de fábrica de `ZTNMS_MODULES`, a continuación de `topology`.
- **Procesos separados, memoria no compartida:** poller, worker y trapd son contenedores distintos, así que el colector lee lo que esos procesos
  ya dejan en la base: `poller_cycle` (poller) y la nueva tabla `system_stat` (`zt-trapd` escribe una fila por minuto con sus contadores).
- **Métricas** `system.<subsistema>.<nombre>` (poller, db, trapd, discovery). Definiciones que difieren de la literalidad del pedido: «tareas
  activas» = etapas de incorporación + importaciones en curso; «pool de conexiones» = conexiones a la base frente a `max_connections`;
  «queries lentas» = consultas activas de más de 1 s en el momento de la pasada (sin `pg_stat_statements` no hay histórico del último minuto).
- **Alertas:** el atraso del poller (`system.poller.lag_cycles` > 2) usa una regla por defecto del motor de alertas, ligada al nodo interno; los
  otros tres avisos (pico de inalcanzables, presión del pool, trapd en silencio) son **eventos** con anti-rebote.
**Consecuencias:** migración 0020 (`system_stat`); `ZTNMS_MODULES` de fábrica cambia (el instalador lo actualiza solo si seguía en el valor de la
versión anterior; en un `.env` personalizado hay que agregar `selfhealth` a mano: `make check-env` imprime la línea).

### ADR-042 · adenda 2026-11-25 · Cierre de las excepciones de M9

**Decisión (tomada sin consulta; revisable).**
1. **Cola NOTIFY: cerrada.** Nueva métrica `system.db.notify_queue_pct` (`pg_notification_queue_usage()`),
   visible en la tarjeta de base de datos y juzgada por `selfhealth.health`: advertencia sobre 5 %, degradado sobre
   20 % (una cola sana está cerca de 0 %; un oyente que dejó de leer la llena hasta que NOTIFY falla). No necesita
   agente ni servicio nuevo.
2. **Recursos por contenedor (CPU/RAM vía Docker stats o cAdvisor): aceptada como excepción permanente.** Razón: leerlos
   exige montar `/var/run/docker.sock` en un contenedor del producto (acceso equivalente a root del anfitrión) o
   añadir un servicio nuevo (cAdvisor), y ADR-042 fijó «sin agente, sin servicio extra, sin API de Docker». El producto
   ya muestra los recursos del host en Inicio. Quien necesite CPU/RAM por contenedor puede usar `docker stats` en el
   servidor o su propio cAdvisor/Prometheus fuera del producto. Se reabre solo si la operación lo pide con una
   alternativa que no requiera el socket de Docker.

## ADR-043 · 2026-11-14 · aceptada · M10 — Discovery por perfil más completo y selección masiva (políticas de monitoreo)
**Contexto:** al agregar un nodo el operador debe ver todo lo que tiene (MPLS, routing, entorno, alarmas, inventario) y poder elegir qué
monitorear por nodo, grupo o flota, sin listas de OIDs por tipo de equipo (ADR-024).
**Decisión:**
- **Discovery (10.1):** tablas nuevas en los perfiles, con el mismo sondeo inteligente (un GETBULK de 1 fila antes del walk; una tabla ausente
  se omite sin error). Estándar (`profiles/base/standard.yaml`): OSPF por área, LDP (entidad y peer), LSR (segmentos in/out y cross-connect),
  RT de VRF, BFD, e inventario ENTITY ampliado (hw/fw/sw, fabricante). Huawei: ventiladores, fuentes, alarmas activas, BGP por familia de
  direcciones, pseudowires. Cisco: `cbgpPeer2`, alarmas ENTITY, envmon (ventiladores, fuentes), pseudowires. Categorías nuevas `environment` y `alarms`.
- **Lo que NO se hace, a propósito:** el LSDB de OSPF no se recorre (tamaño sin cota; el contador de LSAs viene de la tabla de áreas); las alarmas
  Huawei activas son **componentes** (aparecen y desaparecen, no se muestrean) y las de Cisco una severidad enum; el inventario ENTITY se muestra
  desde los componentes `entity` (no es una categoría); BFD cuelga de MPLS; BGP de vendor usa métricas con otro nombre (`bgp.peer2_*`) para no
  duplicar `bgp.peer_state`. QoS, ARP/MAC y «recomendado según la flota» quedan fuera. No se agregaron reglas de alerta para las métricas nuevas.
- **Catálogo (10.2):** una página con todas las categorías colapsables (contador, ★ recomendados, «seleccionar todo» por categoría con un JS
  externo, sin scripts en línea), filtros rápidos (solo UP, con tráfico, ópticas con valores) e inventario/alarmas en solo lectura.
- **Políticas de monitoreo (10.3):** `monitoring_policy` + `monitoring_policy_rule` (una regla por categoría) + `monitoring_policy_binding`
  (vendor | pop | role | node). Distintas de `policy` (CÓMO/CUÁNDO recolectar). La regla es un conjunto **cerrado** de selectores
  (`select` recomendados/todos, solo UP, con tráfico, físicas, con valores) más un intervalo: ni OIDs ni nombres de métrica (el esquema los
  rechaza). Aplicar = crear `monitored_item` con `origin = 'policy'`; **nunca** toca lo que ya se monitorea ni lo que el operador apagó. El
  diálogo «Aplicar política» (HTMX) muestra una vista previa de cuántos ítems se activarían antes de confirmar y se abre desde el catálogo del nodo,
  la lista de nodos (selección múltiple, o el vendor / rol filtrado) y la lista de POPs. Auditado: `monpolicy.create|update|delete|apply|unbind`.
- **Re-discovery (10.4):** `ZTNMS_REDISCOVERY_INTERVAL_S` (defecto 86400, 0 = solo bajo demanda) es el valor de fábrica del planificador que ya
  existía en el worker de la cola de incorporación; una política con `rediscovery_hours` propio lo reemplaza. La diferencia agrupa interfaces
  (nuevas, ausentes, renumeradas, **renombradas** = mismo ifAlias con otro ifName), ópticas, VRF y peers BGP; las asociaciones de políticas
  activan SOLO lo descubierto en esa pasada; se guarda en el nodo («Último re-discovery») y se emite el evento `discovery.change`.
**Consecuencias:** migración 0021 (tres tablas); `ZTNMS_MODULES` no cambia (sin módulo nuevo); permiso `core.monpolicy.manage` (operador).

### ADR-043 · adenda 2026-11-25 · Alcance reducido de M10 para la V1 y tablas Huawei

**Decisión (tomada sin consulta; revisable).**
1. **Recomendación por flota: hecha** (`core/fleet.py`). Una métrica se recomienda en un nodo cuando al menos el 70 %
   de los demás nodos con el mismo perfil la monitorean, y solo si hay 3 o más pares con selección (menos es una
   anécdota). No es una lista por tipo de equipo (ADR-024): se calcula con las selecciones de la propia instalación.
   En el catálogo del nodo aparece la etiqueta «flota» y el botón «Activar recomendados por la flota».
2. **ARP/MAC: fuera de la V1.** Son tablas de alta cardinalidad (decenas de miles de filas en un agregador) cuyo
   recorrido periódico cuesta más de lo que aporta al monitoreo; su uso es la correlación L2/L3, que es una consulta
   bajo demanda y no un ítem del catálogo. Se retoma con una herramienta de consulta puntual, no con discovery.
3. **QoS: fuera de la V1.** Es específico de cada fabricante y no hay ninguna grabación ni MIB verificada; añadirlo sin
   datos sería inventar nombres. Entra cuando haya un walk real de un equipo con QoS.
4. **LSDB de OSPF: fuera de la V1.** La comparación OSPF de M13 trabaja con una captura guardada (JSON) y las
   adyacencias ya se descubren por la tabla de vecinos; el LSDB completo no se recorre.
5. **Tablas Huawei en SKIP: resueltas desde el texto de la MIB.** `HUAWEI-ENTITY-EXTENT-MIB`, `HUAWEI-ALARM-MIB`,
   `HUAWEI-BGP-VPN-MIB` y `HUAWEI-PWE3-MIB` no compilan con `pysmi`, pero su texto es ASN.1 legible. `make
   profiles-check` ahora resuelve las 7 tablas siguiendo los padres y los IMPORTS (`discovery/textmib.py`) y confirma
   OID de entrada y, de cada columna del perfil, el **nombre** del objeto (p. ej. `cpu=hwEntityCpuUsage`). Las 7 salen
   `OK (text)`. **Sigue sin verificarse contra un equipo real:** que el equipo responda con esas filas, el
   significado de los valores (escalas, `invalid`) y las tablas con el 10 % de equipos que difiere por versión.

## ADR-045 · 2026-11-14 · aceptada · M12 — Fuentes de datos externas configurables desde la web e integración Neo4j de solo lectura
**Contexto:** la red de transporte vive en un grafo Neo4j externo (2026.07, sin APOC: solo Cypher estándar) con sus propios lugares, hosts, puertos,
radios, enlaces y servicios. El ADR-007 y ARCHITECTURE §7 preveían un módulo `transport` configurado con variables `ZTNMS_NEO4J_*`. Este hito lo
reemplaza: la fuente se configura **desde la web** y vive en la base. En esta entrega se trabajó **solo contra un Neo4j de laboratorio con datos
ficticios**; ninguna dirección, credencial ni dato de un Neo4j real entró al repositorio, a los tests ni a la documentación.
**Decisiones:**
1. **Fuentes configurables desde la web.** Tabla `data_source` (migración 0023): tipo, nombre, URI, usuario, secreto **cifrado con Fernet**, mapa de esquema
   (JSON), TTL de caché, intervalo de sincronización, activa, último estado/fecha/error. Pestaña «Fuentes de datos» (solo admin): lista con estado
   (*conectada / sin respuesta / sin probar / desactivada*), alta y edición, «Probar conexión» (versión y nodos por etiqueta) y «Sincronizar ahora». El
   secreto no se muestra, no se registra y no entra al audit (solo `has_secret`); editar con la contraseña vacía conserva la guardada. Las rutas de
   escritura (`datasource.create/update/delete/test/sync`) están en el mapa de auditoría. **Las variables `ZTNMS_NEO4J_*` del ROADMAP ya no existen.**
2. **Extensible por tipo.** `registry.py` define el tipo de fuente (URI, validación, esquema por defecto, prueba); hoy solo `neo4j`. Zabbix y PRTG
   (M14) añaden un tipo; la lista, el formulario, el estado y la auditoría son los mismos. El CHECK de la tabla (`type IN ('neo4j')`) se ampliará con
   su migración. Un módulo nuevo, `datasources` (kind `source_adapter`), entra en la lista de fábrica de `ZTNMS_MODULES`.
3. **Solo lectura, en tres capas.** (a) Sesiones en modo `READ` y `execute_read`; (b) `assert_read_only` rechaza **antes de la red** cualquier sentencia con
   `CREATE/MERGE/SET/DELETE/REMOVE/DROP/LOAD/FOREACH…` y cualquier `CALL` salvo `dbms.components` (lo que está entre comillas o acentos graves no se
   revisa); (c) el código de la aplicación no contiene escrituras. La **única** escritura del repositorio es `lab/scripts/seed_neo4j.py`, que solo acepta
   destinos del lab, solo toca nodos `ficticio = true` y se niega si la base tiene otros. *Se descubrió probando contra el servidor real del lab que el
   modo de acceso es `"READ"` y no `"r"`: un doble de prueba no lo habría detectado.*
4. **Mapa de esquema.** Las consultas se arman desde un mapa (etiquetas, relaciones, propiedades y valores de clasificación de enlaces); por defecto, el del
   grafo descrito. Un grafo con otra etiqueta de sitio se configura sin tocar código (probado: remapear `Lugar`→`Site`, una propiedad y un tipo de
   relación). Como Cypher no admite parámetros en etiquetas, relaciones ni propiedades, **cada nombre se valida como identificador y se cita con acentos
   graves**; un mapa editado desde la web no puede inyectar Cypher (probado con `x) DETACH DELETE (n`, `A|B`, `ip}) //`). Los **valores** viajan siempre como
   parámetros; lo único interpolado es el tope de saltos del camino, un entero acotado a 1–30.
5. **Cruce con zt-nms.** POP ↔ Lugar por **nemónico**; nodo ↔ Host por **IP de gestión** (`ip`, y `ip_gestion` en los agregadores) y, si no, por **nombre**
   (`sys_name` o nombre mostrado, sin distinguir mayúsculas). Si no hay cruce es una respuesta («no se encontró»), no un error.
6. **Consultas** (`queries.py`): lugar y hosts de un lugar; vecinos recorriendo `TOPOLOGY_LINK` **y** la relación directa `RadioLink` en ambos sentidos;
   camino más corto entre dos hosts o dos lugares con tope de saltos, **solo enlaces físicos** (`link_types` RADIO/FO más `RadioLink`) y, como parámetro,
   también lógicos; radios de un host (vacío sin error si la marca no tiene slots); servicios de un host con su ruta ordenada por `route_id` y `hop`. Los
   `link_types` físicos y lógicos son datos del mapa, no código. Normalización al leer: nulos y cadenas vacías → `None`; listas que llegan como texto →
   listas; `lag_class` en minúsculas; `route_roles` como lista aunque llegue como texto.
7. **Diferencias por marca (microondas).** **Huawei y Ericsson** tienen Slot y Port y se conectan por `TOPOLOGY_LINK`. **Aviat** no tiene Slot ni
   `TOPOLOGY_LINK`: se conecta por la relación directa `RadioLink` entre hosts y usa `CONNECTED_BY_ALIAS` hacia Port y `HAS_SERVICE` hacia el servicio.
   Las consultas cubren ambas estructuras; los radios de una marca sin slots son una lista vacía y la UI lo dice. Un enlace de **doble banda**
   (MMOO + MMOO_BE entre los mismos sitios) aparece como dos enlaces. El tipo de equipo del microondas es nulo y se identifica por `tech`.
8. **Caché y degradación.** Tabla `data_source_cache` (PostgreSQL): TTL por fuente para las consultas en vivo y **snapshot** escrito por el worker cada
   `sync_interval_s` (prellena todos los POP con nemónico y todos los nodos de zt-nms, incluidos los «sin cruce»). Si la fuente no responde, se sirve la
   última respuesta guardada **indicando su antigüedad** (y si vino del snapshot); si no hay nada guardado, un aviso. Una fuente que acaba de fallar no se
   vuelve a consultar durante 30 s (las páginas no se acumulan esperando), y el cliente limita el reintento del driver (por defecto 30 s) a ~1 s. Sin
   fuentes, con fuentes desactivadas o con Neo4j caído el resto de zt-nms funciona igual: las secciones muestran un aviso.
9. **Vistas y API.** Página del POP: «Transporte (grafo externo)» (equipos, enlaces con tecnología, tipo y marca físico/lógico, camino hacia un sitio elegible con
   tope de saltos y opción de incluir lógicos). Detalle del nodo: «En el grafo externo» (Host cruzado, vecinos, radios, servicios con su ruta). Se cargan por
   HTMX, así que la página no espera a la fuente. API: `GET /api/v1/pops/{nemonico}/transport`, `GET /api/v1/nodes/{id}/graph` y
   `GET /api/v1/datasources/health` (503 solo si una fuente activa no responde). Todo texto del grafo se escapa (probado con `<script>`).
**Qué se verificó con qué:** todo con el **grafo ficticio** de `zt-lab-neo4j` (`neo4j:2026.07-community`, 15 lugares, 43 hosts, tres cadenas de microondas
—Huawei, Ericsson y Aviat—, doble banda, ATN/R6K/PE-RAN, enlaces lógicos y físicos, 5 servicios con ambos `route_roles`, nulos y vacíos). Reproduce la
**estructura y los valores observados** que se describieron, no el grafo real: que las consultas devuelvan lo mismo sobre los datos reales (nombres de
propiedades en hosts atípicos, tamaño, rendimiento del camino más corto con miles de nodos) **no está verificado**. Las consultas con APOC ni se usan ni
se probaron.
**Queda fuera (M13 y después):** impacto y correlación con MPLS (ruta end-to-end IP + TX, análisis de corte combinado); mostrar el estado/alarmas de los
equipos TX junto a cada salto (necesita los equipos como nodos monitoreados); rutas alternativas y redundancia (el camino devuelve uno solo);
`shortestPath` sobre el grafo real puede ser caro con topes de saltos altos (medir allí antes de subir el tope por defecto, 12); varias fuentes del mismo
tipo se muestran una por una, sin fusionar; el cruce por `chassis_id`/`lldp_sys_name` y por nemónico del host (no se usan hoy); tipos Zabbix y PRTG (M14).
**Consecuencias:** dependencia nueva `neo4j` (driver oficial); migración 0023 (`make migrate`); módulo `datasources` en `ZTNMS_MODULES`; servicio de lab
`zt-lab-neo4j` (puertos solo en 127.0.0.1); `ModuleManifest.extra_api` (un módulo puede colgar rutas REST de varios prefijos, aquí `pops` y `nodes`).

## ADR-046 · 2026-11-14 · aceptada · Mapa de POPs (Leaflet + OpenStreetMap) y coordenadas de respaldo desde el grafo externo
**Contexto:** el operador quiere ver los POP sobre un mapa de Chile. Los POP que vienen del grafo externo (ADR-045) no tenían coordenadas locales,
aunque su «Lugar» las tiene (`latitud`/`longitud` en el mapa de esquema).
**Decisiones:**
1. **Pestaña «Mapa»** junto a «POPs» (`/inventory/pops/map`; datos en `/inventory/pops/map.json`). Un punto por POP con coordenadas (popup con nemónico,
   nombre, comuna y origen de las coordenadas); **los POP sin coordenadas se listan aparte** (con su total), nunca se omiten en silencio. Fase 1: solo
   puntos; los enlaces/topología sobre el mapa quedan para una fase 2.
2. **Coordenadas de respaldo.** Al sincronizar una fuente, la latitud/longitud del Lugar se copia al POP con el mismo nemónico **solo si el POP no tiene
   coordenadas o tiene las heredadas antes** (`site.attrs["coords_source"] = "datasource:<fuente>"`). **Las coordenadas de un operador nunca se pisan**:
   las que no llevan esa marca son suyas, y si el operador cambia a mano unas heredadas, la marca se borra y pasan a ser suyas (guardar el formulario sin
   cambiar las coordenadas no las convierte en manuales). Se toleran los valores raros del grafo: texto con coma decimal se convierte; fuera de rango,
   NaN o `(0, 0)` se tratan como «sin coordenadas»; el grafo que pierde unas coordenadas no borra las ya heredadas. Sin migración (usa `attrs`).
3. **Leaflet 1.9.4 vendorizado** (BSD-2; hash en `VENDOR.md`, verificado por el test existente; idéntico en jsDelivr y unpkg). Los POP se dibujan como
   `circleMarker` (vectoriales, canvas para miles de puntos): no hace falta ninguna imagen de Leaflet. Todo texto del servidor entra por `textContent`.
4. **Excepción acotada a «la web no carga nada de internet».** Las **teselas de OpenStreetMap** son imágenes que descarga el **navegador del operador**
   (no el servidor), configurables con `ZTNMS_MAP_TILE_URL` (por defecto OSM, sin API key; **vacío = sin mapa base**, solo los puntos). La CSP añade ese
   único host a `img-src` (nada más cambia: sin scripts ni estilos externos). Sin internet en el navegador, el mapa muestra los puntos con un aviso. Cada
   vista del mapa envía a ese servidor de teselas la IP del navegador y la zona que mira: quien no lo quiera, deja la variable vacía. La atribución a
   OpenStreetMap se muestra en el mapa. **Referer:** los servidores de OSM rechazan con 403 las teselas sin `Referer` y la política de la app
   (`Referrer-Policy: same-origin`) no envía ninguno a otros sitios; las teselas llevan `referrerPolicy: "origin"` (solo el origen, sin ruta), sin tocar la
   política global. Si un proveedor rechaza igualmente ese origen, se cambia `ZTNMS_MAP_TILE_URL` (otro proveedor o teselas propias).
**Sin verificar:** el mapa **no se vio en un navegador** (la VM no tiene): se probaron los datos, la página, los archivos servidos y la CSP, no el
dibujo de Leaflet bajo esa CSP. Las coordenadas del grafo real no se han visto (el lab ficticio sí las trae).

## ADR-047 · 2026-11-14 · aceptada · Simplificación de POP y Nodo: lo esencial a la vista, importación única y capa de transporte desacoplada
**Contexto:** a lo largo de los hitos se acumularon campos y pantallas, y el modelo debe calzar con la red real (un **Sitio/POP** identificado por un código
corto como `ZZ902`, que no tiene equipo propio; **Nodos** —R6K, ATN/ACSR, PE— todos al mismo nivel; la **capa de transporte** como enriquecimiento aparte). La
revisión se hizo leyendo el código y la base, campo por campo.
**Diagnóstico (qué usa cada campo):**
- **POP.** Usados: nemónico (clave de todo), nombre, coordenadas (mapa), perfil SNMP del POP, método/puerto CLI y lista de credenciales CLI (herencia
  nodo → POP → por defecto), política por POP. **Solo informativos:** región (filtro de la API y exportación), comuna y dirección (buscador y popup del
  mapa). **Tipo:** solo se muestra y filtra; ninguna política, reporte, topología ni validador lo lee.
- **Nodo.** Usados: IP (clave), POP, rol (políticas por rol, selección de monitoreo, credencial por rol, filtros), perfil SNMP, método/puerto CLI. Descubiertos
  (no editables): vendor, familia, modelo, SO, release, plataforma, sysObjectID, sysDescr. La pista de vendor/modelo solo avisa si lo descubierto no coincide. Un nodo
  **no tiene coordenadas**: se ubica por su POP.
- **Rol** (`PE`, `P`, `agregacion`, `acceso`, `transporte`, `otro`) ya cubre las tres familias de la red real sin jerarquía entre ellas (agregación = R6K, acceso =
  ATN/ACSR, PE = PE). El código no impone jerarquía entre roles.
**Decisiones (las tres fases se aplicaron juntas):**
1. **Fase 1 — pantallas.** El formulario de POP muestra lo esencial (nemónico, nombre —opcional, por defecto el nemónico—, tipo, latitud y longitud); región, comuna,
   dirección, perfil SNMP, CLI y lista de credenciales CLI van en «Avanzado» (colapsado, abierto si el POP ya tiene datos ahí). La lista de POPs muestra nemónico,
   nombre, tipo, coordenadas (con «· grafo» si vienen de una fuente) y nodos; región, comuna, dirección y la herencia SNMP/CLI están a un clic (`?cols=all`). El alta
   y la edición de nodo piden IP, POP, rol y perfil SNMP; nombre, nombre del perfil, acceso CLI y pistas de vendor/modelo van en «Avanzado». No se eliminó funcionalidad.
2. **Fase 2 — importación única.** «Importar» (antes «Alta masiva») sirve para **nodos** y para **solo POPs**, pegando o subiendo CSV/Excel. «Sitio» es **siempre el
   nemónico** del POP (se sigue aceptando el nombre en las listas viejas). Con encabezado, una fila puede traer `tipo`, `lat`, `lon`, `pop_nombre`, `region`, `comuna` y
   `direccion_pop`; las coordenadas pueden venir en una **segunda carga** (modo solo POPs). **Corregir coordenadas** en masa: casilla «sobrescribir las coordenadas»,
   con vista previa «actual → nueva»; sin ella nunca se pisa lo que el POP ya tiene, salvo las coordenadas heredadas de una fuente (son un respaldo: las del archivo
   siempre las reemplazan). Se tolera coma decimal y signo menos unicode; un punto válido fuera de Chile solo agrega una nota (¿latitud y longitud invertidas?).
   La **exportación de POPs** trae el nemónico y usa los encabezados que la importación reconoce: se puede exportar, editar en Excel e importar de nuevo.
3. **Todo nodo pertenece a un POP.** Se eliminó el sitio de reserva `SIN-POP`: una fila de nodo sin POP queda **inválida** en la vista previa (con el motivo), no se
   crea en un sitio comodín. El alta individual ya lo exigía. Los nemónicos «provisionales» solo existen en datos antiguos (los generó la migración 0014 a partir
   de los nombres de sitios previos); el código nuevo no los crea y la pantalla los sigue marcando.
4. **Tipo de POP = tipo de SITIO.** La migración 0024 deja los tipos de sitio del ADR-040 (R/E, POP, NOC, DATACENTER) y quita los que nombraban un rol de equipo
   (core, agregación, RAN 4G/5G, transporte, acceso) **solo si ningún POP los usa**; el rol de equipo ya vive en el nodo. El tipo ahora tiene un efecto visible: el
   **borde del punto en el mapa** (R/E, NOC y data center) con su leyenda y su línea en el popup. La cadena «PE-RAN en R/E → transporte → POP» del ADR-040 sigue sin
   implementarse como topología: queda para M13.
5. **La capa de transporte es independiente de POP/Nodo y de Neo4j.** Un **contrato** (`registry.TransportAdapter`: `pop`, `node`, `overview`, `path`, con las formas
   de respuesta documentadas) separa lo que zt-nms muestra (página del POP, del nodo, mapa, respaldo de coordenadas) de quien lo aporta. Neo4j es una implementación
   (`Neo4jTransport`); las vistas (`transport.py`) ya no mencionan Neo4j y usan el adaptador del tipo de cada fuente (un tipo sin adaptador, p. ej. un importador
   de inventario, se ignora para transporte). `data_source` no tiene claves a POP ni Nodo: la procedencia es un texto (`attrs.coords_source = datasource:<nombre>`).
   La migración 0024 quita el CHECK que limitaba `data_source.type` a `neo4j`: la lista de tipos vive en el código. Un test registra un tipo ficticio (no Neo4j) y
   comprueba que alimenta la sección del POP, la API, el mapa y la copia de coordenadas sin tocar nada más.
**Qué se verificó con qué:** todo con datos sintéticos y el grafo ficticio del lab; la importación con archivos de prueba (nunca datos reales de la empresa). No se
probó con un volumen real de 6.500 nodos y 8–10 mil POP (la importación de 10.000 filas tiene su prueba aparte, `make test-volume`).
**Queda fuera:** la cadena de conexión R/E → POP como topología (M13); mover/borrar tipos de POP desde una pantalla (hoy por la API de tipos); coordenadas por nodo
(no se hacen: el nodo hereda las de su POP); una segunda fuente de transporte real (el contrato está listo, falta el adaptador).
**Consecuencias:** migración 0024 (`make migrate`); la lista de menú «Alta masiva» pasa a «Importar»; el formato pegado sin encabezado no cambia.

**Adenda ADR-047 (2026-11-15) · ítems por OID del operador.** Migración 0026: `catalog_item.origin` (`discovery`/`custom`) y `batch_custom_item`.
Es zero-template: el OID lo escribe el operador para un lote o un nodo; ninguna política ni perfil guarda OIDs por tipo de equipo. Se aplica solo
donde el catálogo descubierto no tiene la categoría que cubre (`procesos` y `eigrp` siempre). La categoría `custom` no es una parte del discovery,
así que no está en el enum de políticas. Probar la lectura es un GET de solo lectura contra un nodo del lote.

**Adenda ADR-047 (2026-11-15) · umbrales de alerta por lote.** Migración 0027: `alert_rule.scope_kind` acepta `lote` y `alert_rule.scope_value` guarda el
código del lote (el lote es texto; `scope_id` es entero). Capas: defaults < dispositivo < vendor < global < **lote** < nodo < ítem. El lote de un nodo es
`attrs.import_batch`. La lista de métricas es la de las reglas incorporadas (cerrada: no se inventa ninguna). Definirlos requiere el permiso `alerting.rules`.

**Adenda ADR-047 (2026-11-15) · tipo de nodo sugerido por el perfil.** La familia de un perfil puede declarar `node_type` (p. ej. ATN en `huawei-vrp.yaml`); solo
donde el perfil está seguro (R6K, ACSR y PE quedan sin sugerencia hasta que el operador defina el mapa). Tras la identificación, si el nodo **no tiene tipo**, se rellena
y se marca `attrs.tipo_source = auto`; un tipo elegido por el operador (o sin origen) nunca se pisa, y editar el tipo en la pantalla lo marca `manual`. El rol no se toca.
Si la identificación falla, no se escribe nada ni se bloquea el alta. Aplica igual a la importación masiva (misma etapa).

**Adenda ADR-047 (2026-11-15) · «Qué monitorear» en el nodo individual.** Se reutilizan, sin duplicarlos, la tabla de categorías (`_monpolicy_rules_table.html`) y, extraídos de la
vista previa, `_coverage_table.html` y `_oid_item_form.html`. La cobertura del nodo sale del catálogo real (`capabilities.node_coverage`), no de los perfiles. Guardar escribe
`attrs.monitor_rules` y activa con `apply_node_categories` (igual que la importación). Rutas del módulo `discovery`, rol operador, auditadas (`node.monitor`, `node_item.test`, `node_item.create`).

**Adenda ADR-047 (2026-11-15) · reglas de tipo por modelo (PE, ACSR).** Una familia puede declarar `node_types: [{type, match}]` (primera regla que coincide) cuando es más ancha que los modelos que el operador mapea a un tipo.
`huawei-vrp.yaml`: PE para NetEngine 8000 M8/M14 (`NetEngine 8000 M(8|14)`, M8 visto en una grabación real) y para todo NE40E (`\bNE40E` en el sysDescr; un CX600 queda sin tipo y un NE40E-X8/X16 también recibiría PE);
familia nueva `acsr` (`\bACSR\s?\d{4}`, **`validated: false`**: patrón supuesto, sin sysDescr real). La grabación real `vrp_ne.snmprec` (en realidad un CX: su sysDescr no trae modelo) no recibe tipo. R6K sin tocar.
Mismo criterio que ATN: solo rellena un tipo vacío, marcado `auto`, y nunca pisa lo que puso el operador.

### Adenda ADR-047 — Borrado de nodos y POPs (pieza A, 2026-11-15)
- Borrado **físico** con vista previa de impacto (`core/deletion.py`): ítems de catálogo con su histórico, componentes, interfaces, vecinos LLDP, **alertas y eventos del nodo**, reglas de alerta de ese nodo o de sus ítems, enlaces CLI y vínculos de política al nodo. Queda el registro de auditoría (`node.delete`, `site.delete`, con el estado anterior). Sin migración. El nodo interno (`zt-nms-self`) no se borra.
- Permisos: un nodo, rol operador (pantalla de confirmación); borrado masivo (selección de la lista de nodos) y borrado de POP, solo administrador.
- Confirmación escrita (teclear la cantidad) desde 20 nodos (`CONFIRM_THRESHOLD`).
- POP con nodos: por defecto se **mueven a otro POP**; «borrar también los nodos» es opción explícita. El POP sin nodos se borra directo. El borrado por API (`DELETE /api/v1/pops/{nemonico}`) sigue negándose si tiene nodos.

### Adenda ADR-047 — Ítem por ítem en «Qué monitorear» del nodo (2026-11-15)
- En la ficha del nodo cada categoría se expande y lista los ítems **reales** del catálogo del nodo (nombre, ★, origen), con una casilla por ítem; marcar o desmarcar actúa al instante y se audita (`node.monitor_item`). Es una capa sobre lo existente: **sin migración**, `monitoring_policy` y `monitored_item` no cambian.
- La diferencia con la regla guardada se guarda en `node.attrs.monitor_overrides = {include, exclude}`, por **métrica + instancia** (sobrevive al re-descubrimiento). Un ítem excluido que se monitoreaba **se desactiva** (se borra su `monitored_item`; el histórico queda); las reglas, los vínculos de política y el re-descubrimiento respetan las exclusiones; volver a lo que dice la regla borra la excepción.
- Las excepciones son del nodo y de su propio catálogo: no se agrega ninguna lista de métricas a las políticas (ADR-024). En la importación no hay catálogo todavía, así que ahí sigue categoría + selectores; el detalle fino se hace en la ficha del nodo.

### Adenda ADR-047 — Ítems por comando CLI (pieza C2, 2026-11-15)
- **Opción 1 (regla del ADR-011 intacta):** el ítem elige una **clave de la lista cerrada de comandos** de la familia del nodo (solo las que no piden parámetros) y una expresión regular que saca el valor de la salida: «valor» (grupo de captura 1, número o texto) o «contar» (cantidad de coincidencias). Nunca texto libre; para más comandos se amplía la lista en el perfil.
- **Sin migración:** es un ítem de catálogo `origin = custom` (categoría `custom`, clave `custom.<nombre>`) con `oid = ''` y `attrs.source = 'cli'` (`cli_key`, `cli_regex`, `cli_mode`). El historial y las reglas de alerta lo tratan como cualquier otro.
- **Carril propio en el poller:** un trabajo CLI por nodo, aparte del SNMP (una sesión SSH lenta no frena el SNMP del nodo ni cuenta en su `ZTNMS_POLLER_PER_NODE`); todos los comandos del nodo en UNA sesión de solo lectura (`run_commands`, sin una fila de auditoría por lectura); máximo `ZTNMS_POLLER_CLI_SESSIONS` (5) lecturas CLI a la vez; **mínimo 300 s** aunque el ítem diga menos; **tope de 10 ítems CLI por nodo**; una lectura CLI no cambia el estado del nodo (UP/DOWN sigue siendo del SNMP). Un fallo queda en el propio ítem («el comando falló…», «la expresión no encontró nada…»).
- **Regex:** hasta 200 caracteres, sin repeticiones anidadas ni referencias hacia atrás, y se aplica sobre como máximo 200 000 caracteres de salida. Es una defensa heurística, no una garantía formal contra toda expresión lenta.
- **Probador:** con una salida pegada no se toca el equipo; sin ella se corre el comando una vez (solo lectura, auditado `cli.run`). Quedan auditados `node_item.cli_test` y `node_item.cli_create`.
- **Fuera de esta etapa:** ítems CLI en la importación por lote, comandos con parámetros (p. ej. una interfaz) y alertas propias para estos ítems más allá de las reglas por clave de métrica.
- **Importación:** la tabla «Qué monitorear» del alta masiva muestra, por categoría, «qué suele traer» (lo que dicen los perfiles: estándar y por vendor, con ★), solo informativo; el catálogo real de cada nodo aparece tras su discovery.

### Adenda ADR-047 — Vocabulario cerrado de «capacidades» en «Qué monitorear» (2026-11-15)
- **Decisión:** cada categoría del catálogo tiene una lista fija de opciones en español simple (`core/expected.py`; aprobada como `docs/plans/capacidades-borrador.md`): p. ej. «Salud del nodo» = CPU, RAM, Temperatura, Voltaje, Velocidad de ventiladores, Uptime. Cada opción nombra las métricas que la cubren. La lista se muestra **siempre igual**, en la importación, en la ficha del nodo y en las políticas; el estado de cada opción lo decide lo que hay detrás.
- **Por qué no rompe el ADR-024:** el vocabulario no tiene OIDs ni listas por equipo; es la misma lista para todos, como ya lo son las categorías. Una regla solo dice «CPU y RAM»; cada nodo aporta lo que su propio catálogo tiene detrás de esas palabras. Los perfiles siguen diciendo CÓMO leer un equipo y `Policy` sigue sin campos de métricas (`tests/unit/test_zero_template.py`). Un test (`test_expected.py`) exige que toda métrica citada la produzca algún perfil.
- **Regla:** `Match.only` (lista de claves del vocabulario; solo claves conocidas, nunca métricas ni OIDs; JSON, sin migración). `only = None` = regla anterior (los ★ recomendados por ítem); con lista, solo activan los ítems cubiertos por esas opciones, y los de fuera del vocabulario solo si se marca «otros de esta categoría» (`select = all`). Las reglas guardadas siguen valiendo sin tocarse. El formulario manda una casilla por opción (`pick_<categoría>_<opción>`) y `picks_<categoría>` para distinguir «ninguna» de «formulario antiguo».
- **Estado por opción:** en la **ficha** sale del catálogo real del nodo («lo tiene», cuántos ítems y el valor leído en el discovery o el último del poller; no es una lectura en vivo) o «no disponible por SNMP estándar en este nodo», con los enlaces al ítem por OID y por comando CLI. En la **importación** no hay catálogo todavía: el estado es qué perfiles describen la opción («lo describen: Huawei, equipos SNMP estándar…») o que ninguno la cubre. LLDP se lee por CLI (ADR-033).
- Las casillas por ítem de la ficha (ADR-047, adenda anterior) siguen como el detalle por instancia.

## ADR-048 · 2026-11-16 · aceptada · Estado de sitio e impacto (pieza D, M13 parcial)
- **Contexto:** el operador ve nodos uno a uno; con 8-10 mil POPs necesita ver el estado por sitio. D se aprobó en tres partes: D1 estado de sitio, D2 estado del equipo junto a cada salto de transporte, D3 impacto de un nodo (LLDP).
- **D1 (hecha):** `core/site_status.py` agrega, por POP, `node.mon_status` y las alertas abiertas de sus nodos; no consulta la red ni el grafo externo y no guarda nada (sin migración; dos consultas agrupadas sea cual sea el número de POPs; el nodo interno no cuenta).
- **Regla (aprobada por el operador):** solo cuentan los nodos medidos (`up`/`warning`/`down`); los sin monitorear se cuentan aparte y no hacen ver sano ni roto al POP. **Caído** = todos los medidos caídos; **Parcial** = alguno caído, no todos; **Con alertas** = ninguno caído pero alguno en warning o con una alerta abierta; **OK**; **Sin datos** (hay nodos, ninguno medido); **Sin nodos**.
- **Dónde se ve:** columna «Estado» de la lista de POPs (con el desglose en el tooltip), estado en el popup del mapa y casilla «Colorear por estado» (por defecto el color sigue indicando el origen de las coordenadas; el borde, el tipo).
- **Límite:** el estado es tan fresco como el poller; un nodo que nunca se midió no cuenta como sano. No se vio en un navegador.
- **D2 (hecha):** cada equipo del grafo externo (equipos del POP y saltos de un camino) muestra cómo lo ve zt-nms (`transport.host_states`): se cruza con los nodos propios por IP (`ip` o `ip_mgmt`) y, si no, por nombre (contra `sys_name` o el nombre del nodo) solo cuando exactamente un nodo lo tiene. Estado = `mon_status` del nodo + alertas abiertas; un equipo que no es nodo de zt-nms sale como «no está en zt-nms» (nunca como sano) y uno sin monitorear como «sin monitorear». Dos consultas por vista, solo lectura, sin migración; si falla, la sección se muestra sin estados. La API `/api/v1/pops/{nemonico}/transport` añade `monitoring` a cada equipo. Probado con el grafo ficticio del lab.
- **D3 (hecha, ver abajo):** empezó solo con el impacto de un nodo vía enlaces LLDP; el de un enlace de transporte espera datos reales del grafo.
- **D3 (hecha):** `core/impact.py` + pantalla «Impacto si cae» (`/m/topology/impact/{id}`, enlace desde la ficha del nodo) y `/api/v1/topology/impact/{id}`; solo lectura, sin migración ni dependencia nueva (recorrido por anchura propio, sin `networkx`). Usa **solo los enlaces LLDP activos** entre nodos de zt-nms (los inferidos por descripción, los de transporte y el grafo externo quedan fuera; un enlace «perdido» no cuenta como ruta alterna). **Aislado** = tenía camino a la referencia y sin el nodo ya no. Referencia = los nodos PE con enlaces (rol o tipo PE); sin PE usables, el grupo conectado más grande, y la pantalla lo dice; sin enlaces conocidos no se calcula nada. Lista los nodos aislados agrupados por POP, los que pierden un vecino pero siguen conectados, cuántos nodos no se pueden juzgar (sin enlaces) y cuántos ya estaban sin camino. **Límite:** un enlace que LLDP no descubrió no existe para el cálculo, así que puede exagerar el impacto. El impacto de un enlace de transporte espera datos reales del grafo.

## ADR-050 · 2026-11-16 · aceptada · Identidad SSH de los equipos
- **Problema:** `known_hosts=None` aceptaba cualquier clave: un tercero podía hacerse pasar por el equipo y capturar la contraseña CLI.
- **Decisión:** una clave solo es **verificada** (`trusted`) si alguien comprobó su huella SHA256 por una vía confiable (inventario, verificación independiente, aprobación tecleando la huella); lo que una conexión observa es **pendiente** (`pending`) y nunca se confía por sí mismo. Tabla `ssh_host_key` (migración 0028, aditiva; no confía en nada por sí sola).
- **Dónde se aplica (un solo punto):** `cli.service` (`prepare` carga las huellas y el modo desde la BD; `execute` verifica sin BD; `finish` persiste observaciones, eventos y alerta). Lo atraviesan la consola web, el probador de ítems, los ítems CLI del poller, el discovery y LLDP; va **debajo** del guardia de comandos (lista cerrada, solo lectura) y no depende de perfil ni modelo (Zero Template).
- **Cómo:** `SshTransport.open` lee la clave del equipo **sin autenticar** (`get_server_host_key`), decide por la huella y conecta **fijando** el login a esa clave (`known_hosts=([clave],…)`, tipo de clave verificado): una clave que cambie entre las dos conexiones detiene el login antes de autenticar (`unstable`). Costo: un handshake extra por sesión CLI (los ítems CLI tienen mínimo de 300 s y LLDP se refresca cada 12 h).
- **Reglas:** (1) nodos e instalaciones nuevas: `enforce` (sin huella verificada no se envían credenciales); (2) un nodo con huella verificada **siempre** la exige: una distinta bloquea antes de autenticar, registra el evento `ssh_key_changed` y abre una alerta interna deduplicada por nodo y destino (`ssh-hostkey:<nodo>:<host>:<puerto>`, crítica); (3) `CliHostKeyError` no es un `CliAuthError`: **el fallback de credenciales solo ocurre tras verificar la identidad y ante un rechazo de autenticación**; (4) **transición** explícita y con fecha (máx. 90 días) que habilita un administrador para los nodos que ya existían y aún no tienen clave verificada: se conectan como antes y la clave queda pendiente (es una ventana de riesgo: aviso permanente con el número de pendientes y la fecha); los nodos nuevos no entran en ella.
- **Aprobación:** el administrador debe **teclear la huella** comprobada por otra vía y debe coincidir con la observada; la clave anterior pasa a `revoked` y la alerta se cierra. Una captura directa (`ssh-keyscan`, «Observar ahora») entra como `pending`. **Importación en lote** (CSV `ip_gestion,huella_sha256[,puerto]` o líneas `known_hosts`): el administrador **declara** el origen; un inventario/verificación independiente crea `trusted`, una captura directa solo `pending`; vista previa con nodo, IP de gestión, puerto y huella; auditoría con la fuente, el usuario y el hash del archivo.
- **Estado del nodo:** con SSH pendiente el discovery SNMP sigue; el CLI queda **«CLI pendiente de verificar»** (aparte del estado SNMP: lista, ficha y contador del lote de la importación) y LLDP queda *omitida* con el motivo «identidad SSH pendiente de verificar»; al verificar la clave se reintenta **solo** la etapa LLDP de esos nodos.
- **Pruebas:** un servidor SSH en proceso cuenta los intentos de autenticación: clave desconocida y clave cambiada = **cero intentos** (con dos juegos de credenciales configurados); clave que cambia entre la observación y el login = cero intentos; con la identidad verificada y la contraseña rechazada se prueba el siguiente juego (después de verificar); transición solo para nodos existentes; huella verificada exigida durante la transición; lectura real contra `zt-lab-cli` con su clave verificada (el simulador genera una clave nueva en cada arranque).
- **Fuera de alcance / pendiente:** Telnet (sin identidad; segmentación de gestión); `ntfy` para el cambio de clave; autorización de comandos en el equipo (AAA); varias claves de host con tipos distintos se juzgan por el tipo ya verificado. El simulador del lab no se registra solo: los tests registran su clave por la «vía confiable» del laboratorio (`tests/integration/cli_lab.py`).

## ADR-051 · 2026-11-16 · aceptada · Flujo de lotes: Importar → Descubrir → Elegir qué monitorear → Verificar muestras
- **Contexto:** incorporar lotes de 100 a 1.000 nodos sin activar a ciegas lo que cada equipo expone ni revisar nodo por nodo. Reutiliza `import_jobs` (tandas), el catálogo que guarda `discovery/stages.py` y las reglas de `monpolicy` (mismo `Match.only` del vocabulario de capacidades, ADR-047). Sin migración.
- **Importar:** la vista previa ofrece **«Importar y descubrir»** como acción principal y **«Descubrir y aplicar esta política automáticamente»** solo si se eligió una selección para el lote; «Solo crear los nodos» queda aparte. Sin `action` (clientes anteriores, API) se conserva el comportamiento de siempre.
- **Descubrir y revisar:** los nodos del lote llevan `attrs.import_review`. Mientras lo tengan, el discovery **guarda el catálogo** pero **ningún camino activa ítems nuevos**: se revisaron todos (política vinculada por alcance, las categorías con que se importó el nodo, los ítems por OID del lote y el modo de catálogo `auto`) en `discover_stage` y `catalog_stage`. Lo que ya se monitorea y las excepciones del nodo no se tocan. «Cerrar la revisión» quita la marca y los nodos vuelven a seguir las políticas.
- **Elegir por lote (`core/batch_review.py`, `/m/discovery/bulk/{lote}/review`):** el catálogo observado se agrupa por **capacidad** (vocabulario cerrado de `expected`; lo que no nombra ninguna va a «otros de esta categoría») y se filtra por POP, rol, familia y resultado del discovery (completo / parcial / falló / sin terminar). Por capacidad y nodo: **encontrada** (hay un ítem en su catálogo), **no observada** (no está y el discovery del nodo se **completó**) o **pendiente de verificar** (no está y el discovery fue parcial, falló o no terminó). La vista previa dice cuántos ítems y nodos se activarían (`monpolicy._plan`: respeta las excepciones y no cuenta lo ya monitoreado).
- **Activar:** `POST …/review/apply` aplica la selección sobre el **catálogo guardado**, en tandas de 100 nodos con commit por tanda, **sin consultar los equipos**; repetirla no duplica (`monitored_item.catalog_item_id` es único y `apply_rules` salta lo existente). Se audita (`batch.activate`). Un nodo con SNMP operativo y SSH pendiente se activa como los demás (su CLI queda «CLI pendiente de verificar» y LLDP pendiente por identidad, ADR-050).
- **Verificar (`…/results`):** cuenta los ítems activos de los nodos del lote como **esperando primera muestra** (sin muestra válida posterior a su activación), **midiendo** (`last_at ≥ created_at`) y **error de lectura** (`last_error`); cada contador abre su lista paginada (50 por página). Las brechas («No observada» / «Pendiente») abren la lista de nodos con el camino para cubrirlas (ítem por OID, comando CLI o script en el nodo, y las MIBs).
- **Escala:** con 1.000 nodos sintéticos (catálogo guardado, 70 % completo, 10 % parcial, 10 % fallido, 10 % sin terminar) la pantalla de revisión responde en ~0,4 s, la activación de 2.400 ítems en ~0,5 s y las listas paginadas en < 0,3 s.
- **Límites:** «no observada» es relativa al alcance del discovery de cada nodo (si el perfil no consulta una tabla, no la verá); la activación corre dentro de la petición (en tandas): para decenas de miles de nodos convendría un trabajo en segundo plano; el ítem por OID **de todo el lote** sigue en la vista previa de la importación (aquí solo por nodo).

## ADR-053 · 2026-11-16 · aceptada · Elegibilidad de cada clave CLI por uso
- **Problema:** la consola exigía `web`, los ítems aceptaban cualquier clave sin parámetros (incluida la del colector LLDP) y el discovery usaba la suya sin que nada lo dijera: la política estaba repartida entre las rutas y el servicio no sabía para qué se pedía una clave.
- **Revisión de lo que usa hoy cada flujo (47 claves en 10 perfiles):** **consola** (`/m/cli/nodes/{id}/run`): las claves del menú (`web`, las 47); **ítem** (probador de ítems y poller): las claves sin parámetros (38 hoy); **discovery**: solo `lldp_neighbors` (la clave con `parser`, 5 perfiles: cisco-ios, cisco-iosxe, cisco-iosxr, huawei-vrp, raisecom-ros). Nada más llama a `run_commands`/`prepare`.
- **Decisión:** `AllowedCommand.uses` ⊂ {`console`, `item`, `discovery`}. Sin declararlo se deriva del propio comando y **conserva lo que hoy está autorizado**: consola si `web`; discovery si un colector la interpreta (`parser`); ítem si no lleva parámetros **y ningún colector la interpreta** (el comando de un colector no es algo sobre lo que apuntar una expresión regular: `lldp_neighbors` deja de ofrecerse como ítem; sigue en la consola y en el discovery). Se puede ampliar o restringir en el perfil (`uses: [console, item, discovery]`); un comando con parámetros solo puede ser de la consola.
- **Dónde se aplica (un solo punto):** `cli.service.prepare`/`run_commands` reciben `use=` (obligatorio, sin valor por defecto) y llaman `CliSpec.check_use` **antes** de resolver credenciales y de abrir cualquier conexión: una clave fuera de la lista, o no autorizada para ese uso, no llega al transporte. Consola, probador de ítems, poller y LLDP pasan su uso; una clave retirada del perfil deja de ejecutarse aunque un ítem antiguo la referencie (el poller lo registra como «comando rechazado»). Se mantiene la validación de interfaz contra el inventario del propio nodo.
- **Cierre de sesión:** el `quit` del perfil ahora también pasa por `guard_line` (antes se escribía directo); es lo único que se envía además de los comandos y del `session_setup` (solo quita paginación).
- **Pruebas:** un transporte simulado cuenta conexiones y registra cada línea enviada: la clave LLDP funciona desde el discovery (`screen-length 0 temporary`, `display lldp neighbor`, `quit` y nada más); desde un ítem se rechaza con **cero conexiones**, tanto por el servicio como por el poller con un ítem anterior; la consola la sigue ejecutando; una clave ordinaria sirve como ítem y se rechaza para el discovery; la clave retirada del perfil, cero conexiones. Sin migración.

## ADR-058 · 2026-11-17 · aceptada · Acceso web: red de gestión o proxy HTTPS
- **Decisión del usuario:** las instalaciones **nuevas** eligen cómo se accede a la web (interfaz de gestión o proxy HTTPS con cookie `Secure`); las **existentes** conservan su configuración.
- **Qué hay (sin migración ni cambio de código de la app):** `ZTNMS_WEB_BIND` y `ZTNMS_WEB_HTTPS` ya existían (la cookie de sesión y la de CSRF de login llevan `Secure` con `ZTNMS_WEB_HTTPS=true`). Nuevo: `install.sh --web-bind <IPv4>` y `--https-proxy` (implica `127.0.0.1` si no se da `--web-bind`), aplicados **solo en instalación nueva** (`web_access_env`, una sola llamada, dentro de la rama «nueva»); la actualización no toca esas claves. Sin opciones, el instalador deja `0.0.0.0`/`false` como hasta ahora y **advierte** que la web va sin cifrar.
- **Documentación:** `INSTALL.md`, sección «Acceso web» (tabla de opciones, ejemplos de Caddy y nginx, y el síntoma de `WEB_HTTPS=true` accedido por `http://`: el login no entra porque el navegador no devuelve la cookie `Secure`). Telnet a los equipos sigue sin identidad: segmentar la red de gestión.
- **Pruebas:** `test_web_access.py` (el bloque del instalador sobre una copia de `.env.example`: defecto, interfaz de gestión, proxy local y remoto, IP inválida rechazada, y que solo la rama de instalación nueva lo llama) y `test_web_cookie_secure.py` (`Secure` y `HttpOnly` con la marca; con la marca, el login por HTTP plano no entra, por HTTPS sí).
- **No hecho:** reparto de secretos por rol (`ZTNMS_SECRET_KEY` única) y la prueba de instalación/actualización con bundle real (`make test-install`/`test-upgrade` sin ejecutar).

## ADR-060 · 2026-11-18 · aceptada · Secretos por servicio
- **Qué necesita cada servicio** (revisado contra el código): `ZTNMS_DB_PASSWORD` lo usan todos los servicios de aplicación (la base y el respaldo tienen su propia entrada y no reciben nada más). `ZTNMS_SECRET_KEY` (descifra credenciales SNMP, CLI y de fuentes de datos) la usan **api** (credenciales, pruebas, fuentes), **worker** (discovery, chequeo de estado, sincronización), **poller** (lecturas SNMP y CLI) y **trapd** (resolución de la comunidad); **migrate** solo cambia el esquema y crea el primer admin: no la necesita. `ZTNMS_NTFY_TOKEN` solo lo usa el evaluador de alertas, que corre en el **worker**.
- **Cómo se entrega:** `.env` sigue siendo el único archivo que edita el operador y la clave **no cambia ni se mueve** (instalaciones existentes y restauraciones con su `.env` siguen igual). Lo que un servicio no necesita se le entrega **vacío** desde su `environment` en `docker-compose.yml` (anclas `x-no-key`, `x-no-ntfy`), que gana sobre `env_file`; vacío es el valor por defecto de la aplicación, así que no cambia su comportamiento. Resultado: `migrate` sin clave ni token; `api`, `poller` y `trapd` con clave y sin token; `worker` con ambos.
- **Guardia:** `tests/unit/test_compose_secrets.py` mantiene esa tabla y los `SecretStr` de `Settings` en paso: un secreto nuevo obliga a decidir quién lo recibe.
- **Comprobación operativa:** `ztnms check-secrets [--expect-snmp NOMBRE=COMUNIDAD] [--expect-cli NOMBRE=CLAVE]` descifra todos los secretos guardados con la clave del servicio (Fernet autentica cada token) e imprime solo conteos y `ok`/`mismatch`/`missing`; sale 0 (bien), 1 (fallos) o 3 (el servicio no tiene clave, por diseño en `migrate`). Útil tras actualizar o restaurar.
- **Probado** (bundle 0.12.0, servidor aislado): actualización 0.9.0 → 0.12.0 con una credencial SNMP v2c y una CLI guardadas **antes** de actualizar y un token ntfy falso en el `.env`: api, worker, poller y trapd las descifran con el mismo valor (`ok`), 0 fallos; el entorno real de cada contenedor muestra clave 1/1/1/1 y 0 en migrate, token solo en el worker. Instalación limpia + respaldo programado + restauración en un servidor vaciado con el `.env` guardado: los cuatro servicios descifran lo que trajo el respaldo.
- **No hecho:** una clave distinta por servicio (el cifrado es simétrico: quien descifra necesita la misma clave) ni secretos en archivos de Docker Secrets; Telnet sin identidad.

## ADR-063 · 2026-11-18 · aceptada · El sitio es un dato del nodo: Inventario → Nodos es la única operación
**Aclaración del usuario** (la operación de red es por nodos: `CSG-NOMBRE-ZL508` es un nodo del sitio `ZL508`). **Contradice decisiones anteriores y se aplica la aclaración:**
- **ADR-047** (importación única de «nodos o solo POPs», lista de POPs como pantalla propia, «Nuevo POP: un sitio planificado»): se retira del flujo la importación «Solo POPs planificados», la entrada «POPs» del menú y el alta independiente de sitios. El backend de ese modo (`mode=pops`) y la pantalla `/inventory/pops` **siguen existiendo** como herramienta avanzada («Sitios (avanzado)»): limpiar sitios vacíos de antes y editar los datos de un sitio. Los POP «planificados» ya registrados se conservan.
- **ADR-061** (borrado de POPs desde su lista; «Eliminar también los POPs que queden vacíos» apagada por defecto): la limpieza pasa a ser **automática**: la casilla viene **marcada** y un sitio que queda vacío al borrar o mover nodos se quita solo. La lista de sitios queda como mantenimiento.
- **ADR-037** (el POP es el sitio, en la UI se dice POP): la interfaz dice **«Sitio»**; la tabla `site`, el nemónico y `/api/v1/pops|sites` no cambian.
- **ADR-048** (estado de sitio: «caído» solo si todos sus nodos medidos lo están) no cambia; el hito M18 registra la futura vista de afectación por tecnología que además considerará la cobertura.
**Estructura reutilizada, sin migración:** `site` (nemónico, tipo, región, coordenadas, perfil SNMP, método/puerto CLI, cadena CLI, políticas, grafo externo) y `node.site_id` obligatorio no cambian; los datos existentes se conservan. Nuevo: `core/node_sites.py` (crear/mover a un sitio por nemónico y limpiar), `candidates.set_row_site` (corregir el sitio de una fila de la vista previa), `deletion.review_pops(protect_config=…)`.
- **Importación:** el sitio sale de la columna, de las reglas de nomenclatura existentes (`core/nemonico_rules.py`, editables) o del sitio por defecto; la vista previa muestra el resultado y su origen y permite corregirlo por fila o para todas las filas sin sitio (`POST /m/discovery/bulk/{lote}/rows/{id}/site` y `/sites`).
- **Nodos:** «Sitio» como columna, filtro, búsqueda y «Cambiar de sitio los seleccionados…» (vista previa con los sitios que quedarían vacíos; al confirmar se comprueba otra vez y se quitan solos). **No se quita automáticamente** un sitio con credenciales, acceso o políticas propias ni uno que el grafo externo liste con transporte (se informa «se queda» con el motivo): es la forma de no perder configuración.
- **Acceso y credenciales del sitio** se configuran desde la ficha del nodo («Acceso y credenciales del sitio»: perfil SNMP, método/puerto CLI y cadena CLI) y desde el lote al importar.
- **Pruebas:** `test_node_sites.py` (importación con sitio del archivo / por nomenclatura / corregido y asignado a todas, filtros y búsqueda, cambio masivo, borrado con limpieza, configuración y transporte conservados, sitio vacío anterior intacto), adaptación de las pruebas de pantalla, y el recorrido completo en Chromium (46 comprobaciones, `scripts/test_browser_excel.sh`: Nodos → importar Excel → columnas → vista previa con corrección → descubrir → elegir qué monitorear → verificar muestras → filtrar y cambiar de sitio → borrar sin limpieza posterior).

## ADR-070 · 2026-11-19 · aceptada · Identidad SSH por confianza en la primera conexión (reemplaza la aprobación tecleada de ADR-050)
- **Decisión del usuario:** el flujo habitual de primera conexión. Cuando un nodo presenta una clave **desconocida**, la pantalla muestra **nombre, IP, puerto, tipo y huella** con **«Confiar y continuar»** o **«Cancelar»**; se guarda la aceptación y **el usuario que la hizo** (y cuándo). **Reemplaza** el requisito de ADR-050 de teclear la huella verificada por otra vía: la aceptación inicial **confía en la clave observada durante esa conexión**. Después de aceptarla, la autenticación queda **ligada a esa misma clave** (sin cambios de mecanismo: `SshTransport` ya fija el login a la clave aceptada).
- **Qué sigue igual (ADR-050):** una clave desconocida **no recibe credenciales** hasta que alguien la acepta; la lectura de la clave es **sin autenticar** (`get_server_host_key`) y queda como `pending`; si la clave de un equipo **ya aceptado cambia**, la sesión se detiene **antes de autenticar** (cero intentos), se registra el evento, se abre la alerta y el LLDP/CLI quedan en espera. Telnet no tiene identidad. El modo de transición para nodos existentes y la importación de huellas de un inventario siguen disponibles (sección «Avanzado»).
- **Qué cambia:**
  1. `ssh_hostkeys.approve(key_id, shown, user)` ya no compara una huella tecleada: `shown` es la huella que la pantalla mostró y debe seguir siendo la guardada (si el equipo presentó otra clave desde que se abrió la pantalla, no se acepta y se pide volver a decidir). Guarda `state=trusted`, `source=accepted`, `verified_by` y `verified_at` y una nota («aceptada en la primera conexión» o «cambio de clave aceptado tras revisarlo»); la clave anterior del mismo nodo y puerto pasa a `revoked` y la alerta se cierra.
  2. **Un nodo:** en la ficha CLI, «Clave SSH nueva» (o el aviso de cambio) con nombre, IP, puerto, tipo y huella; «Confiar y continuar» / «Cancelar» (solo un enlace: no cambia nada).
  3. **Lotes:** `/m/cli/hostkeys` (admite `?batch=` y `?ids=`) es una pantalla de revisión: «Claves nuevas por aceptar» con casillas y **«Confiar y continuar con los seleccionados»**; lo que no se marca queda sin aceptar; «Nodos SSH cuya clave todavía no se leyó» con **«Leer las claves»** (conexión sin autenticar, 8 a la vez). Cada aceptación reintenta el LLDP que esperaba la identidad.
  4. **Clave cambiada:** sección propia **«Claves que cambiaron: revíselas»** con la huella aceptada antes (quién y cuándo) junto a la presentada ahora, el aviso específico («la autenticación está bloqueada y no se envió ninguna contraseña; puede ser un equipo reemplazado o alguien haciéndose pasar por él») y **una aceptación por nodo**: **nunca en lote**.
  5. **Credenciales y acceso en el mismo recorrido:** `/m/cli/access` (admite `?batch=`, `?site=`, `?q=`) lista los nodos con su credencial SNMP, método y credencial CLI y su estado de identidad; permite **elegir o crear** la credencial SNMP (v2c; v3 en su pantalla) y la CLI (nombre, usuario, contraseña, enable), fijar método y puerto y aplicarlo a los nodos marcados, y **«Aplicar y revisar claves SSH»** lee las claves y pasa a la revisión. Las pantallas del lote (progreso y «Elegir qué monitorear») enlazan a ambos pasos. Auditoría: `ssh_hostkey.observe`, `ssh_hostkey.accept` (quién, cuántos, sin secretos) y `node.access_bulk` (sin contraseñas ni communities); permisos: aceptar y leer claves = `cli.manage`; crear credenciales SNMP exige además `core.credentials.manage`.
- **Riesgo aceptado (consecuencia de la decisión):** la primera conexión confía en lo que la red entregó: un atacante en el camino durante esa primera lectura podría presentar su propia clave. Se mitiga con lo que ya existe: la pantalla muestra la huella para compararla si la persona quiere, la aceptación queda auditada con el usuario, y desde entonces cualquier cambio bloquea. Equivale a `StrictHostKeyChecking=ask` de OpenSSH.
- **Pruebas:** `test_ssh_trust_first_use.py` (mostrar, cancelar sin efecto, aceptar con quién y cuándo, pantalla vieja rechazada, clave cambiada bloqueada y nunca en lote, varios nodos desde una pantalla, credenciales creadas y asignadas sin secretos en la auditoría), las pruebas de ADR-050 actualizadas y la verificación en Chromium (`scripts/test_browser_ssh.sh`): importar sin credencial CLI → crearla y asignarla al lote → leer claves → un nodo (cancelar y confiar) → varios (uno queda fuera) → LLDP → una credencial SNMP desde el mismo flujo → rotación de la clave de un equipo → aviso, alerta y revisión aparte.

## ADR-071 · 2026-11-19 · aceptada · Administración central de credenciales
- **Inventario → Credenciales** reúne SNMP, SSH/Telnet y Asignar a nodos mediante pestañas sobre las rutas existentes. Las reglas de acceso siguen en los permisos de cada operación.
- Los selectores de nodos, importación de nodos nuevos y asignación permiten abrir el formulario compartido en un diálogo. Al guardar, se añade la opción a los selectores del mismo protocolo y se selecciona solo en el que abrió el diálogo. El formulario principal conserva sus campos y el archivo adjunto.
- El guardado reutiliza las rutas existentes, con sus validaciones, CSRF, cifrado y auditoría. La asignación opera sobre credenciales guardadas y mantiene el paso de revisión SSH de ADR-070.

## ADR-073 · 2026-11-19 · aceptada · Actualizar inventario sin redescubrir por defecto

- «Actualizar nodos existentes» confirma los cambios de inventario sin solicitar etapas de descubrimiento por defecto. Conserva el identificador, el historial, las muestras, los campos sin elegir y la selección de monitoreo.
- Si la vista previa incluye cambios de IP de gestión o credencial SNMP primaria, se ofrece una casilla desmarcada. Si el operador la marca, la confirmación encola `identify` y sus etapas dependientes para los nodos elegibles que realmente cambiaron.
- Los resultados indican si se encoló el redescubrimiento. Siguen vigentes la revalidación, el reconocimiento del alcance de sitios compartidos y los reintentos idempotentes de ADR-067.

## ADR-077 · 2026-11-20 · Camino alternativo observado en LLDP (M13)

El detalle de un enlace activo o perdido con nodos y puertos conocidos permite
buscar otro camino LLDP. La consulta reutiliza el mismo criterio de
normalización de puertos del grafo y excluye observaciones de cualquiera
de los dos puertos seleccionados. Un recorrido por amplitud devuelve el
camino de menos saltos y distingue un enlace paralelo directo de un
camino con nodos intermedios. Los saltos vistos desde un extremo se
identifican en el resultado.

El cálculo lee las observaciones locales y excluye los vecinos perdidos,
los extremos sin identificar y los enlaces inferidos. No son pruebas
de reenvío, diversidad física, disponibilidad o conmutación. El impacto
de un nodo conserva su análisis existente. Correlacionar un LSP con
Neo4j requiere la ruta MPLS, el mapa y los caminos reales de referencia.

## ADR-078 · 2026-11-23 · Correlación de traps para M17

Se conserva `alert_event` como cronología y registro de traps, y
`alert` como estado del incidente. Los índices parciales de 0035 acotan
la consulta por sitio/VLAN y ventana. Los actos de operador mantienen
los permisos y la auditoría de Alertas. Los traps se registran con el
tiempo de recepción, sin usar el uptime como reloj común entre equipos.

La regla `l2-correlation-v1` confirma con dos familias fuertes distintas
en puertos relacionados. Un cambio STP solo queda como señal; varios
nodos del mismo sitio o cambios de interfaz repetidos pueden elevar a
sospecha. Un enlace LLDP activo registrado aporta correspondencia de
puertos. Las correlaciones de puertos disjuntos conservan incidentes
distintos. La evidencia incompleta y la pérdida de recepción impiden
inferir recuperación solo por silencio.

Los mapeos propietarios son explícitos por OID y varbind. BRIDGE-MIB e
IF-MIB proporcionan la normalización estándar inicial. El receptor
conserva los traps desconocidos dentro de sus límites. No se añade
monitoreo activo, detección por nombre de fabricante ni acciones de
remediación. La aceptación operativa requiere contrastar los mapeos
con capturas y modelos reales.

## ADR-079 · 2026-11-23 · Asistente operacional basado en evidencia (M15)

El módulo opcional `ai` añade **Operación → Asistente operacional**
(`/m/ai/assistant`, `POST /api/v1/ai/ask`). Es de solo lectura: el
alcance lo fija el operador con un nodo, un ítem, una pregunta para la
documentación y, si quiere, dos routers OSPF. No hay texto libre que se
convierta en SQL, Cypher, shell ni comandos a equipos.

**Herramientas cerradas** (`tools.TOOLS`): inventario, disponibilidad,
recolección, interfaces, anomalía, alertas e incidentes, traps,
topología/LLDP, impacto por LLDP (`core.impact`), OSPF sobre una captura
guardada (`app_setting` `ai.ospf_snapshot`, sin consulta a routers),
transporte (adaptador Neo4j de solo lectura con tiempo límite) y
documentación (`doc_search`). Cada una exige el permiso y el módulo de su
fuente; si no se cumplen, el informe lo dice y no la ejecuta.

**Evidencia y confianza.** Toda afirmación es un `Claim` con tipo
(observado, importado, inferido, desconocido), confianza (confirmado,
probable, indeterminado, datos insuficientes) y referencias a
`Evidence` con fuente y antigüedad. `model.verify` se aplica a la salida
de cualquier proveedor: descarta citas inexistentes o ausentes, un
«observado» sin evidencia observada y toda evidencia marcada como
instrucción; `confirmado` exige evidencia observada de menos de 15 min.
La confianza global es la del hallazgo operativo más débil; los
documentos solo fijan el nivel cuando están solos.

**Proveedor separado.** `engine.Provider` recibe solo la evidencia. El
proveedor por defecto (`rules`) es determinista, sin modelo ni red. Un
modelo local u otro servicio se añade en `engine.PROVIDERS` sin tocar
herramientas, permisos ni verificación.

**Documentos como datos.** Los extractos se limpian, se detectan frases
que se dirigen al agente o piden acciones, y esos extractos se muestran
inertes, marcados «No usada como evidencia». Un documento nunca confirma
el estado actual: describe el producto o el procedimiento.

**Transporte.** Si Neo4j no responde, o no hay fuente, el resultado es
«transporte sin confirmar» (desconocido). Si responde sin el nodo, se
dice que no prueba la ausencia de transporte. Nunca se concluye «sin ruta».

**Auditoría.** Cada consulta escribe `ai.ask` con la pregunta (secretos
enmascarados), alcance, herramientas, referencias entregadas y confianza.

**Límites.** La evaluación con corpus y eventos reales es **validación
externa pendiente**; no hay resultados. No existe aún interfaz para
guardar la captura OSPF (se guarda como ajuste). La contradicción entre
dos documentos no se reconcilia: el informe lo avisa. El impacto usa solo
enlaces LLDP entre nodos conocidos y puede sobrestimar.

## ADR-080 · 2026-11-23 · Backoff de destinos sin respuesta SNMP persistente (M16)

**Mecanismo real de disponibilidad.** zt-nms decide el estado de un nodo
solo por SNMP: el GET de `sysUpTime` del chequeo de estado del worker y las
lecturas del propio poller. No hay ICMP ni otra sonda independiente, y
`next_status` nunca emite «DOWN» (el silencio es `warning`). Por eso el
backoff **no** se define sobre «caído» ni «inalcanzable» sino sobre **«sin
respuesta SNMP persistente»**: `after` lecturas silenciosas consecutivas
(por defecto 3, nunca menos de 2) sin otra señal de vida.

**Estados separados** (`modules/poller/backoff.py`): responde (incluido
degradado), timeout transitorio, sin respuesta SNMP persistente, vivo por
otro protocolo, credencial rechazada, fuera de horario y mantenimiento (este
último es solo una entrada: zt-nms aún no modela ventanas de mantenimiento
del recolector). **Solo «sin respuesta SNMP persistente» espacia las
lecturas**; credencial, degradado vivo, transitorio y vivo por otro
protocolo conservan la cadencia. Señales de vida por otro protocolo, con
ventana de 15 min: un vecino que ve el nodo por LLDP activo, un trap del
nodo o una lectura CLI del nodo sin error.

**Brecha.** 2, 4, 8… ciclos con tope `ZTNMS_POLLER_BACKOFF_MAX_CYCLES`
(8; 1 apaga el backoff), más un ciclo extra determinista por host a partir de
la brecha 4 para que una caída masiva no sondee toda en el mismo ciclo. La
brecha es un número entero de intervalos nominales: el vencimiento sigue
anclado a la rejilla nominal (nunca al fin de la lectura anterior) y se
conservan prioridad Base/Alarmas, cupos, cero superposición y condensación.
No hay columna nueva ni migración: la racha sale de `mon_fail_count`.

**Recuperación.** La primera respuesta devuelve la brecha a 1 y el siguiente
intento cae en la rejilla en el offset de fase propio del host
(`phase_offset`) y bajo los mismos cupos: no se crea una ráfaga si muchos
nodos vuelven juntos. Un evento `poller_backoff` registra la entrada y la
recuperación, una vez cada una.

**Límite.** Sin sonda independiente no se puede afirmar que el equipo esté
apagado. El backoff reduce carga y no cambia `mon_status`. Una sonda ICMP o TCP
sería una decisión nueva.

## ADR-081 · 2026-11-24 · aceptada · Agente con modelo y servidor MCP de solo lectura (arranque de M15)

**Contexto.** El asistente operacional (ADR-079) responde con reglas. El roadmap pide un agente
con herramientas de solo lectura (SQL acotado, estado de nodo, topología) sobre un backend de
inferencia configurable, y que esas herramientas se expongan por MCP desde el inicio.

**Entorno comprobado (2026-11-24).** Un solo contenedor `ollama-general` (`ollama/ollama:0.40.13`,
GPU RTX 3050 de 6 GB) con un modelo, `llama3.1:8b` (Q4_K_M, 4,9 GB, contexto 4096). No publica
puertos en el host: su API (`11434`) solo está en la red Docker `ia-general_default`
(`172.18.0.2`). Los contenedores de zt-nms (`zt-lab-sim`, `zt-nms`) **no la alcanzan** (timeout).
Desde el host sí, y es lo que usan las pruebas. Conectar los contenedores desplegados exige
una decisión sobre esa red ajena (unir un contenedor de zt-nms a `ia-general_default` o un
Ollama propio con puerto): **no se hizo**. Con `ollama-general` solo se hicieron lecturas
(`/api/version`, `/api/tags`, `/api/ps`) e inferencias de prueba.

**Decisión.**
- **Cliente de inferencia** (`modules/ai/inference.py`): contrato `Backend` con `chat(mensajes,
  tools, schema, max_tokens)` y `available()`; `OllamaBackend` sobre `/api/chat` (temperatura 0).
  Reutiliza los ajustes existentes `ZTNMS_AI_ENABLED`, `ZTNMS_AI_BACKEND=ollama` y
  `ZTNMS_AI_OLLAMA_URL` (esquema, host y puerto; sin ruta ni credenciales) y añade
  `ZTNMS_AI_MODEL` y `ZTNMS_AI_TIMEOUT_S`. Sin configurar, `backend_from` devuelve `None`
  (nunca se usa `ollama-general` por defecto, ADR-013). Otro backend = otra clase.
- **Degradación:** si el modelo no está configurado, no responde o devuelve un formato inválido,
  el agente responde con reglas y lo dice en «falta». Con el módulo `ai` apagado nada cambia.
- **Servidor MCP propio** (`mcp.py`, `mcp_tools.py`), JSON-RPC 2.0: `initialize`, `ping`,
  `notifications/initialized`, `tools/list`, `tools/call`. Se implementó sin el SDK `mcp`
  (no está en el lock ni en el bundle offline). Transporte: `POST /api/v1/ai/mcp` (sesión, CSRF,
  permiso `ai.view`, auditoría `ai.mcp` con argumentos redactados) y en proceso. No hay stdio.
  Una herramienta que el rol o los módulos no permiten no se lista ni se puede llamar.
- **Herramientas:** `node_status` (inventario/catálogo, disponibilidad, recolección, alertas),
  `topology_neighbors` (vecinos LLDP y enlaces inferidos de un nodo o sitio; informa que **no hay
  datos de vecindad MPLS**) y `sql_query`. `sql_query` **no es SQL libre**: elige una de cinco
  consultas con nombre y parámetros tipados; el texto SQL es fijo, corre en un savepoint
  `READ ONLY` con `statement_timeout` y se revierte, y devuelve evidencia sin fecha propia.
- **Agente** (`agent.py`): el modelo pide herramientas (cliente MCP en proceso), recibe la
  evidencia con id, tipo, antigüedad y fuente (el texto sospechoso de instrucción se le oculta),
  y escribe afirmaciones JSON que citan ids. `verify()` descarta las que no se sostienen. El
  resumen sale de la primera afirmación verificada (nunca de texto libre del modelo) y **ninguna
  afirmación de un modelo es «confirmada»**: el máximo es «probable», porque es una paráfrasis
  que nadie comprobó. Sin evidencia dice «datos insuficientes».
- **Uso:** `POST /api/v1/ai/ask` con `"mode": "agent"` (por defecto `rules`). La vista web no
  tiene el selector todavía.

**Límites conocidos.** `llama3.1:8b` en esta GPU tarda ~70–90 s por consulta (3 turnos). A veces
rellena argumentos con tipo equivocado (el servidor los rechaza y queda en «falta»). Los textos de
las afirmaciones son del modelo: la cita está verificada, la redacción no. La herramienta de
documentos (RAG) no está en el servidor MCP. No hay stdio.

**Adenda (2026-11-24, conexión de zt-api al Ollama).** A petición del usuario, `zt-api` de
desarrollo se unió a la red existente `ia-general_default` (solo ese servicio; no se modificó
`ollama-general`, que sigue como estaba). Se hace con `docker-compose.ollama.yml` (red externa y los
ajustes `ZTNMS_AI_*` del servicio) y era **opt-in** (`make up OLLAMA=1`). *(Actualizado 2026-11-25: ya no es opt-in. El
Makefile detecta la red `ia-general_default` y la une solo si existe; `make up OLLAMA=0` la omite, y sin la red el asistente
responde con reglas. La demo se conectó después: solo `demo-api` se une a esa red, con `ZTNMS_AI_NUM_THREAD`
parametrizable por `DEMO_AI_NUM_THREAD`, 8 por defecto.)* Contrapartida: `ollama-general` también puede llegar a `zt-api`
por esa red.
**Regresión corregida:** el primer cliente importaba `httpx`, que solo está en el grupo de
desarrollo; la imagen no lo trae y `zt-api` se reinició en bucle unos minutos. El cliente usa ahora
`urllib` (sin dependencias nuevas) y `tests/unit/test_runtime_imports.py` impide que `src` importe
paquetes solo de desarrollo. **Mejora:** una llamada idéntica a una herramienta no se repite (un
modelo sumó dos evidencias iguales y dijo «2 nodos» con uno solo).

**Adenda (2026-11-24, hilos del modelo).** Medición con la RTX 3050 en la VM de 32 vCPU
(`llama3.1:8b`, 32/33 capas en GPU, prompt de 1.975 tokens, 200 tokens generados): con los 32
hilos por defecto del servidor la generación fue de 5–10 tok/s con `llama-server` a ~2.600 % de CPU;
con `num_thread` 4 y 8, de 24,7 y 26,6 tok/s con ~3 y ~6 núcleos. Nuevo ajuste
`ZTNMS_AI_NUM_THREAD` (0 = el servidor decide, valor por defecto): si es mayor que 0 se envía como
`options.num_thread` en cada petición de zt-nms, sin tocar la configuración de `ollama-general`.
Cambiar el valor reinicia el runner del modelo en la primera petición. No se midió la causa interna.

**Adenda (2026-11-25, guard de afirmaciones contra los hechos).** En la demo con modelo real una
respuesta dijo «El nodo está caído» citando un chequeo de alcanzabilidad `up` y alertas de
interfaces caídas: `verify` solo comprueba que la cita exista. Nuevo `modules/ai/grounding.py`
(puro, determinista), aplicado solo a las afirmaciones escritas por un modelo antes de `verify`;
rechaza, nunca reescribe, y lo descartado se cuenta en «Se descartaron N afirmación(es)». Reglas:
(1) toda cifra de la afirmación debe estar en el texto de la evidencia citada o ser el número de
ids distintos que cita; (2) «el nodo está caído» exige alcanzabilidad `down` citada, y «el nodo está
activo» exige `up` y ninguna `down` (las frases sobre interfaces, enlaces, alertas, vecinos, ítems,
sensores o transceptores no son del nodo); (3) nombrar una severidad (crítica, advertencia) exige
evidencia de esa severidad. **Límites:** no lee cifras escritas con letras ni valida cualquier otro
sentido de la frase; una afirmación sin cifras, estado ni severidad pasa. Con el modelo real no se
reprodujo el error en tres corridas posteriores (respondió bien); se reproduce con el modelo
guionado (`test_a_claim_the_cited_evidence_contradicts_is_dropped`).

**Adenda (2026-11-25, red de Ollama automática en el Makefile).** A petición del usuario, `make up`
añade `docker-compose.ollama.yml` cuando existe la red `ia-general_default`, con el mismo patrón que
`LABNET` para el laboratorio; `make up OLLAMA=0` la omite. Solo se une a la red (no la modifica) y
solo afecta al stack de desarrollo de esta VM: sin esa red no cambia nada y el producto instalado no
usa el Makefile. Sigue vigente ADR-013: el modelo no se usa si el usuario no lo ha configurado, y
aquí lo configura el compose opcional que él pidió activar.

### ADR-081 · adenda 2026-11-25 · Motor del modelo elegido desde la web y API externa (Anthropic)

**Contexto.** El agente solo hablaba con Ollama y su configuración vivía en variables de entorno.
Se pidió elegir el motor desde la interfaz y añadir una API externa, con la credencial cifrada.

**Qué hay.** `AnthropicBackend` (API Messages, `x-api-key`, HTTPS, solo biblioteca estándar: sin
dependencias nuevas) detrás del mismo contrato `Backend` (`chat`, `available`). El JSON forzado se
obtiene con una herramienta obligatoria («answer») cuyo esquema es el de la respuesta. Tabla
`ai_backend_config` (una fila, migración 0036: `make migrate`), pantalla «Motor del asistente»
(`/m/ai/settings`, permiso `ai.configure` = admin, enlace desde el asistente) y `backend_config.resolve`,
que usa el asistente en cada consulta.

**Decisiones (tomadas sin consulta, revisables):**
1. **Un solo motor activo.** Sin varios a la vez ni conmutación automática entre ellos: un fallo de un
   servicio externo no debe enviar los mismos datos a otro destino sin que el operador lo decida.
2. **Si el motor falla, reglas.** Sin respuesta, 401/403, 404, 429, 5xx o formato inesperado → el agente
   contesta con reglas y lo dice en «faltantes» («Se respondió con reglas sin modelo: …»). El mensaje
   nunca contiene la credencial.
3. **Precedencia.** Sin fila, rigen las variables `ZTNMS_AI_*` como antes (instalaciones existentes y
   demo no cambian). Con fila, la fila sustituye al entorno por completo, incluida «Sin modelo»; el
   interruptor `ZTNMS_AI_ENABLED` solo aplica a la ruta de entorno. Hilos y tiempo máximo siguen en el entorno.
4. **Credencial cifrada con Fernet** (`ZTNMS_SECRET_KEY`, el patrón de SNMP/CLI/fuentes de datos): no
   se muestra, no se audita (solo `has_secret`), `ztnms check-secrets` la cuenta (`ai`) y detecta una
   restauración con otra clave. Si no se puede descifrar, el motor queda sin usar (reglas), no se rompe nada.
   Al pasar a otro motor la credencial se borra.
5. **Validación antes de guardar = solo de forma, sin red.** Guardar no contacta a nadie: la URL del
   servicio externo debe ser `https://host[:puerto]` sin ruta ni usuario (la clave viaja en una
   cabecera), la clave 8–300 caracteres imprimibles, el modelo sin espacios. La prueba real es una acción
   aparte («Probar el motor guardado», consulta `GET /v1/models/{modelo}`), auditada y con el resultado
   guardado. Una clave guardada no se reenvía a otro servidor: si cambia el host hay que escribirla otra vez.
6. **Consentimiento explícito de salida de datos.** Elegir un servicio externo exige marcar que el texto
   de la evidencia (nombres, IP, estados, métricas) sale de la instalación; se guarda quién y cuándo.
   Las defensas del agente no cambian con el motor (herramientas de solo lectura, citas, guard de afirmaciones).
7. Solo administradores configuran el motor; el operador y el visor solo lo usan.

**Sin probar en vivo:** ninguna llamada a la API real de Anthropic (los tests usan un transporte
simulado). Pendiente verificar con una clave real: aceptación de `tool_choice` forzado con historial
de herramientas sin declarar en esa última llamada, parámetros de muestreo aceptados por el modelo
elegido (no se envía `temperature`) y el comportamiento de proxy corporativo (el servicio externo
respeta `HTTPS_PROXY`; Ollama nunca usa proxy).

### ADR-081 · adenda 2026-11-25 (2) · Herramientas MCP, detectores, resumen de inicio y `ai` de fábrica

**Decisiones (tomadas sin consulta; revisables).**
1. **Tres herramientas MCP de solo lectura nuevas:** `docs_search` (páginas de manuales y runbooks con cita),
   `mib_lookup` (qué significa un objeto MIB por nombre u OID, escapando comodines) y `event_search` (eventos de hasta 7
   días de un nodo o con un texto). Con ellas el RAG cubre MIB, eventos y runbooks. Es **extractivo**: cita, no resume
   por su cuenta. Tienen los mismos permisos, módulos y marcado de instrucciones sospechosas que las tres anteriores.
2. **Anomalías:** el z-score sigue siendo la señal explicable principal. Se suman un **isolation forest** (puro Python,
   semilla fija: mismo dato, misma puntuación) y un **perfil horario** (mediana/MAD de la misma hora del día en 7 días).
   `consensus` = «desvío» si coinciden al menos dos de los detectores que pudieron correr. **Prophet no se usa:** exige una
   pila numérica pesada que un bundle sin internet no debe cargar; el perfil horario cubre la parte de estacionalidad que
   importa en medidas de red. Umbral del forest 0,65 (lo ordinario queda en ~0,45–0,55, un valor a 3 σ en ~0,77 y un
   extremo en ~0,9); aun así se pide consenso y no se usa solo. **Calibrado con datos sintéticos y del laboratorio, no con series reales.**
3. **Resumen de inicio** (`/m/ai/briefing`, `/api/v1/ai/briefing`): estado de nodos, alertas abiertas, eventos de 12 h y,
   para operador o superior, hasta 3 series con desvío por consenso (se inspeccionan 20 ítems como máximo por sesión); el
   administrador además ve el estado del motor del modelo. **Sin modelo:** debe existir y ser idéntico para los mismos
   datos. Filtra por permiso del rol y módulos instalados; cada línea cita su fuente; nada se marca «confirmado».
   Se abre tras el login (`ZTNMS_AI_BRIEFING_ON_LOGIN`, por defecto `true`) solo cuando el destino era Inicio: un enlace
   profundo se respeta. «Continuar a Inicio» es un clic. Quien no lo quiera: `ZTNMS_AI_BRIEFING_ON_LOGIN=false`.
4. **`ai` entra en el `ZTNMS_MODULES` de fábrica** (`.env.example`, valor por defecto de `Settings`, instalador). El
   asistente funciona con reglas sin modelo y `ZTNMS_AI_ENABLED=false`; el modelo se activa desde la web o por variables.
   El instalador reconoce la lista de 0.13.0–0.14.0 como «valor por defecto anterior» y la actualiza sola.
5. **Respuesta final forzada de Anthropic:** se declaran en `tools` las herramientas que el historial ya usó, porque la
   API exige que toda herramienta mencionada esté declarada (riesgo 1 del adenda anterior, reducido; la prueba en vivo
   sigue pendiente).

**Versión y tag (decisión).** El tag `v0.14.0` **no se mueve**: identifica un bundle ya certificado con SHA-256 registrado
(`94edae72…`); moverlo haría que «0.14.0» nombrara dos artefactos distintos. Lo nuevo (migraciones 0036 y 0037, `ai` de
fábrica, herramientas MCP, resumen de inicio, importadores por API, OSPF interárea) es una **versión menor**, no un
parche, así que se etiqueta **`v0.15.0`** (en vez de `v0.14.1`) con su propio bundle y certificación.

### ADR-082 · 2026-11-25 · aceptada · M13 interárea y LSP; M14 modo migración

**M13.** OSPF interárea sobre la misma captura JSON: cada adyacencia puede llevar su `area`; una captura con `area` en
alguna adyacencia es multiárea. Reglas de OSPF: una ruta **intra-área gana siempre** a una interárea aunque esta sea
más barata; una interárea va área de origen → backbone (0.0.0.0) → área de destino y solo cruza áreas en un ABR (Dijkstra
por capas). Trazado de LSP: biblioteca (`topology/lsp.py`) sobre una captura de LFIB, con las causas de corte
(entrada ausente, bucle, salto desconocido). **Sin pantalla ni API:** no hay datos reales con los que validar su uso;
queda como biblioteca probada. **BGP y VRF: no construidos**.

**M14.** Sin decidir el origen se construyó lo común: (1) lectura **por API** de Zabbix (`host.get`, `item.get`, token de
API, Zabbix 6.4+) y PRTG (`table.json`, apitoken) que devuelve la forma del export guardado y pasa por el mismo `parse`;
(2) tablas `legacy_import`, `legacy_host` y `legacy_item` (migración 0037); (3) **equivalencia solo por OID** contra el
catálogo real del nodo (zero-template: sin listas por fabricante): coincidencia única → «equivalente», sin ella «el
equipo no expone ese OID», varias → «ambiguo», sin OID SNMP → «sin OID» con la razón; nada se inventa; (4) activación
explícita y auditada (`legacy.apply`), idempotente, con el intervalo del origen si es válido (30–86400 s) y origen
`manual`. **Seguridad de la lectura por API:** es una petición de red a una dirección que teclea el operador, así que
solo la hacen **administradores** (`discovery.legacy_fetch`), solo http(s), sin usuario/consulta en la URL y sin
direcciones link-local/no especificadas; el token se usa en la petición y **no se guarda, registra ni audita**. Las
condiciones (triggers) del origen se muestran como referencia y no se traducen a reglas: eso necesita tus equivalencias.

**Adenda (2026-11-26, `v0.15.1`).** Revisando la lectura por API de M14 se halló que `urllib` seguía redirecciones HTTP: una
respuesta 3xx saltaba la validación de destino de `base_url` y reenviaba al nuevo host las cabeceras con el token (Zabbix/PRTG)
o `x-api-key` (motor del asistente). Decisión: **ninguna llamada saliente con credencial sigue redirecciones**; un 3xx es un
error («el servidor respondió con una redirección; no se sigue»). Aplicado en `legacy_api._urllib` y
`ai/inference._urllib_http`, con una prueba cada una contra un servidor local que redirige. `v0.15.0` conserva el defecto.

**Adenda (2026-11-26, `v0.15.2`).** La misma regla se aplicó a ntfy (`alerting/notify._post`): el token Bearer ya no puede seguir
una redirección a otro host. Con eso ninguna llamada saliente del producto con credencial sigue redirecciones. Si el servidor
ntfy redirige (p. ej. http→https), un 3xx cuenta como envío fallido y hay que configurar la URL final en `ZTNMS_NTFY_URL`.

## ADR-084 · 2026-11-26 · aceptada · Alarmas filtradas por tipo, panel único y reglas de traps del operador

**Contexto:** «¿Hay fallas LLDP?» devolvía todas las alarmas: no existía filtro por tipo en ninguna capa y las repreguntas no tenían
contexto. El operador necesita decidir desde la web qué traps abren fallas.
**Decisiones:**
1. **Una sola consulta filtrada** (`core/alert_query`) para chat, Inicio, resumen y la pantalla de Alertas: permiso, alcance, estado,
   ventana, tipo y severidad se aplican antes de contar, agrupar, ordenar y paginar. El **tipo sale de lo guardado** (métrica del ítem,
   regla, M17, regla de trap), no del texto; solo un tipo desconocido se busca en el título, y se dice. «Autorizado» = el rol: hoy no
   hay permisos por sitio.
2. **Cero, insuficiente y error son distintos:** cero verificado si algo podría generar ese tipo; «datos insuficientes» si nada puede
   (p. ej. LLDP sin ninguna regla); una consulta fallida se informa.
3. **Contexto:** la página devuelve el último filtro; una repregunta cambia solo lo que nombra y una pregunta nueva sobre fallas empieza
   limpia. «Ahora» = abiertas de cualquier antigüedad; «últimas N horas» = abiertas o resueltas dentro de la ventana, indicando las
   abiertas desde antes.
4. **Reglas de traps** (migración 0038: `trap_rule`, `trap_rule_hit`): OID exacto de la notificación, alcance, hasta 8 condiciones con
   operadores según el tipo, hasta 4 campos de agrupación **además del equipo, siempre**; disparo por una recepción, N en una ventana
   (deslizante) o valor sobre/bajo un umbral. Guardar deja la regla **inactiva**; activar es explícito y auditado; editar la desactiva.
   La vista previa usa las mismas funciones que el receptor y no escribe. Permisos: ver `alerting.view`, crear/activar `alerting.rules`
   (admin), cerrar `alerting.ack` (operador).
5. **La alarma vive en la tabla `alert` existente** (`rule_key = traprule:N`). Un registro del log cuenta una vez por regla (clave
   única); la repetición actualiza la alarma abierta; se cierra por un trap de recuperación con los mismos campos o a mano; **el
   silencio no cierra**.
6. **El receptor no resume los traps que una regla activa vigila:** cada recepción cuenta; solo se omite la retransmisión (mismo equipo,
   request-id, uptime y contenido). Los repetidos recibidos antes de vigilarlos quedaron resumidos y la vista previa lo avisa.
7. **M17 se conserva** como «Correlación de loops L2» dentro de «Eventos y reglas de traps»; una regla de MAC flapping funciona sola y
   no declara un loop confirmado.
8. Inicio: «Últimos eventos» pasa al panel único. Un evento se asocia a una alarma solo por su id o porque la alarma nombra el trap.
**Límites:** sin mapeos Huawei reales (pendiente con capturas autorizadas); traps v2c solamente; un trap sin equipo registrado no
entra en ninguna regla.

### Adenda 2026-11-27 (pedida por el usuario): Inicio compacto y cero LLDP

Un solo encabezado y una tabla de cinco filas sustituyen al resumen, los recuentos repetidos y la lista con scroll; reemplaza el punto 8
(los eventos viven en «Actividad reciente»). La alerta elegida es contexto del chat, no un filtro de la tabla; las preguntas sobre ella
(desde cuándo, evidencia, responsable) las responde el servidor sin modelo. Un cero verificado se dice primero, con alcance y hora, y la
falta de regla activa después como limitación (confianza «datos insuficientes»); los recuentos de otros tipos solo si se piden
(reemplaza el desglose del punto 2). «Nodos disponibles» = estado UP.

## ADR-090 · 2026-11-28 · en desarrollo · Solo la evidencia cierra una alarma, y Inicio y el chat la juzgan como el evaluador

Revisión del ciclo apertura → reevaluación → recuperación. Se reprodujeron cinco fallos y se corrigieron:

1. **Nodo sin respuesta** se cerraba con una consulta rechazada o errónea (el nodo queda en «warning» sin haber respondido). Ahora
   exige que la **última** consulta de estado haya obtenido respuesta, posterior a la apertura.
2. **Histéresis cruzada:** la banda de recuperación de una regla que nunca disparó (p. ej. «Rx alta», entre −2 y −1 dBm) mantenía
   abierta una alarma «Rx baja». Ahora solo retienen las reglas del **mismo sentido** que la que la abrió.
3. **Duración mínima con una sola muestra:** `for_s` se cumplía por el paso del reloj. Ahora hace falta una **segunda lectura**.
4. **Hueco sin lecturas:** el tiempo sin datos contaba como infracción. Una lectura vencida reinicia la espera.
5. **Trap linkDown sin linkUp:** quedaba abierta aunque el poller leyera el puerto arriba. Ahora una lectura reciente «up» de esa
   interfaz, **posterior al último linkDown**, la cierra («una lectura SNMP posterior muestra la interfaz arriba»). Un linkDown
   repetido actualiza la alarma abierta. Esto amplía ADR-036 D3.

Sin cambios: el silencio y los errores no abren ni cierran; un ítem que deja de monitorearse cierra su alarma con ese motivo.

Inicio y el chat usan `alerting/condition.py`, con las mismas reglas, frescura y criterio de respuesta que el evaluador, y separan
**condición técnica** (sigue baja, empeoró, mejoró pero sigue baja, se recuperó, no se puede saber desde…), **tendencia** (frente a la
lectura anterior y a la apertura) y **atención** del operador. Una alarma cerrada por otro motivo se dice que **no consta** recuperada.

> La revisión halló casos que incumplían esta decisión; ADR-091 los corrige y la precisa.

Quedan abiertas **por diseño** (se dice en pantalla cuando corresponde): ítem sin ninguna regla vigente; nodo sin monitorear; regla de
trap sin trap de recuperación, desactivada o borrada; incidente de loop «insuficiente» (hubo pérdida de traps); clave SSH cambiada
hasta que se acepte; alarmas que el evaluador no abrió (clave distinta de la del ítem).

## ADR-094 — Consola SAFE: leer un valor por la línea serie cuando la gestión habitual no responde (2026-12-02)

Etapa que ADR-089 dejó fuera («consola SAFE»). Solo desarrollo y laboratorio; migración 0039 (aditiva, reversible).

1. **Modelo.** Un *servidor de consolas* (`console_server`: nombre, dirección, método `ssh`|`telnet`, credencial del servidor si es SSH) expone **un
   puerto TCP por línea serie**. El nodo guarda servidor y puerto (`node.console_server_id`, `node.console_port`, ambos o ninguno; una línea sirve
   a **un** nodo). Se administra en Credenciales → «Consolas SAFE» (admin) y en «CLI» del nodo (permiso de editar inventario). `safe_ip` sigue siendo
   informativa y no interviene.
2. **Cuándo se usa.** Pregunta simple por un valor en el chat general («CPU del nodo X», con o sin alarmas). Si la gestión habitual responde
   (estado «up»/«warning» con chequeo reciente), se contesta con el último valor guardado del monitoreo y **no se abre ninguna línea**. Si no
   responde y el nodo tiene línea, se hace **una** lectura por consola. Sin línea, o sin permiso `cli.run`, se dice y se muestra, rotulado como
   anterior, el último valor guardado. Una pregunta que además nombra alarmas, interfaces, OSPF o traps sigue el flujo de siempre.
3. **Qué se envía.** Solo la clave `live` del perfil del equipo (`cpu` en Huawei VRP, Cisco IOS XE e IOS XR): un comando `display`/`show` sin parámetros, por la
   misma compuerta de todos los usos CLI (`check_use(key, "live")`, lista cerrada, `guard_line`). El perfil dice cómo sacar el número (`value.regex`
   con un grupo `value`); `live` y `value` van siempre juntos y una clave `live` no sirve a la consola web, a un ítem ni al discovery.
4. **Identidad antes de leer.** Por SSH, la huella del servidor de consolas se verifica **por nodo y línea** con la misma maquinaria de ADR-050
   (`ssh_host_key.node_id` + `port` = puerto de la línea; «Confiar y continuar» en «CLI» del nodo, que rotula la clave como del servidor). Telnet no tiene identidad
   (rotulado «texto plano»). Después se despierta la línea con Enter y el **prompt de exec debe traer el nombre del nodo** (su `sysName`, o el nombre del operador
   si nunca se descubrió; como palabra completa): si trae otro, o la línea muestra un prompt de otra familia, la lectura se detiene, **no se envía ningún
   comando ni «quit»**, no se muestra ningún valor y se dice qué prompt se vio.
5. **Qué muestra.** Valor, hora UTC de la lectura, vía («consola SAFE «servidor» · línea N (método)») y el comando; confianza «Confirmado» solo con la lectura fresca; y que el valor
   **no pasó por el monitoreo ni se guardó como muestra**. Cada intento queda en la auditoría (`console.read`: servidor, línea, clave, resultado, segundos; nunca credenciales).
   La cabecera del chat deja de decir «no consulta equipos» y explica este único caso.

**Límites conocidos (decididos, no ocultos).**
- Las credenciales CLI del nodo se envían al **login del equipo que esté tras la línea** antes de poder leer su prompt, porque una consola serie no
  muestra el nombre hasta entrar. Una línea mal cableada a un equipo con las mismas credenciales las recibe. Se mitiga con: línea única por nodo, huella
  verificada del servidor, tiempo de espera corto y rechazo sin comandos. Con credenciales distintas por equipo el riesgo es solo de rechazo.
- Una línea ocupada por otra sesión (o ya autenticada por otro usuario) no se arrebata: la lectura falla con el motivo.
- Solo `cpu` y tres perfiles; añadir otra magnitud es añadir una clave `live` al perfil y su palabra a `ai/live.py` (lista cerrada).

**Falta validar en hardware real** (nada de esto se pudo comprobar con el simulador): (1) qué servidor de consolas es el de la red y cómo
presenta la línea (puerto por línea vs usuario `usuario:línea`; si usa Telnet crudo, RFC 2217 o banner propio); (2) cómo se despierta
y se cierra una línea real (Enter, `quit`/`exit`, tiempos de inactividad, ¿la línea queda abierta para otro?); (3) el login del equipo por consola (¿pide usuario? ¿hay
`enable`? ¿paginación por defecto?); (4) la **salida real** de `display cpu-usage` / `show processes cpu` de cada versión, porque las del simulador se escribieron
para zt-nms (la regex busca «one minute: N%»); (5) que el prompt real lleve el hostname tal como el `sysName`; (6) que SSH al servidor use el algoritmo de clave que
la verificación pide; (7) el efecto de leer por una línea serie lenta (tiempo de espera de 10 s por etapa).

## ADR-095 — Diagnóstico por nodo con respaldo por consola SAFE: un solo ejecutor para la alarma y el chat (2026-12-02)

Etapa 1 de la consola SAFE (completa ADR-094). Solo desarrollo y laboratorio; migración 0040 (aditiva, reversible; además cambia la FK `node.console_server_id` a `RESTRICT`: un servidor con líneas no puede desaparecer dejando un puerto huérfano).

1. **Un episodio de alarma, un diagnóstico.** Cuando el evaluador **abre** una alarma «Nodo sin respuesta» encola, en la misma transacción, una fila de `node_diagnosis` ligada a esa alarma (índice único por `alert_id`). Reevaluaciones, reinicios o reintentos del worker no añaden otra. Una caída posterior a la recuperación abre una alarma nueva (otra fila de `alert`) y por tanto su propio diagnóstico. Lo ejecuta el worker (`diagnosis`, rol `worker`, proceso aparte del web): ocurre con la web y el chat cerrados. Una fila «running» huérfana (worker caído) se libera a los 10 min.
2. **Origen real.** Se guarda lo que registró el detector (`trigger`: `snmp` o `icmp`, más su detalle). Hoy el único detector es la consulta SNMP de `sysUpTime`: no existe un chequeo ICMP que abra alarmas. El diagnóstico sí prueba ICMP, y lo registra como un intento propio.
3. **Orden de vías (ejecutor `modules/cli/diagnosis.py`).** ICMP (informativo) → SNMP → SSH o Telnet en la IP de gestión (el método configurado del nodo) → **solo si ninguna da las lecturas**, la línea SAFE del nodo. Si el ping falla pero SSH responde, sigue por SSH y no abre la consola. Cada intento queda aparte, con resultado en un vocabulario cerrado: `ok`, `timeout`, `auth_rejected`, `no_console`, `identity_mismatch`, `hostkey_unverified`, `unreachable`, `not_configured`, `refused`, `unavailable`, `error`.
4. **Qué se pregunta.** Solo claves `live` del perfil (lectura, lista cerrada, misma compuerta que todo uso CLI): `uptime`, `mgmt_interface` (la fila de `ip interface brief` cuya IP es la de gestión: «cuando pueda identificarse») y `cpu`. Se lee el estado del nodo (operativo, tiempo en servicio, interfaz de gestión). Si solo se pudo comprobar que respondió, la conclusión lo dice así.
5. **Qué se adjunta.** Una conclusión breve con hora UTC, vía, intentos y evidencia, en la tabla `node_diagnosis`, como evento `diagnosis` de la línea de tiempo de la alarma y en un bloque de la ficha de la alarma. **No cierra la alarma**: el cierre sigue su criterio de recuperación. Si ninguna vía responde, el estado actual del nodo es «desconocido» y se listan los intentos.
6. **Chat.** «Diagnostica X ahora» y «CPU actual de X» (también con cero alarmas) llaman al **mismo ejecutor** (elección de vía, identidad y registro compartidos) y crean su propia fila (`origin = chat`). Para CPU se intenta una lectura puntual (SNMP al ítem de CPU del catálogo, CLI en la IP de gestión, consola SAFE); devuelve valor, unidad, hora y vía; si nada responde se dice por qué y, aparte, la última lectura conocida del monitoreo con su fecha. Reemplaza el comportamiento de ADR-094 («primero lo guardado»). Una pregunta que además nombra alarmas, interfaces, OSPF o traps sigue su flujo.
7. **Ficha del nodo** (`/inventory/nodes/{id}`): IP de gestión, servidor SAFE, puerto TCP, protocolo (el del servidor elegido), cuándo se verificó por última vez la identidad de la línea (el prompt llevó el nombre del nodo: `node.attrs.console_identity`; y la huella SSH aceptada) y formulario para editar servidor y puerto. Otro nodo puede usar el mismo servidor con otro puerto; una misma línea no sirve a dos nodos.

**Límite que se decidió y se muestra.** Una consola serie no enseña el nombre del equipo hasta que este llega a su prompt; por eso, si la línea no está ya en un prompt, las credenciales del nodo llegan al **login del equipo que esté detrás de la línea** antes de poder verificar su nombre. Ante una línea equivocada, el intento queda como `identity_mismatch` con la frase «no se envió ningún comando (pero las credenciales del nodo sí llegaron al login de esa línea)», y el simulador lo confirma (registra `login`, ningún `cmd`). Con credenciales distintas por equipo, el riesgo es solo de rechazo.

**Falta validar en hardware real** (nada de esto se pudo comprobar con el simulador): lo de ADR-094 y, además, (1) el ICMP desde el servidor real (sin filtros de contenedor) y el efecto de políticas de la red sobre el eco; (2) la salida real de `display version`, `display ip interface brief`, `show version`, `show ip interface brief` de cada plataforma y versión (las regex de `uptime` y `mgmt_interface` se escribieron contra salidas sintéticas); (3) que la IP de gestión del nodo aparezca en esa tabla (si es la de una loopback o una VRF, «no identificable»); (4) tiempos con equipos y líneas reales (límite de 6-10 s por etapa); (5) qué hace el servidor de consolas con una sesión que se corta a mitad.

## ADR-096 — Etapa 2: `diagnosticar_nodo`, el ejecutor de ADR-095 como herramienta MCP de solo lectura (2026-12-02)

1. **Una herramienta, el mismo ejecutor.** `diagnosticar_nodo {node, objetivo: completo|cpu}` (`POST /api/v1/ai/mcp`) llama a `ai/live.run_for_node`, la misma función que usa el chat, que a su vez llama a `modules/cli/diagnosis.run`, el ejecutor que corre el worker para una alarma. No reimplementa elección de vía, identidad ni registro. La evidencia que devuelve sale de `live.from_row` (la que muestra el chat) sobre la fila guardada, y `facts.diagnosis.conclusion` y `attempts` son los que imprime la ficha de la alarma. Cada llamada deja su fila de `node_diagnosis` (`origin = api`).
2. **Permisos.** Requiere `cli.run` (operador) y el módulo `cli`; además `core.inventory.view` y que el nodo exista (por id, IP o nombre exacto, sin ambigüedad). Quien no puede, no la ve en `tools/list` y la llamada se rechaza como «herramienta desconocida o no permitida». La llamada queda en la auditoría (`ai.mcp`) y la sesión por consola nombra a quien la pidió (`console.read`, `username`); el endpoint ahora pone el actor en el contexto.
3. **Qué anuncia.** `readOnlyHint: true` (no escribe en los equipos) y, **nuevo**, `openWorldHint: true` solo para las herramientas que abren conexiones a equipos (`McpTool.live`); las demás siguen en `false`.
4. **El modelo solo no la alcanza.** El agente con modelo (`agent.run_agent`) no recibe las herramientas `live` salvo que quien lo invoca las nombre en `only`: un modelo no abre por su cuenta una línea de consola. Las preguntas «CPU actual de X» y «Diagnostica X ahora» siguen siendo una intención explícita del operador en el chat (ADR-095).
5. **Freno.** Un diagnóstico del mismo nodo y objetivo terminado hace menos de 30 s se devuelve de nuevo (`reused: true`, con la advertencia en `missing`): un cliente en bucle no reabre líneas. Además rige el límite de sesiones por nodo y globales de la CLI. El chat sigue ejecutando siempre («ahora»).
6. **Errores** son respuestas, no fallos: nodo inexistente o ambiguo, objetivo o argumento inválido, y diagnóstico no ejecutable (permiso, sin base) se devuelven en `missing` con `isError` según el caso.

**Límites.** Las de ADR-094/095: lo probado es el simulador; las credenciales del nodo llegan al login de la línea antes de verificar el hostname; las regex de las salidas reales están sin validar. Esta herramienta no añade ningún comando: solo las claves `live` del perfil.

## ADR-105 — El chat no se conecta por texto: un diagnóstico en vivo exige confirmar un botón (2026-12-04, sin migración)

**Contexto.** Interpretar texto libre para decidir una conexión resultó frágil: aparecían frases con las que el chat conectaba (o
podía conectar) a un equipo no pedido. **Decisión del usuario:** confirmación explícita para todo diagnóstico en vivo pedido
desde el chat. Reemplaza en ADR-104 todo lo que ejecutaba desde la frase y el campo `confirmed`.

- Escribir una pregunta u orden abre **cero** conexiones. `POST /api/v1/ai/chat` devuelve `status: confirm` con los equipos
  candidatos; interpretar la frase solo propone.
- Con un destino inequívoco se muestra «Confirmar diagnóstico de NOMBRE (IP)»; con varios (alias compartido, equipo llamado
  como una palabra de la orden) se elige primero; si no es el seleccionado, primero cambia el contexto.
- El clic llama a `POST /api/v1/ai/chat/diagnose` con **id de nodo, IP mostrada, objetivo e identificador del botón**; no
  viaja ninguna frase. El servidor exige sesión, CSRF, `ai.view`, `cli.run` y `core.inventory.view`, y responde 409 si la IP
  del nodo cambió.
- **Un botón, un diagnóstico:** bajo un candado por nodo, la repetición del mismo botón devuelve el diagnóstico guardado y
  otra petición mientras uno está en curso se une a él (auditoría `ai.diagnose_confirmed`). No se reutiliza un diagnóstico ya
  terminado para un botón nuevo.
- Las preguntas históricas responden **cada** equipo o alarma identificado (hasta cinco), con su episodio y hora; un nombre
  compartido o una palabra desconocida piden precisión.
- **No cambia** el diagnóstico automático de las alarmas (worker) ni la herramienta MCP `diagnosticar_nodo`.
- **Correcciones tras la revisión:** el ejecutor recibe la IP confirmada y no contacta nada si el nodo ya tiene
  otra (la relectura es única; los diagnósticos de alarmas no la pasan); solo se une a un diagnóstico en curso confirmado para
  la misma IP; un equipo nombrado además de una alarma también se responde, avisando que se usa su último episodio; «por»
  introduce nombres cortos.
- **Alcance de las preguntas históricas (tras la revisión):** la pregunta se divide en partes por «o», «y» y
  «ni»; **todas las referencias de una parte deben ser del mismo equipo** (número de alarma, nombre, «ese equipo»). «Ese
  episodio», «esta alarma» y «aquí» son lo seleccionado. Cada parte es una respuesta; si una parte se contradice o no hay
  seleccionado al que referirse, no se responde: se dice por qué y se pide precisión. Máximo cinco.

## ADR-107 — Quién autorizó cada política de monitoreo (2026-12-07, migración 0044)

**Contexto.** `audit_log` (ADR-023) ya registraba usuario y fecha, pero no bastaba para reconstruir una activación: el alta con
política no guardaba la política; `candidate.confirm` no decía acción ni política; «Aplicar política» no guardaba los nodos de
una selección; y lo que el sistema activaba después (descubrimiento) quedaba sin autor y sin evento.

**Decisión.** Sin tabla nueva de auditoría:
- `monpolicy.authorize`: cada decisión de una persona (alta de nodo, confirmación de carga con «aplicar la política», «Aplicar
  política», asociación desde la revisión del lote): quién, cuándo, por qué pantalla, política, alcance y **todos** los ids de
  nodo (una fila por cada cien).
- La asociación (`monitoring_policy_binding`) guarda quién la autorizó (migración 0044). La primera persona conocida se
  conserva; las anteriores a este cambio quedan **desconocidas**, no se adivinan.
- `monpolicy.activated`: cuando el sistema activa ítems más tarde, un evento por nodo y política con quién lo autorizó, la
  asociación usada, el lote, las reglas aplicadas en ese momento y la cantidad. `monitored_item.created_by` lleva a esa persona.
- «Elegir después» no autoriza nada y no escribe autor.

**Fuera de alcance.** La selección manual por capacidad en la revisión del lote, los ítems por OID y la ficha del nodo no son
políticas y conservan sus propios eventos. El modo «automático» del catálogo (sin política) tampoco. Si otra persona edita
las reglas de una política ya asociada, el autor de la asociación no cambia: la edición queda en su propio evento y cada
`monpolicy.activated` guarda las reglas que se aplicaron.

## ADR-108 — Autodiagnóstico por módulo (2026-12-07, ampliación de M9, sin migración)

Cada módulo declara `selfcheck` en su manifiesto (`modules/<nombre>/selfcheck.py`) y reporta: prueba propia y barata,
dependencias, último éxito y última falla de lo que **ya registra**, y límites conocidos (texto corto con referencia a
la lista de pendientes de datos reales, que no viaja en la imagen). Se consulta en Sistema → «Estado por módulo» y en
`GET /api/v1/system/health/modules` (503 si alguno falla).

- La consulta normal **no abre conexiones**. «Probar ahora» (`POST`, con CSRF, permiso `selfhealth.probe`: operador) pregunta a
  las dependencias y a una muestra de hasta 3 equipos; el resultado se reutiliza 30 s.
- **Nunca se inicia sesión en un equipo:** SNMP hace un GET del grupo system; CLI solo abre el puerto TCP. ntfy se consulta en
  `/v1/health` sin tema ni token (el token solo lo tiene el worker): no demuestra que un envío funcione. El motor de IA usa su
  consulta de disponibilidad, sin generar texto.
- Un chequeo que falla o no termina en 20 s queda como «Con fallas» con solo el tipo de error; no oculta a los demás.
- No reemplaza la suite: `ok` significa que la prueba barata pasó, no que el módulo esté certificado.

## ADR-111 — Ninguna contraseña sin identidad verificada o autorización explícita (2026-12-10, migración 0047)

Decisión: cerrar las excepciones a la regla (sin identidad verificada no se envía ninguna contraseña) antes de operar con equipos reales.

1. **SSH:** se elimina la «transición» de ADR-070 (pantalla, ruta, ajustes y rama de conexión). Sin clave aceptada no hay
   credenciales, sin excepciones. La migración borra los ajustes `ssh.hostkey_report_*`.
2. **Telnet:** no puede verificar al equipo y viaja en texto plano. No se envía nada hasta que un administrador lo autorice
   **por nodo** (ficha CLI o en lote en «CLI › Identidad SSH»).
3. **Consola SAFE:** el prompt solo se ve después del login. No se envía la credencial hasta que un administrador confirme
   que **esa línea va a ese nodo**. Sin confirmación la línea no se abre. La comprobación del prompt se mantiene.

La autorización (`node_cli_consent`) guarda quién y cuándo, queda en auditoría (`cli.consent_grant` / `cli.consent_revoke`)
y se liga a lo que se vio: Telnet a dirección, puerto y **qué listas de credenciales** se enviarán; SAFE a servidor,
dirección, método, línea y credencial.

- **Se vuelve a comprobar en el momento de enviar, y no puede cambiar mientras sale.** Justo antes de la contraseña (en
  SSH, cuando la autenticación la pide) se bloquean (`FOR SHARE NOWAIT`) las filas que la permiten —nodo, credencial y su
  lista, clave aceptada o autorización, servidor de consolas—, se releen y el bloqueo se suelta apenas se escribe. Un cambio
  confirmado antes se ve; uno posterior espera. No se espera ningún bloqueo teniendo otro tomado (sin interbloqueos): si
  una fila se está escribiendo se reintenta unos 2 s y, si sigue, no se envía (`modules/cli/gate.py`). En SSH el bloqueo se
  suelta después del envío porque `asyncssh` no cede el control entre pedir la contraseña y escribirla (hay una prueba que
  lo verifica; revisarlo al subir de versión).
- Cada autorización de un envío en lote se confirma en su propia transacción y sin bloquear el nodo, para no cruzarse con
  un cambio de valores globales.
- **Todo cambio de lo cubierto anula, también si se deshace:** nodo, servidor de consolas, sitio, valores por defecto y
  listas de credenciales (disparadores). Cada anulación o retiro sube una **revisión** que nunca baja, así una pantalla
  cargada antes no puede volver a conceder. Un operador de inventario que cambia las credenciales de un nodo Telnet obliga a
  un administrador a autorizar otra vez. Guardar la misma lista no cuenta como cambio.
- Rotar la contraseña **dentro** de una credencial (solo administradores) no pide autorizar de nuevo; una sesión que ya
  estaba preparada con la anterior no la envía.
- La lista para autorizar en lote respeta la importación o selección, muestra la credencial y dice cuántos quedan.
- `tools/collect_cli.py` (herramienta suelta, fuera de la auditoría del producto): SSH solo a una clave que el operador
  guardó tras verificarla, sin leer la configuración SSH local (`-F /dev/null`; un equipo antiguo que dependa de opciones
  puestas allí dejará de conectar); Telnet solo con `--accept-cleartext-telnet`.

Límites: una autorización no verifica nada; un recableado o una suplantación en la ruta siguen pudiendo recibir la
contraseña (en SAFE no se envían comandos si el prompt es de otro equipo). Revocar no recupera una contraseña ya escrita. Los disparadores no dejan evento de auditoría propio (queda el cambio
que los causó). **Al actualizar**, los nodos Telnet y las líneas SAFE dejan de leerse hasta autorizarlos.

## ADR-112 — La community de un trap solo vale para los nodos que usan ese perfil (2026-12-14, sin migración)

**Contexto:** `trapd` aceptaba desde cualquier nodo conocido la community de cualquier perfil marcado «para traps», con una
caché de 30 s. Pedido del usuario: validar por nodo, como Zabbix.

**Decisión:** por cada datagrama, una consulta resuelve el nodo por la IP de origen y el perfil que le aplica (misma
precedencia que el sondeo: nodo → política del rol → sitio → por defecto; `inventory.applied_credential_id`). Se acepta
solo si ese perfil es v2c, está marcado y su community coincide. Sin caché. El conteo «nodos que pueden enviar traps» usa
la misma expresión. La credencial de respaldo del nodo no cuenta.

**Consecuencias:** una community dedicada solo a traps, distinta de la de consulta, deja de aceptarse (no hay campo aparte
por nodo). Una consulta más por datagrama.

## ADR-115 — Salud vigila la purga automática de métricas (2026-12-22, sin migración)

**Contexto:** en desarrollo la retención llevaba semanas sin ejecutarse (307.000 muestras vencidas) y nadie se enteró: la base
tenía 24 bases de datos y TimescaleDB solo reparte 16 procesos de fondo («out of background workers»). Al borrar las bases de
prueba, los trabajos corrieron solos.

**Decisión:** «Salud» (subsistema Almacenamiento) mide, con el catálogo de TimescaleDB y por separado: `retention_lag_d` (días que
lleva vencido el fragmento más viejo de `sample`, `sample_status`, `sample_1h` y, con el módulo `alerting`, `alert_event`),
`policy_idle_h` (horas desde la última ejecución correcta del trabajo más atrasado) y `policy_missing` (trabajos esperados que no
existen: retención de las cuatro tablas, compresión de `sample` y refresco de `sample_1h`). Un trabajo que empezó y nunca terminó
(`last_successful_finish = -infinity`) o que nunca corrió se mide desde la primera vez que Salud lo vio, con referencia propia por
trabajo (`app_setting` `selfhealth.job_first_seen`): recrear una política no da plazo nuevo a las demás. `retention_readable`
vale 1 solo si ambas lecturas funcionaron; una lectura que falla se registra (sin datos sensibles), cuenta como problema y **nunca
cierra un aviso abierto**: sin la métrica (recolector antiguo) el estado es «desconocido» y el aviso se queda como está. Más de 2
días de atraso, más de 48 h sin ejecutarse, un trabajo ausente o una lectura fallida dejan el subsistema en «Degradado» y abren
`system.storage.retention`, que se cierra solo con evidencia. Se compara con 6 decimales (sin redondeo grueso). Solo cuentan los
trabajos de los módulos activos. Una referencia «primera vez visto» ilegible, sin zona o en el futuro (el rol de los servicios puede
escribirla) se descarta y el trabajo empieza a contar desde ese momento. `apply_policies` y `apply_retention` ya no recrean una
política igual a la existente (el trabajo conserva su identidad e historial) y `apply_policies` recrea el refresco de `sample_1h`
si falta, así que «ztnms migrate» repara cualquier trabajo ausente.

**Límites:** el umbral es fijo (48 h) y no distingue un trabajo pausado a propósito; un fragmento vacío que nadie borró también
cuenta; el costo de consultar los fragmentos cada minuto no se midió en una base con muchísimos fragmentos.
## ADR-116 — Gestión de usuarios: perfil opcional, sesiones, desbloqueo y baja segura (2026-12-24, migración 0052)

Se completa la administración de usuarios sin cambiar el modelo de roles (lectura, operador, admin; ADR de roles vigente).
Decisiones: (1) nombre y correo son opcionales y solo informativos (no se usan para ingresar ni enviar mensajes); (2) el administrador ve
las sesiones activas de un usuario y puede cerrarlas todas; (3) puede desbloquear una cuenta bloqueada por intentos fallidos; (4) un
usuario solo se elimina si nunca ingresó ni aparece en la auditoría, porque la auditoría es de solo anexado y debe seguir identificando
a quien actuó; con historial solo se desactiva; nunca se elimina a uno mismo ni al último administrador activo; (5) la tabla de permisos
por rol se genera de `state.permissions`, así que no puede desalinearse del código. Quedan fuera: roles personalizados, LDAP/SSO y doble
factor (cada uno es un trabajo aparte).
