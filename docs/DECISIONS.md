# Registro de decisiones (ADR) — zt-nms

Formato: número · fecha · estado (propuesta/aceptada/reemplazada) · contexto · decisión · consecuencias.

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

## ADR-006 · 2026-11-13 · aceptada · Visión expandida: transporte, self-health, selección masiva
**Contexto:** el proyecto aspira a combinar lo mejor de LibreNMS (auto-discovery exhaustivo),
Zabbix (potencia y flexibilidad) y PRTG (simplicidad de reconocimiento de nodos). Producción
inicial con ~100 nodos, diseño para escalar a 10.000.
**Decisión:**
- Equipos de transporte (microondas, óptico, DWDM) como ciudadanos de primera clase con profiles
  propios y categorías de catálogo específicas (`transport_radio`, `transport_optical`, `transport_protection`).
- Discovery completo por vendor profile: el sistema descubre TODO lo que tiene un equipo según su
  perfil, no solo las métricas básicas. El operador elige qué monitorear.
- Selección masiva: políticas por vendor/POP/rol, perfiles de monitoreo reutilizables que se
  re-aplican automáticamente en cada re-discovery.
- NMS Self-Health: el sistema se monitorea a sí mismo (poller, DB, trapd, queues) con métricas
  en `system_metric` y pestaña «Sistema» en la UI.
- Correlación de ruta end-to-end: PE origen → transporte → PE destino, con análisis de impacto.
- Roadmap extendido a M15 con hitos claros para cada capacidad.
**Consecuencias:** el roadmap se extiende de M8 original a M15; los perfiles YAML crecen significativamente
por vendor; se necesita un laboratorio con simulación de equipos de transporte; la tabla `monitoring_policy`
y `monitoring_profile` se agregan al modelo de datos.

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

## ADR-010 · 2026-11-11 · aceptada · SNMP solo v2c; traps v1 y v2c
**Contexto:** las redes objetivo usan SNMP v2c; v3 agrega complejidad (usuarios, claves, engine IDs) sin
uso inmediato. Algunos equipos todavía envían traps v1.
**Decisión:** todas las consultas usan SNMP v2c. Credencial = comunidad: una comunidad por defecto que
configura el admin (guardada cifrada en BD, referenciada desde `app_setting`) y opción de sobrescribirla
por nodo. El receptor acepta traps v1 y v2c, valida comunidad e IP de origen; un origen desconocido se
guarda como evento `unknown_source` y una comunidad inválida como `invalid_community`, nunca se descartan.
SNMPv3 pasa al backlog; `snmp_credential.version` se mantiene para agregarlo sin migraciones disruptivas.
Los valores operativos (como la comunidad por defecto) viven en BD y se editan desde la web; la
configuración de despliegue sigue siendo solo por variables de entorno.
**Consecuencias:** ADR-038 (antes ADR-006) mencionaba "v3 con contextos" como alternativa del laboratorio: queda descartada.
El benchmark de librería SNMP pasa a M2.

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

## ADR-013 · 2026-11-11 · aceptada · Roadmap reordenado; IA + RAG como parte del producto
**Contexto:** con la prioridad de instalabilidad (ADR-008), la CLI (ADR-011) y la topología LLDP (ADR-012),
el orden anterior (empaquetado en M7, UI en M6, IA opcional en M8) ya no sirve.
**Decisión:** nuevo orden: M1 instalable mínimo (imagen con roles, compose completo, web con usuarios
argon2 + sesión por cookie y roles, `/health`, módulos, documentos, `make bundle` + `INSTALL.md`);
M2 SNMP v2c + fingerprint con alta de nodo en la web; M3 MIBs; M4 discovery + catálogo en la web;
M5 CLI + topología LLDP/CDP; M6 poller; M7 alertas + traps v1/v2c; M8 topología multi-fuente;
M9 IA + RAG. Backlog: SNMPv3, microondas (Huawei RTN 950/980, Ericsson; grabación `ericsson-ml`),
perfiles que requieren walks reales.
IA + RAG es parte del producto, activable: RAG sobre MIBs, eventos/alertas con etiquetas, inventario,
topología y documentos; pgvector + filtros SQL; backend configurable (GPU local, Ollama externo o API,
nunca `ollama-general` sin configuración explícita); agente de solo lectura que cita fuentes.
**Consecuencias:** la web existe desde M1 y cada hito agrega sus pantallas; el antiguo M6 "UI de operación"
se reparte entre M1, M2 y M4. `ZTNMS_AI_*` ya existe en la configuración; las tablas de IA llegan en M9.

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

## ADR-018 · 2026-11-11 · aceptada · Decisiones de implementación del hito M1
**Contexto:** plan de M1 aprobado con cinco decisiones (entorno de prueba Docker-in-Docker, primer admin,
puerto 8480 en 0.0.0.0, HTTPS fuera de M1, módulo de ejemplo `about`) más el punto de extensión de capas.
**Decisión:**
1. **Contrato de módulos:** `router` (páginas, `/m/<nombre>`) y `api_router` (REST, `/api/v1/<nombre>`) separados;
   `topology_layers` definido y validado por el cargador (ADR-014) aunque ningún módulo real lo use.
2. **Migraciones** dentro del paquete; rama `core` + una rama por módulo; se aplican `core` y los módulos activos;
   Alembic conoce las ramas de todos los módulos instalados (desactivar un módulo no rompe nada).
3. **Sesiones** en BD (cookie con token aleatorio, se guarda su sha256), CSRF por sesión + doble envío en el login,
   bloqueo de 5 min tras 5 intentos fallidos, argon2id. Errores de validación con savepoints; plantillas con una
   instantánea inmutable del usuario (lo exigieron los tests: `MissingGreenlet`/`DetachedInstanceError`).
4. **Frontend:** CSP estricta sin inline; solo htmx 2.0.11 vendorizado en M1.
5. **Imagen:** `python:3.12.15-slim-trixie` + uv 0.13.5, uid 10001, solo lectura, versión grabada en la imagen;
   compose de producto sin `build` y `pull_policy: never`; overlay de desarrollo con `build`.
6. **Bundle ≈ 1 GB**, casi todo la imagen `timescaledb-ha` (4,4 GB sin comprimir). Se acepta; si el tamaño
   molesta se evaluará una imagen de BD más chica con ADR.
7. **Pruebas de instalación:** servidor aislado `zt-test-dind` (Docker-in-Docker privilegiado, red `internal`
   sin internet, imagen de prueba con bash/coreutils/iproute2 como un servidor real); checks e2e solo por HTTP.
8. **Tests de integración en una BD aparte** (`ztnms_test`, creada y migrada al iniciar la sesión de pytest):
   nunca tocan los datos del stack de desarrollo. Se adoptó al cerrar M1, cuando un test con un helper
   impreciso cambió el rol del admin de desarrollo (corregido y restaurado).
9. **Actualización en M1:** M0 no tenía bundle, así que la prueba es `0.1.0-rc1 → 0.1.0` (mismo esquema).
   Las actualizaciones con cambios de esquema se ejercitan desde M2.
**Consecuencias:** cada hito siguiente cierra con `make bundle`, `make test-install` y
`make test-upgrade OLD=<bundle del hito anterior>`.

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

## ADR-022 · 2026-11-11 · aceptada · Decisiones de implementación del hito M2
**Contexto:** plan de M2 aprobado (agente v3 de laboratorio, ambas variantes AES, contexto v3 opcional, sin
perfil por defecto sembrado, nodos inalcanzables se guardan) con prioridad Huawei y diseño agnóstico de vendor.
**Decisión:**
1. **Laboratorio:** snmpsim con un motor por nodo (aislamiento real por IP). Nodo v3 = net-snmp `snmpd` que solo
   habla v3 y reenvía por proxy (`.1.0` y `.1.3`) un nodo snmpsim (plan A; snmpsim descarta v3 con contexto vacío).
   Variantes Reeder probadas contra snmpsim con contexto explícito. `cryptography` en el grupo `lab`.
2. **Cliente SNMP:** un `SnmpEngine` por operación (alta, prueba, fingerprint); errores clasificados por clase de
   pysnmp. Un timeout en `authPriv` se reintenta en `authNoPriv` para diagnosticar clave de privacidad o variante
   AES (net-snmp descarta en silencio lo que no puede descifrar).
3. **Variantes AES:** `AES-192/256` = Blumenthal, `AES-192-C/256-C` = Reeder; solo difieren con SHA-1/SHA-224.
   La variante que usa **Huawei VRP queda sin confirmar** hasta probar con un equipo real.
4. **Perfiles:** formato propio (`match`/`probes`/`extract`/`families`/`models`/`validation`), esquema estricto,
   motor sin nombres de vendor (test), `validation` por perfil ejecutada por tests y `make profiles-check`.
   Reglas de ATN y CX por convención de nombres, `validated: false`.
5. **Inventario:** `node.mgmt_ip` es `INET` (se convierte a texto al usarlo); `node.family` nueva; valores
   operativos (perfil por defecto) en `app_setting`.
6. **Actualización de módulos:** si `ZTNMS_MODULES` conserva el valor por defecto de una versión anterior, el
   instalador lo pasa al nuevo valor por defecto; un valor personalizado se respeta.
7. **Desarrollo:** `docker-compose.labnet.yml` conecta `zt-api` a `zt-lab-sim` cuando existe (Docker aísla las
   redes bridge; los tests desde el host no lo detectaban). Nunca va en el bundle.
**Consecuencias:** el poller (M7) debe compartir motores SNMP (ADR-021). Antes de producción conviene un walk
real anonimizado de ATN/CX y una prueba v3 contra un VRP real para fijar la variante AES.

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

## ADR-027 · 2026-11-11 · aceptada · Decisiones de implementación del hito M3
**Decisión:** (aprobadas por el usuario, D1–D6 + ajustes)
- **D1 MIBs:** en el bundle van solo MIBs IETF/estándar (texto versionado en `mibs/ietf/` con origen y sha256,
  compiladas en el build de la imagen). Las de vendor (incluida CISCO-CDP-MIB) se **importan** en cada
  instalación: subida de archivos o **importación masiva** (ZIP en la web o carpeta del servidor), compilación en
  segundo plano en el `worker`, resolución de dependencias entre archivos y reporte compiló/falló con motivo.
  En desarrollo se importan desde `lab/reference/librenms/mibs/` (son MIBs de fabricantes, no código de
  LibreNMS; prioridad huawei → estándar → cisco → raisecom → ericsson); nunca a git ni al bundle.
- **D2 Respaldos:** servicio `zt-backup` con la misma imagen de la BD (`pg_dump` siempre de la misma versión),
  `pg_dump -Fc` diario a un **directorio del host** (`ZTNMS_BACKUP_DIR`, por defecto `./backups` junto al
  compose), retención de N copias, registro `backup_run` y "respaldar ahora" desde la web. Reemplaza el diseño
  "tarea del worker + volumen" de ARCHITECTURE §12.1.
- **D3 Extracción:** pypdfium2 (texto PDF y rasterizado) + binario Tesseract (eng, spa) en la imagen; `.docx` y
  `.odt` con la biblioteca estándar (zip + XML), sin python-docx/lxml.
- **D4** `mibdb` es un módulo activo por defecto; el manifiesto suma el hook `post_migrate` (datos semilla
  idempotentes). Documentos, auditoría y respaldos son núcleo.
- **D5** Tesseract instalado en la VM de desarrollo para que `make test` cubra el OCR.
- **D6** M3 es un solo hito. Manuales oficiales en `lab/samples-docs/` solo para evaluar `.hdx`/`.chm`.
**Consecuencias:** imagen 361 → 510 MB (capa Tesseract 106 MB; 7-Zip 7 MB por ADR-028; pypdfium2 8 MB);
pysmi pasa a dependencia del producto (nunca descarga MIBs: solo lee archivos locales). Al implementar se
agregaron: el hook `post_migrate` (D4), la corrección de definiciones repetidas en MIBs de vendor (HUAWEI-MIB),
la restauración en servidor nuevo (el instalador conserva un `.env` copiado) y que un dump restaurado registre
su propia ejecución como correcta.

## ADR-028 · 2026-11-11 · aceptada · Manuales Huawei reales: `.chm` soportado, `.hdx` pendiente, límites
**Contexto:** evaluación (commit 9 de M3) con manuales oficiales del usuario en `lab/samples-docs/` (fuera de
git y del bundle): NE40E V800R022C00 Configuration Guide (23 PDF por volumen, hasta 23 MB y 3602 páginas),
NE40E V800R024C00 Feature Description (un PDF de 91,7 MB y 5672 páginas), Troubleshooting Guide en `.chm`
(16 MB, 1614 temas), guías de instalación y un brochure. No hubo `.hdx`.
**Resultados:** extracción de 11 701 páginas/temas en 31 s (sin OCR: todos tienen capa de texto); las
etiquetas de página del PDF coinciden con la numeración impresa (p. ej. página física 1001 = «959»), por eso
se citan ambas. Búsquedas reales («LDP session down», `"route-distinguisher"`, «BGP VPNv4 peer Idle»,
«ping vpn-instance») responden en 7–104 ms con el documento y la página correctos; el filtro por versión
V800R022 deja solo esos volúmenes. Consultas en español sobre manuales en inglés no encuentran nada (sin
traducción no hay forma; queda para la búsqueda semántica de M11).
**Decisión:**
- **`.chm` soportado:** el worker lo descomprime con 7-Zip (paquete `7zip` de Debian en la imagen, 6,9 MB),
  recorre los temas en el orden del índice `.hhc` y guarda cada tema como una sección con su ruta de títulos
  (`document_page.title`, migración 0008); se quitan las líneas repetidas en más de la mitad de los temas
  (copyright, «Next topic»). Rutas fuera de la carpeta descomprimida se ignoran.
- **`.hdx` (HedEx):** sin muestra no se implementa; hipótesis a verificar: paquete comprimido de HTML con
  índice, que encajaría en el mismo camino que `.chm`. Queda en el backlog hasta tener un archivo real.
- **Límites:** `ZTNMS_DOCS_MAX_MB` por defecto 200 (antes 50; el instalador sube el valor viejo si no se
  editó) y hasta 20 000 páginas por documento.
- `<` y `>` se indexan como `‹ ›`: los prompts y parámetros de la CLI (`<HUAWEI>`, `<interface-type>`)
  quedan buscables y se ven igual.
**Consecuencias / propuestas (no implementadas):** subir un ZIP con varios manuales (los volúmenes vienen así)
creando un documento por archivo con los mismos metadatos; sugerir vendor/familia/versión leyendo la portada
(«HUAWEI NetEngine40E V800R022C00SPC600»).

## ADR-029 · 2026-11-12 · aceptada · Validadores con SNMP + CLI; parsers por vendor/familia; muestras CLI reales
**Contexto:** parte de lo que valida MPLS no sale por SNMP o sale mal según vendor/versión (sesiones LDP, L2VC,
BFD; umbrales de ópticas). El usuario pide que las validaciones puedan usar comandos CLI de solo lectura, con
prioridad Huawei, y parsers probados con salidas reales anonimizadas.
**Decisión:** (ARCHITECTURE §5.1 y §7.1)
- Cada dato (`fact`) de una validación declara su fuente SNMP y, por vendor/familia (`perfil` o
  `perfil/familia`), el comando CLI y el parser de su salida. El comando se nombra por **clave** de la lista
  permitida del perfil; el texto del comando vive solo en el perfil (una sola lista permitida). Al cargar se
  verifica que la clave exista para esa familia y que el parser esté registrado.
- **Regla: lo que SNMP entrega bien se lee por SNMP; CLI solo para lo que SNMP no da o da mal.** "Da mal" se
  declara en el perfil (`snmp_unreliable`, con motivo y caso de prueba), nunca en la validación ni en la política.
  La evidencia registra la fuente usada.
- La lista permitida pasa a entradas `{command, parser, params}` con parámetros tipados (p. ej. `interface`,
  validado contra el inventario del nodo) y `session_setup` solo para quitar paginación. El esquema exige verbos
  de lectura (`display`/`show`).
- Parsers propios en Python (funciones puras → registros pydantic con el mismo esquema que el colector SNMP del
  dato), por vendor/familia. Prioridad Huawei MPLS: `display mpls ldp session`, `display mpls l2vc` /
  `display l2vpn`, `display bfd session all`, `display interface brief`, `display transceiver verbose`; luego
  Cisco `show mpls ldp neighbor`, `show l2vpn xconnect` / `show xconnect all`, `show bfd neighbors`. TextFSM /
  ntc-templates se evalúan en el ADR de librería CLI de M5 (recomendación: propios, la cobertura Huawei es pobre).
- Pruebas: fixtures sintéticos versionados (escritos para el formato, sin datos reales ni texto copiado de
  manuales) + salidas reales anonimizadas **fuera de git** (`lab/cli-samples/real/`, como los walks), test
  *skipped* si faltan.
- `tools/collect_cli.py` (Python estándar: OpenSSH del sistema vía pty y Telnet propio; lista cerrada de
  comandos de lectura por vendor + comandos de paginación; secretos por variable de entorno o pregunta sin eco)
  y `tools/anonymize_cli.py` (mismo `mapping.json` que los walks, así IPs y nombres coinciden entre walk y CLI;
  verificación de fugas con código 2). Se prueban contra el equipo simulado `zt-lab-cli`.
- Hitos: herramientas + `zt-lab-cli` en M4 (para juntar muestras temprano); formato de lista permitida, marco de
  parsers y parsers LLDP/CDP en M5; `collect` SNMP+CLI y parsers MPLS/BFD/interfaces/ópticas en M6.
**Consecuencias:** los perfiles crecen con `cli.allowed` estructurado y `snmp_unreliable`; el test de ADR-024 se
extiende a validaciones (sin OIDs ni texto de comandos). El usuario debe correr el recolector en su red para que
los parsers Huawei queden validados con salidas reales.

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

## ADR-031 · 2026-11-12 · aceptada · Decisiones de implementación del hito M4
**Decisión:** (aprobadas por el usuario: D1–D5, D7; D6 cambiada)
- **D1** Inventario descubierto (`node_component`), catálogo (`catalog_item`, `monitored_item`), políticas
  (`policy`), candidatos (`node_candidate`) y etapas (`node_stage`) son tablas del **núcleo** (migración 0009):
  las usan discovery, poller, topología y validadores. Las interfaces son `node_component` de tipo `interface`.
- **D2** La parte `discover` de los perfiles usa **OIDs numéricos**; el nombre de la MIB es solo etiqueta. Las
  MIBs de vendor no viajan en el bundle, así que el discovery no depende de ellas.
- **D3** Un solo motor de discovery declarativo con funciones de interpretación registradas por nombre (escala de
  sensores, potencia óptica). La base genérica de MIBs estándar también es un YAML (`profiles/base/`), recorrida
  por el mismo motor para todo equipo.
- **D4** Presupuesto de discovery por nodo (PDUs, segundos), nodos en paralelo y `max-repetitions` **en la
  política** (bajables por sitio/rol/nodo), con techos globales en el entorno (`ZTNMS_DISCOVERY_*`): la política
  nunca supera el techo. Por defecto 2000 PDUs, 120 s, 20 nodos en paralelo, max-repetitions 25. Valores
  conservadores sugeridos para la primera vez contra una red real en INSTALL.md.
- **D5** En M4 se crean `monitored_item` (activación), pero nadie los consulta hasta el poller (M8).
- **D6 (cambiada por el usuario)** Excel con **openpyxl** como dependencia de runtime (Python puro, dentro de la
  imagen, sin internet), no un generador propio.
- **D7** Herramientas de muestras CLI y equipo simulado `zt-lab-cli` en M4 (ADR-029).
- ATN/CX se cierran con `validated: false`; la validación con walks reales pasa al backlog (si llegan walks a
  `lab/recordings/real/` antes del cierre, se usan).
- El alta individual pasa por el pipeline (asíncrona en el `worker`); la web muestra el progreso por etapa.

## ADR-032 · 2026-11-12 · aceptada · Laboratorio VRP virtualizado (intento) y cierre de M4 sin él
**Contexto:** el plan `docs/plans/lab-vrp.md` (D1–D3) pedía 4 VRP (NE40E×3, CX) con containerlab + vrnetlab.
**Decisión:** se construyó la imagen vrnetlab desde los `.img` (VDI → qcow2) y se dejó versionada la topología,
los targets `make lab-vrp-up/down` y el chequeo de ≥ 32 GB; **ninguna VM arrancó** hasta el prompt (consola serie
muda con virtio e IDE, 5–10 min). Por instrucción del usuario, M4 se cierra validando los perfiles Huawei con las
grabaciones SNMP del simulador. Sin reglas iptables; red `zt-lab-vrp-mgmt` `--internal`.
**Consecuencias:** limitación conocida (OIDs de VRP virtualizado sin validar); pendiente conseguir qcow2 oficial u
otra configuración QEMU. Los artefactos de terceros (clon vrnetlab, imágenes) quedan fuera de git y del bundle.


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

## ADR-035 · 2026-11-13 · aceptada · M6 = poller, series de tiempo y vista de datos; el motor de reglas pasa a M7
**Contexto:** el flujo «agregar nodo → fingerprint → discovery → catálogo → activar → ver datos» funcionaba hasta el paso 4. Activar creaba
el `monitored_item` pero nadie lo consultaba (el módulo `poller` era un stub) y no había dónde ver datos. El usuario pidió completar ese
flujo antes del motor de reglas.
**Decisión:** (aprobadas por el usuario: D1–D5 recomendados)
- **D1** Renumeración: M6 = poller + series + vista de datos (antes M8); M7 = validadores con motor de reglas (antes M6); M8 = servidor MCP
  (antes M7). M9–M12 no cambian. Los ADR anteriores conservan su numeración de entonces.
- **D2** Gráficos como **SVG generado en el servidor** (sin librería JS, compatible con la CSP y verificable sin navegador).
- **D3** Modo del catálogo por defecto **«automático»**: los recomendados se activan al terminar el discovery.
- **D4** Se activan solos los ítems que el perfil marca como recomendados (estado, tráfico, errores, CPU, memoria, ópticas de interfaces
  activas), con el intervalo sugerido (300 s).
- **D5** Retención: crudo 30 días, agregado de 1 h por 365 días (`ZTNMS_RETENTION_*`).
**Consecuencias:** nueva migración 0012 (hypertables), servicio `zt-poller` en compose/instalador/bundle, versión 0.7.0. El chequeo de
`sysUpTime` (ADR-033 D1) queda para nodos sin ítems activos. El discovery sigue validado solo con grabaciones del simulador: la primera
prueba en red real debe hacerse con el diagnóstico de discovery.

## ADR-036 · 2026-11-13 · aceptada · M7 = alertas, eventos y traps v2c; renumeración y reparto de alcance
**Contexto:** el usuario pidió alertas y receptor de traps como siguiente hito, antes del motor de reglas de los validadores. Eso es el
«M9» del ROADMAP vigente.
**Decisión:** (aprobadas por el usuario: D1–D5 y las respuestas 1–5)
- **Renumeración:** M7 = alertas, eventos y traps v2c; **M7b** = el resto del antiguo M9 (canales de notificación, mantenimiento,
  disponibilidad, alerta de auto-monitoreo, traps v1/v3); M8 = validadores con motor de reglas (antes M7); M9 = servidor MCP (antes M8);
  M10–M12 sin cambio. Las referencias antiguas en ARCHITECTURE y en ADR anteriores conservan la numeración de su fecha.
- **Datos:** `event` (M5) sigue siendo el feed operativo del panel de inicio. Alertas y traps usan `alert_rule`, `alert` (fila mutable con el
  estado) y `alert_event` (hypertable append-only con todo lo ocurrido): un estado cambia, por eso no vive en la tabla append-only.
- **Reglas:** por tipo de métrica (`metric_key`), no por equipo; precedencia ítem > perfil de vendor (`alerts:`, que no contiene OID ni elige qué
  monitorear) > YAML de datos por defecto; las ópticas usan primero los límites del propio transceptor. Solo alertan los ítems activados.
  Se evalúan en un worker de `alerting` despertado por el poller (bus) al terminar cada ronda: módulos desacoplados.
- **Traps:** solo v2c; se aceptan únicamente communities de perfiles marcados «para traps» desde IP de un nodo conocido; el resto se registra
  como evento con límite de frecuencia. Criterio de la ráfaga: ≥ 99 % de 1.000 traps en 10 s (UDP no garantiza entrega: se mide y se informa).
- **ntfy (opcional, apagado por defecto):** URL, topic y token solo por variables de entorno (`ZTNMS_NTFY_*`), **nunca en el repositorio, en
  `.env.example` ni en logs**; mensaje con conteos por severidad, sin nombres de nodos ni sitios; el topic público de ntfy.sh no tiene
  autenticación (quien conozca el nombre lee los avisos): se recomienda ntfy autoalojado o un token. Las pruebas nunca envían a internet.
- **Benchmark de 1 hora del poller** (pendiente de M6): se hace en paralelo, no bloquea M7.
**Consecuencias:** migración 0013, módulo `alerting`, servicio `zt-trapd` (compose, instalador, bundle), versión 0.8.0.

## ADR-037 · 2026-11-13 · aceptada · M8 = POP (sitio con nemónico) e importación masiva; renumeración
**Contexto:** en la red real un sitio es un POP: ubicación física con un nemónico único (p. ej. `ZZ901`). Hasta ahora `site.name` era texto
libre. Hay unos 6.500 nodos y 8.000–10.000 POPs por importar desde Excel. (El prompt original citaba «ADR-006», que entonces ya existía (hoy ADR-038).)
**Decisión:** (aprobadas por el usuario)
- **POP = nemónico = sitio físico**, 1 POP → N nodos, nodo sin POP permitido (puede faltar). Los servicios lógicos (MPLS, VPN, túneles, LSP)
  **no pertenecen a un POP**: cruzan varios; las alertas y los datos cuelgan del nodo.
- **Aditivo, sin renombrar:** la tabla `site` y `node.site_id` se mantienen; se agregan `nemonico` (único, normalizado a `[A-Z0-9_-]`,
  máx. 20), `tipo` (lista validada y editable), `region`, `direccion`, `comuna`. `lat`/`lon` ya existen (validados ±90/±180). La UI y la API
  dicen «POP» (`/api/v1/pops`); `/api/v1/sites` sigue funcionando. Los ámbitos `site` guardados como datos (políticas, credenciales CLI,
  auditoría) no cambian.
- **Importación:** se extiende la alta masiva de `core/candidates.py` (no hay módulo paralelo). `.xlsx` leído en `read_only` con límites, el
  archivo **no se guarda**; la columna de community no se puede mapear; vista previa obligatoria; idempotente; auditoría solo con conteos y
  hash del archivo. Se puede importar solo POPs.
- **Extracción de nemónico:** reglas como datos editables (patrón por vendor/rol), con validación del segmento y vista previa; no hay reglas
  en el código. El nemónico puede venir de una columna externa.
- **Escala:** paginación, importación en segundo plano con progreso, descubrimiento automático escalonado con límite de concurrencia
  (`ZTNMS_IMPORT_*`), opcional. Límites por defecto: 20 MB, 50.000 filas, 5 descubrimientos concurrentes.
- **`.env`:** `make check-env` compara `ZTNMS_MODULES` con el valor de fábrica e imprime la línea; **nada reescribe el `.env`** (se respeta la
  personalización). El instalador solo actualiza valores que coinciden con un valor de fábrica anterior.
- **Datos de empresa:** los Excel reales, el diccionario de netmon y datos de producción **no entran al repositorio ni a los tests**; los
  tests usan filas sintéticas con IPs `198.18.0.0/15` y el descubrimiento automático apagado salvo contra el laboratorio.
- **Renumeración:** M8 = POP/importación (v0.9.0); validadores M9; MCP M10; topología multi-fuente M11; conectores M12; IA M13. M7b sigue
  pendiente. Los ADR anteriores conservan la numeración de su fecha.
- **Lab:** communities del snmpsim por familia de vendor; credenciales SNMP del lab se siembran con un script de lab (no migración).
**Consecuencias:** migración aditiva 0014, sin módulo nuevo (`ZTNMS_MODULES` no cambia), versión 0.9.0.

## ADR-038 · 2026-11-11 · aceptada · Decisiones de implementación del hito M0 (antes ADR-006)
**Contexto:** plan de M0 aprobado por el usuario con cinco decisiones; durante la implementación
aparecieron detalles de snmpsim que obligaron a ajustar el laboratorio.
**Decisión:**
1. **Versiones:** cotas mínimas en `pyproject.toml` = versiones verificadas en M0; versiones exactas en
   `uv.lock`. BD: `timescale/timescaledb-ha:pg16.15-ts2.31.0` (PostgreSQL 16.15, TimescaleDB 2.31.0,
   pgvector 0.8.7), tag fijo en lugar de `pg16`.
2. **Migración 0001** solo habilita las extensiones `timescaledb` y `vector` (sin tablas).
3. **Sin imagen de la app en M0:** Alembic corre desde el host (`make migrate`). El Dockerfile y el
   contenedor `zt-migrate` llegan en un hito posterior. `ZTNMS_DB_HOST/PORT` en `.env` son la vista
   desde el host (127.0.0.1:5433); los contenedores de la app recibirán `zt-db:5432` desde compose.
4. **Laboratorio snmpsim:** un contenedor con una IP secundaria por nodo y **una comunidad propia por
   nodo** (snmpsim elige archivo por comunidad). Se descartó la selección por IP de snmpsim (directorios
   con nombre md5, no documentado). Grabaciones LibreNMS fijadas a commit + sha256, fuera de git (GPL).
5. **Tests de integración:** `make test` corre unit + integración; si la BD o el laboratorio no están
   arriba, fallan con un mensaje que indica el comando a ejecutar (nunca se saltan). `make test-unit`
   corre sin infraestructura.
6. **Lint:** se ignora `S508` de ruff (SNMPv1/v2c inseguro) porque v2c es requisito del producto.
**Consecuencias:** el laboratorio no prueba que un nodo rechace la comunidad de otro nodo (limitación
documentada en `docs/LAB.md`). Si eso se vuelve necesario (p. ej. en M1 para credenciales por nodo),
se evalúa un proceso snmpsim por nodo o v3 con contextos.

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

## ADR-044 · 2026-11-14 · aceptada · M11 — Perfiles de transporte: radio MINI-LINK, ópticas de Raisecom/Ericsson y capa de transporte en la topología
**Contexto:** el ROADMAP pide equipos de transporte (microondas, óptico, DWDM) como ciudadanos de primera clase. La regla del usuario para
este hito: **ningún OID inventado ni de memoria** (cada OID sale de una MIB presente en `lab/reference/librenms/mibs`, compilada con el compilador del
repo; si la MIB no está o no compila, la familia no se implementa), no se copia LibreNMS, no se modifican las grabaciones existentes del lab.
**Qué se verificó y con qué (leer esto antes de confiar en un dato):**
- **Grabaciones reales del lab** (`librenms/*`, equipos de verdad): MINI-LINK TN `.16` (potencia Tx/Rx, estado Tx, frecuencia, temperatura de la RAU,
  ES/SES/BBE/UAS por terminal, capacidad del *bit pipe*: 25 ítems en `transport_radio`); Raisecom ROS `.14` (DDM de SFP: 8 ítems con umbrales); Ericsson
  SSR 8020 `.15` (DDM de transceptores: 62 ítems con umbrales). Las escalas salen del DESCRIPTION de cada objeto (p. ej. `xfRFCurrentInputPower` =
  valor/10 dBm; ROS y Ericsson en milésimas de dBm y de grado).
- **Solo con el nodo FICTICIO** `synthetic/ericsson-minilink-ficticio` (`.23`, valores **inventados**, `lab/scripts/gen_ericsson_minilink_ficticio.py`; marcado
  como ficticio en el nombre, el README de `lab/recordings/synthetic/` y `docs/LAB.md`): la tabla `xfCarrierTerminationTable` (estado de la portadora,
  ACM actual y máximo seleccionado, capacidad actual y con licencia) y la regla de modulación. Los OIDs son los de XF-RADIOLINK-RLT-MIB (compila), pero
  **ningún TN real del lab respondió esa tabla**: queda sin verificar contra un equipo real.
- **Solo con la MIB, sin datos de ningún tipo:** nada se implementó en ese nivel (la regla es no implementar lo que no se puede ni leer).
**Decisión (lo que se implementó):**
- **11.1 Perfiles.** `ericsson-minilink-tn`: tablas `xf_radio`, `xf_rau`, `xf_term_perf`, `xf_term_capacity`, `xf_carrier` (categoría nueva `transport_radio`).
  `ericsson-ipos` (`eri_optics`) y `raisecom-ros` (`ros_optics`) leen su DDM **dentro de la categoría `optics` y con las métricas `optic.*` que ya usan
  Huawei y Cisco** (no se creó una categoría paralela: las alertas por umbral y los límites del propio transceptor ya aplican). Mismo sondeo de
  existencia que M10 (una tabla ausente cuesta un GETBULK y ningún error).
- **Decisiones de datos:** Tx = 255 (fuera de rango según la MIB; coincide con Tx apagado en la grabación) se descarta; Rx = -99,9 dBm se conserva (es
  «en el piso» y debe alertar). El Rx de una radio que no transmite (apagada o *standby* de la protección) **no se recomienda** (leería siempre el piso y
  daría un falso «Rx perdido»); `radio.tx_status` considera sano `txOn` y `txStandby`. La corriente de bias de Ericsson **no se lee**: la MIB dice
  «unidades de 100 µA» pero la grabación daría 3,7 A, así que la unidad queda sin verificar (discrepancia MIB/datos anotada en el perfil).
- **11.2 Catálogo y políticas.** `transport_radio` entra en el catálogo por categorías de M10 (contador, ★, seleccionar todo, filtros) y en las políticas
  de monitoreo con los mismos selectores cerrados, sin OIDs (verificado en la web contra el nodo ficticio). Interruptor `discover_transport_radio` e
  intervalo `interval_transport_radio_s` en la política de discovery.
- **Reglas de alerta por defecto** (`alerts/default.yaml`): Rx de radio bajo umbral (aviso < -75 dBm, crítico < -90 dBm; **son valores de partida**, no
  salen de ninguna MIB: se editan por red), transmisor apagado, portadora caída o degradada. **Caída de modulación respecto de la máxima:** el motor
  juzga una métrica por regla, así que se compara la capacidad actual (`radio.capacity_actual`) con el techo que el propio equipo informa
  (`xfCarrierTermActualLicensedCapacity`, la capacidad del ACM máximo seleccionado) como límite del ítem; la regla `device:capacity-below-max` existe
  **solo para las radios que informan ese techo** (si no hay dato, no hay regla). No se asumió ningún orden entre perfiles ACM.
- **11.3 Topología.** `topology_link.kind` admite `transport` (**migración 0022**: el CHECK solo aceptaba `descriptor`). Un enlace inferido de la
  descripción de una interfaz es `transport` cuando esa interfaz tiene lecturas de radio en el catálogo del nodo (la clasificación se recalcula con
  el resto de los enlaces inferidos). El grafo lo marca (`kind`/`layer`, clase `transport`), el front end lo dibuja punteado y grueso, y el filtro
  «Ocultar capa de transporte» (`hide_transport`) lo oculta; los colores de estado no cambian (un enlace inferido sigue en violeta). Panel propio.
**Qué quedó fuera y por qué:**
- **`transport_optical`** (lambdas, OSNR, amplificadores): no hay datos de longitud de onda ni de amplificadores en ninguna grabación y OPT-IF-MIB (RFC
  3591) no está en el repo. El DDM por puerto de Raisecom y Ericsson va a `optics`, que ya existía.
- **`transport_protection`** (SNCP/MSP, anillos, contador de conmutaciones): `HUAWEI-APS-MIB` compila pero ninguna grabación la trae; Raisecom
  (anillo) y Ericsson (`xfRAUProtectionPath` es solo un atributo) no ofrecen un contador de conmutaciones. **La regla de alerta de conmutación de
  protección queda solo documentada**, sin implementar. No se creó una categoría vacía.
- **Huawei RTN/OptiX:** `OPTIX-RTN-ODU-MGR-MIB` y `OPTIX-BOARD-MANAGE-MIB` **no compilan** (error de gramática); `OPTIX-NE-MIB` y `OPTIX-MISC-MIB` sí, pero
  sin datos. **Cisco coherente** (pre-FEC, CD, PMD, OSNR): `CISCO-OPTICAL-MONITOR-MIB` compila, sin datos.
- **BER y SNR/MSE de radio:** la MIB de MINI-LINK solo expone el *umbral* de alarma de BER (`xfCarrierTermBerAlarmThreshold`) y `xfPMCurrentBBER`, cuya
  unidad es ambigua (sintaxis de contador, descripción de razón); no se encontró ningún objeto de SNR o MSE en los módulos XF. Se leen los **contadores
  de bloques con error de fondo** (BBE) y ES/SES/UAS, que sí tienen unidad clara.
- **Enlaces de transporte por LLDP o por el nombre del extremo remoto** (`xfTermSysName`): no se implementó; hoy el enlace `transport` nace solo de la
  descripción de la interfaz (ADR-041). Los índices de la tabla de terminales (`entLogicalIndex`) no son los `ifIndex` de los puertos de radio, así que
  no se puede enlazar con certeza.
**Consecuencias:** migración 0022; `ZTNMS_MODULES` no cambia (sin módulo nuevo); nodo ficticio `.23` en el lab (hay que reiniciar `zt-lab-snmpsim` para
cargarlo); `HUAWEI-ENTITY-EXTENT-MIB` **sí compila** con el parche de símbolos duplicados del importador (la nota de las instrucciones internas del proyecto que decía lo contrario
estaba desactualizada). El criterio de «terminado» de 11.x se cumple **a medias**: potencia en el TN real y modulación solo en el nodo ficticio; **BER no**.
La capa de transporte no se vio en un navegador (sin navegador en la VM); se verificó en el JSON del grafo, el HTML y los tests.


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
- **Decisión:** cada categoría del catálogo tiene una lista fija de opciones en español simple (`core/expected.py`; aprobada como `docs/plans/capacidades-borrador.md`, commit `bc9a53e`): p. ej. «Salud del nodo» = CPU, RAM, Temperatura, Voltaje, Velocidad de ventiladores, Uptime. Cada opción nombra las métricas que la cubren. La lista se muestra **siempre igual**, en la importación, en la ficha del nodo y en las políticas; el estado de cada opción lo decide lo que hay detrás.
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

## ADR-049 · 2026-11-16 · aceptada · Auditoría de arquitectura: lecturas parciales, carriles CLI/SNMP y cobertura real
Origen: una auditoría externa (commit auditado `2c4771d`). Se verificó cada hallazgo contra el código; aquí lo aplicado. Todo sigue siendo zero-template: nada de esto añade listas de OIDs ni métricas por modelo.
- **#7 Resultados parciales SNMP:** `snmp_reader` lee por PDU y ya no descarta lo leído si una posterior falla. Se separa la **evidencia de que el nodo respondió** (alguna PDU contestada: `Reading.ok`) del **error de cada ítem** (`item_errors`: «lectura interrumpida: …» o el error del equipo). Un `error-status`/respuesta mal formada solo pierde su PDU y se sigue; un timeout o rechazo detiene la ronda. Sin ninguna PDU contestada sigue siendo «sin respuesta».
- **#3 Carriles CLI y SNMP:** un trabajo CLI ya no toma el semáforo compartido `poller_max_inflight` (solo el carril SNMP lo usa); espera su cupo CLI un máximo de `ZTNMS_POLLER_CLI_WAIT_S` (60 s) y, si no lo logra, queda como **error propio del ítem** («cola CLI llena»). La cola CLI por tick se acota a 2 × `ZTNMS_POLLER_CLI_SESSIONS`. `cli.service.run_commands` se divide en `prepare` (BD: valida claves y parámetros, resuelve credenciales) y `execute` (red, sin BD); el poller cierra su sesión de PostgreSQL antes de contactar al equipo. **Pendiente explícito:** las expresiones regulares configurables siguen acotadas solo por forma (largo ≤ 200, sin repeticiones anidadas ni referencias) y por el tamaño de la salida (≤ 200 000 caracteres); **el tiempo de evaluación NO está acotado** (el motor `re` no se puede interrumpir ni sacar del bucle sin un subproceso o la librería `regex`; decisión pendiente).
- **#5 Cobertura real (`core/coverage.py`):** el layout esperado de shards sale de los propios ciclos (`poller_cycle.shard`, mayor `total` del último día) y un shard está vivo si reportó en los últimos 5 min; el nodo pertenece al shard `id % total`. Un shard sano **ya no oculta** a uno caído (antes bastaba cualquier ciclo reciente) y un nodo con **solo ítems CLI no cuenta** como cubierto por el poller SNMP: el chequeo alternativo sigue cubriendo ambos. La interfaz distingue **recolector caído**, **sin respuesta** (equipo), **lectura vencida** (más de 3 intervalos desde la última lectura válida, mínimo 10 min), **sin lectura válida aún** (no se pudo verificar) y **solo ítems CLI**; se ve en la lista de nodos, en el estado actual del nodo y en `/api/v1/system/health` (`coverage`; 503 si un shard no reporta). Sin migración.
- **Pendientes de la auditoría:** #9 (hecho, ADR-056), y (hecha en ADR-055) la prueba de arranque en frío del #5. Hechos: #7, #3, #5 (aquí), #1 (ADR-050), #8 (ADR-052), #2 (ADR-053) y #6 (ADR-054).

## ADR-050 · 2026-11-16 · aceptada · Identidad SSH de los equipos (auditoría #1)
- **Problema:** `known_hosts=None` aceptaba cualquier clave: un tercero podía hacerse pasar por el equipo y capturar la contraseña CLI.
- **Decisión:** una clave solo es **verificada** (`trusted`) si alguien comprobó su huella SHA256 por una vía confiable (inventario, verificación independiente, aprobación tecleando la huella); lo que una conexión observa es **pendiente** (`pending`) y nunca se confía por sí mismo. Tabla `ssh_host_key` (migración 0028, aditiva; no confía en nada por sí sola).
- **Dónde se aplica (un solo punto):** `cli.service` (`prepare` carga las huellas y el modo desde la BD; `execute` verifica sin BD; `finish` persiste observaciones, eventos y alerta). Lo atraviesan la consola web, el probador de ítems, los ítems CLI del poller, el discovery y LLDP; va **debajo** del guardia de comandos (lista cerrada, solo lectura) y no depende de perfil ni modelo (Zero Template).
- **Cómo:** `SshTransport.open` lee la clave del equipo **sin autenticar** (`get_server_host_key`), decide por la huella y conecta **fijando** el login a esa clave (`known_hosts=([clave],…)`, tipo de clave verificado): una clave que cambie entre las dos conexiones detiene el login antes de autenticar (`unstable`). Costo: un handshake extra por sesión CLI (los ítems CLI tienen mínimo de 300 s y LLDP se refresca cada 12 h).
- **Reglas:** (1) nodos e instalaciones nuevas: `enforce` (sin huella verificada no se envían credenciales); (2) un nodo con huella verificada **siempre** la exige: una distinta bloquea antes de autenticar, registra el evento `ssh_key_changed` y abre una alerta interna deduplicada por nodo y destino (`ssh-hostkey:<nodo>:<host>:<puerto>`, crítica); (3) `CliHostKeyError` no es un `CliAuthError`: **el fallback de credenciales solo ocurre tras verificar la identidad y ante un rechazo de autenticación**; (4) **transición** explícita y con fecha (máx. 90 días) que habilita un administrador para los nodos que ya existían y aún no tienen clave verificada: se conectan como antes y la clave queda pendiente (es una ventana de riesgo: aviso permanente con el número de pendientes y la fecha); los nodos nuevos no entran en ella.
- **Aprobación:** el administrador debe **teclear la huella** comprobada por otra vía y debe coincidir con la observada; la clave anterior pasa a `revoked` y la alerta se cierra. Una captura directa (`ssh-keyscan`, «Observar ahora») entra como `pending`. **Importación en lote** (CSV `ip_gestion,huella_sha256[,puerto]` o líneas `known_hosts`): el administrador **declara** el origen; un inventario/verificación independiente crea `trusted`, una captura directa solo `pending`; vista previa con nodo, IP de gestión, puerto y huella; auditoría con la fuente, el usuario y el hash del archivo.
- **Estado del nodo:** con SSH pendiente el discovery SNMP sigue; el CLI queda **«CLI pendiente de verificar»** (aparte del estado SNMP: lista, ficha y contador del lote de la importación) y LLDP queda *omitida* con el motivo «identidad SSH pendiente de verificar»; al verificar la clave se reintenta **solo** la etapa LLDP de esos nodos.
- **Pruebas:** un servidor SSH en proceso cuenta los intentos de autenticación: clave desconocida y clave cambiada = **cero intentos** (con dos juegos de credenciales configurados); clave que cambia entre la observación y el login = cero intentos; con la identidad verificada y la contraseña rechazada se prueba el siguiente juego (después de verificar); transición solo para nodos existentes; huella verificada exigida durante la transición; lectura real contra `zt-lab-cli` con su clave verificada (el simulador genera una clave nueva en cada arranque).
- **Fuera de alcance / pendiente:** Telnet (sin identidad; segmentación de gestión, auditoría #4); `ntfy` para el cambio de clave; autorización de comandos en el equipo (AAA); varias claves de host con tipos distintos se juzgan por el tipo ya verificado. El simulador del lab no se registra solo: los tests registran su clave por la «vía confiable» del laboratorio (`tests/integration/cli_lab.py`).

## ADR-051 · 2026-11-16 · aceptada · Flujo de lotes: Importar → Descubrir → Elegir qué monitorear → Verificar muestras
- **Contexto:** incorporar lotes de 100 a 1.000 nodos sin activar a ciegas lo que cada equipo expone ni revisar nodo por nodo. Reutiliza `import_jobs` (tandas), el catálogo que guarda `discovery/stages.py` y las reglas de `monpolicy` (mismo `Match.only` del vocabulario de capacidades, ADR-047). Sin migración.
- **Importar:** la vista previa ofrece **«Importar y descubrir»** como acción principal y **«Descubrir y aplicar esta política automáticamente»** solo si se eligió una selección para el lote; «Solo crear los nodos» queda aparte. Sin `action` (clientes anteriores, API) se conserva el comportamiento de siempre.
- **Descubrir y revisar:** los nodos del lote llevan `attrs.import_review`. Mientras lo tengan, el discovery **guarda el catálogo** pero **ningún camino activa ítems nuevos**: se revisaron todos (política vinculada por alcance, las categorías con que se importó el nodo, los ítems por OID del lote y el modo de catálogo `auto`) en `discover_stage` y `catalog_stage`. Lo que ya se monitorea y las excepciones del nodo no se tocan. «Cerrar la revisión» quita la marca y los nodos vuelven a seguir las políticas.
- **Elegir por lote (`core/batch_review.py`, `/m/discovery/bulk/{lote}/review`):** el catálogo observado se agrupa por **capacidad** (vocabulario cerrado de `expected`; lo que no nombra ninguna va a «otros de esta categoría») y se filtra por POP, rol, familia y resultado del discovery (completo / parcial / falló / sin terminar). Por capacidad y nodo: **encontrada** (hay un ítem en su catálogo), **no observada** (no está y el discovery del nodo se **completó**) o **pendiente de verificar** (no está y el discovery fue parcial, falló o no terminó). La vista previa dice cuántos ítems y nodos se activarían (`monpolicy._plan`: respeta las excepciones y no cuenta lo ya monitoreado).
- **Activar:** `POST …/review/apply` aplica la selección sobre el **catálogo guardado**, en tandas de 100 nodos con commit por tanda, **sin consultar los equipos**; repetirla no duplica (`monitored_item.catalog_item_id` es único y `apply_rules` salta lo existente). Se audita (`batch.activate`). Un nodo con SNMP operativo y SSH pendiente se activa como los demás (su CLI queda «CLI pendiente de verificar» y LLDP pendiente por identidad, ADR-050).
- **Verificar (`…/results`):** cuenta los ítems activos de los nodos del lote como **esperando primera muestra** (sin muestra válida posterior a su activación), **midiendo** (`last_at ≥ created_at`) y **error de lectura** (`last_error`); cada contador abre su lista paginada (50 por página). Las brechas («No observada» / «Pendiente») abren la lista de nodos con el camino para cubrirlas (ítem por OID, comando CLI o script en el nodo, y las MIBs).
- **Escala:** con 1.000 nodos sintéticos (catálogo guardado, 70 % completo, 10 % parcial, 10 % fallido, 10 % sin terminar) la pantalla de revisión responde en ~0,4 s, la activación de 2.400 ítems en ~0,5 s y las listas paginadas en < 0,3 s.
- **Límites:** «no observada» es relativa al alcance del discovery de cada nodo (si el perfil no consulta una tabla, no la verá); la activación corre dentro de la petición (en tandas): para decenas de miles de nodos convendría un trabajo en segundo plano; el ítem por OID **de todo el lote** sigue en la vista previa de la importación (aquí solo por nodo).

## ADR-052 · 2026-11-16 · aceptada · Umbrales de lote: borrador hasta confirmar y una regla por ranura (auditoría #8)
- **Problema:** el umbral de un lote escrito en la vista previa se guardaba ya en vigor, descartar la importación no lo borraba y enviar el formulario dos veces creaba reglas duplicadas.
- **Decisión (migración 0029, aditiva y reversible):** `alert_rule.draft`. Una regla escrita en la vista previa es un **borrador**: el evaluador lo ignora (`operator_rules`) y la lista global de reglas no lo muestra; **confirmar** la importación lo pone en vigor (`candidates.publish_batch_rules`) y **descartarla** lo borra (`drop_batch_drafts`). Una vez confirmada la importación (hay un `import_job`), una regla nueva entra en vigor de inmediato. La **cancelación parcial** después de confirmar conserva los nodos creados y sus reglas, como antes.
- **Una regla por lote, métrica, severidad y operador:** índice único parcial `uq_alert_rule_batch_slot`; la migración reduce los duplicados anteriores a la más nueva. Enviar el formulario otra vez **actualiza** la regla (o, si dos envíos coinciden, el que pierde la carrera actualiza la ganadora); la desactivación («tombstone») de la misma severidad y condición ocupa la misma ranura.
- **Precedencia intacta:** global → lote → nodo → ítem; la regla de un lote solo llega a los nodos de ese lote, respeta la excepción de un nodo y, al quitarla, vuelve a aplicarse la global donde corresponde (probado con las reglas reales de la base).

- **Adenda ADR-051 (2026-11-16) · «Elegir qué monitorear» ampliada:** (1) las capacidades del vocabulario (ADR-047) se agrupan en **Salud, Interfaces, Ópticas, Routing, MPLS, Topología, Alarmas y Transporte** (categorías → sección en `batch_review.SECTIONS`); CPU/RAM, estado de ventilador/rpm, temperatura del equipo/del transceptor y Rx/Tx de las ópticas ya son capacidades distintas. (2) Lo que el catálogo trae y el vocabulario no nombra va en **«Otras capacidades descubiertas»**, por métrica (`metric_<categoría>__<métrica>`), con el mismo conteo por nodo; se activan por ítem con el intervalo sugerido y respetando las excepciones del nodo. (3) Columnas **Encontrada · No observada · Pendiente · Acción**, cada conteo abre sus filas (`/found`, `/gap`). (4) **Confirmación en dos pasos:** la vista previa dice nodos, ítems, **intervalo** y **cuáles ya estaban activos**, por capacidad; el botón de confirmar manda los números vistos (`expect_items`/`expect_nodes`) y, si ya no coinciden, vuelve a la pantalla con los nuevos. (5) **«Ver brechas»** explica el motivo conocido por nodo (discovery fallido, parcial o sin terminar; identidad SSH sin verificar para Topología; capacidad no expuesta tras un discovery completo) y ofrece lo que corresponde: **reintentar el discovery** (por nodo o del filtro, sin activar nada: `batch.retry_discovery`), **verificar la clave SSH**, **probar un OID**, **importar una MIB** o **incorporar un comando autorizado** (la lista cerrada del perfil). Sin evidencia dice que no la hay. Detección continua de loops L2: M17 del roadmap, fuera de este cambio.

## ADR-053 · 2026-11-16 · aceptada · Elegibilidad de cada clave CLI por uso (auditoría #2)
- **Problema:** la consola exigía `web`, los ítems aceptaban cualquier clave sin parámetros (incluida la del colector LLDP) y el discovery usaba la suya sin que nada lo dijera: la política estaba repartida entre las rutas y el servicio no sabía para qué se pedía una clave.
- **Revisión de lo que usa hoy cada flujo (47 claves en 10 perfiles):** **consola** (`/m/cli/nodes/{id}/run`): las claves del menú (`web`, las 47); **ítem** (probador de ítems y poller): las claves sin parámetros (38 hoy); **discovery**: solo `lldp_neighbors` (la clave con `parser`, 5 perfiles: cisco-ios, cisco-iosxe, cisco-iosxr, huawei-vrp, raisecom-ros). Nada más llama a `run_commands`/`prepare`.
- **Decisión:** `AllowedCommand.uses` ⊂ {`console`, `item`, `discovery`}. Sin declararlo se deriva del propio comando y **conserva lo que hoy está autorizado**: consola si `web`; discovery si un colector la interpreta (`parser`); ítem si no lleva parámetros **y ningún colector la interpreta** (el comando de un colector no es algo sobre lo que apuntar una expresión regular: `lldp_neighbors` deja de ofrecerse como ítem; sigue en la consola y en el discovery). Se puede ampliar o restringir en el perfil (`uses: [console, item, discovery]`); un comando con parámetros solo puede ser de la consola.
- **Dónde se aplica (un solo punto):** `cli.service.prepare`/`run_commands` reciben `use=` (obligatorio, sin valor por defecto) y llaman `CliSpec.check_use` **antes** de resolver credenciales y de abrir cualquier conexión: una clave fuera de la lista, o no autorizada para ese uso, no llega al transporte. Consola, probador de ítems, poller y LLDP pasan su uso; una clave retirada del perfil deja de ejecutarse aunque un ítem antiguo la referencie (el poller lo registra como «comando rechazado»). Se mantiene la validación de interfaz contra el inventario del propio nodo.
- **Cierre de sesión:** el `quit` del perfil ahora también pasa por `guard_line` (antes se escribía directo); es lo único que se envía además de los comandos y del `session_setup` (solo quita paginación).
- **Pruebas:** un transporte simulado cuenta conexiones y registra cada línea enviada: la clave LLDP funciona desde el discovery (`screen-length 0 temporary`, `display lldp neighbor`, `quit` y nada más); desde un ítem se rechaza con **cero conexiones**, tanto por el servicio como por el poller con un ítem anterior; la consola la sigue ejecutando; una clave ordinaria sirve como ítem y se rechaza para el discovery; la clave retirada del perfil, cero conexiones. Sin migración.

## ADR-054 · 2026-11-16 · aceptada · Sin doble agendado con `poller_per_node` > 1 (auditoría #6)
- **Demostrado primero:** con `poller_per_node=2`, un lector simulado que no contesta y dos `tick()` seguidos, el segundo volvía a agendar **los mismos ítems del mismo nodo** (ids de catálogo repetidos). Causa: el tick solo salta un nodo cuando sus trabajos en curso alcanzan `poller_per_node`, y la consulta de ítems vencidos no sabe cuáles están en vuelo (`last_polled_at` se actualiza al guardar, no al empezar).
- **Corrección (sin migración):** el poller **reserva** los `monitored_item` de cada trabajo que arranca (`Poller.reserved`, antes de cualquier `await`) y `plan(..., skip_items=…)` los excluye en la propia consulta (`m.id <> ALL(:skip)`); un segundo trabajo del mismo nodo solo existe si hay **otros** ítems vencidos. La reserva se **libera siempre** al terminar el trabajo (respuesta, error o cancelación: `finally` de `_one`), de modo que un ítem cuya lectura falló o se canceló puede volver a agendarse en el siguiente tick.
- **Pruebas** (`test_poller_double_schedule.py`): el mismo ítem no se agenda dos veces; un ítem nuevo que vence durante el primer trabajo sí obtiene un segundo trabajo (solo con él); un trabajo que revienta libera sus ítems y se vuelven a planear; uno cancelado también libera la reserva y el cupo del nodo; el control de un cupo por nodo.

## ADR-055 · 2026-11-16 · aceptada · Shards esperados desde la configuración (cierre de la prueba de arranque en frío del #5)
- **Reproducido:** con `0/2` en marcha y `1/2` nunca arrancado, el layout salía solo de los ciclos: sin ningún ciclo en el último día no había layout (todo «sin poller»), y el shard que nunca reportó no se distinguía de uno que se cayó («recolector caído», en rojo).
- **Corrección (sin migración):** variable nueva `ZTNMS_POLLER_SHARDS_TOTAL` (0 = aprenderlo de los ciclos, como antes). El total esperado es el mayor entre ese valor y el visto en los ciclos; `Shards.never` lista los índices esperados sin ningún ciclo. Estado nuevo `no_first_report` («sin primer reporte», nivel aviso): cobertura degradada **sin** tocar `mon_status` — el chequeo alternativo sigue cubriendo esos nodos, así que no figuran caídos por esto. `/api/v1/system/health` da 503 con `coverage.shards.never_reported`.
- **Prueba** (`test_coverage_first_report.py`): sin ciclos y con el total configurado ya hay layout; con solo `0/2` los nodos de `0/2` están «al día», los de `1/2` «sin primer reporte» y `up`; al llegar el primer ciclo de `1/2` todo vuelve a «al día» y la salud a 200.
- Con la variable en 0, un layout aprendido sigue marcando el shard ausente como `never` si no tiene ciclos en la ventana de un día.

## ADR-056 · 2026-11-16 · aceptada · Reglas del operador indexadas una vez por pasada (auditoría #9)
- `Evaluator.run_once` construye un `RuleIndex` (por métrica, capa y ámbito: global, lote, nodo, ítem) una sola vez y `rules_for` consulta ese índice en vez de recorrer toda la lista por cada ítem y capa. Cada grupo conserva el orden de la lista original, así que la precedencia global < lote < nodo < ítem, las desactivaciones heredadas (tombstones) y el desempate dentro de una capa (gana la última regla del mismo slot) no cambian. `rules_for` sigue aceptando una lista simple.
- **Prueba** (`test_alert_rule_index.py`): la implementación anterior se conserva textual como referencia; con la misma muestra se comparan regla, umbral, recuperación, `for_s` y severidad en casos con regla de lote, excepción de nodo, excepción de ítem, tombstone heredado y empate, y en un conjunto aleatorio reproducible con orden barajado.
- **Medida, mismos datos en ambas versiones** (1 419 reglas, 14 400 ítems, 60 lotes): recorrido 30,6 s → índice 0,29 s (≈105×; incluye construir el índice). La prueba de la suite usa 3 000 ítems (1,5 s → 0,06 s).
- **Anotado aparte para el #5:** reducción de 2 a 1 shard (`test_scaling_down_from_two_shards_to_one…`, `xfail` estricto): el layout es el máximo entre lo configurado y lo visto en el último día, y los ciclos `x/2` viejos siguen esperando el shard 1 durante un día aunque `ZTNMS_POLLER_SHARDS_TOTAL=1`. No se corrige aquí.

## ADR-057 · 2026-11-17 · aceptada · La importación no elige qué monitorear: se elige después del escaneo
- **Cambio de interfaz (sin migración):** se retiró la selección de monitoreo (política del lote, tabla «Qué monitorear», tabla «Qué se puede monitorear» por vendor y formulario de ítem por OID del lote) de los tres pasos previos al escaneo —subir, asignar columnas, vista previa— y de «Avanzado». Quedan los campos para importar y descubrir: POP por defecto, credenciales SNMP/CLI guardadas, acceso CLI, rol, opciones de existentes. La pantalla de columnas no ofrece la columna «Categorías a monitorear». El backend de políticas por lote y los endpoints de ítems por OID del lote siguen (CSV/API); el botón «Descubrir y aplicar esta política» solo aparece si las filas ya la traen.
- **Mapeo inicial:** `EQUIPO_IP`, `EQUIPO_NOMBRE`, `EQUIPO_MPU`, `EQUIPO_REGION` y `EQUIPO_POP` se reconocen como IP de gestión, hostname, modelo, región y POP; las columnas principales van a la vista y el resto en «Más columnas». El operador corrige antes de confirmar.
- **Escaneo y selección:** «Importar y descubrir» guarda el catálogo sin activar nada nuevo y respeta lo ya activo (ADR-051). «Elegir qué monitorear» queda visible en el avance del lote (en curso y terminado) y reutiliza la tabla por capacidad y la política guardada sobre lo ya observado, sin repetir el barrido.
- **Prueba** (`test_batch_excel_flow.py`): Inventario → Excel con esos encabezados sobre nodos de laboratorio → mapeo → vista previa → confirmar → escaneo (0 ítems activos; uno activo previo se conserva tras un segundo escaneo) → botón en el avance → activar por capacidad con el catálogo sin cambios.

## ADR-058 · 2026-11-17 · aceptada · Acceso web: red de gestión o proxy HTTPS (auditoría #4)
- **Decisión del usuario:** las instalaciones **nuevas** eligen cómo se accede a la web (interfaz de gestión o proxy HTTPS con cookie `Secure`); las **existentes** conservan su configuración.
- **Qué hay (sin migración ni cambio de código de la app):** `ZTNMS_WEB_BIND` y `ZTNMS_WEB_HTTPS` ya existían (la cookie de sesión y la de CSRF de login llevan `Secure` con `ZTNMS_WEB_HTTPS=true`). Nuevo: `install.sh --web-bind <IPv4>` y `--https-proxy` (implica `127.0.0.1` si no se da `--web-bind`), aplicados **solo en instalación nueva** (`web_access_env`, una sola llamada, dentro de la rama «nueva»); la actualización no toca esas claves. Sin opciones, el instalador deja `0.0.0.0`/`false` como hasta ahora y **advierte** que la web va sin cifrar.
- **Documentación:** `INSTALL.md`, sección «Acceso web» (tabla de opciones, ejemplos de Caddy y nginx, y el síntoma de `WEB_HTTPS=true` accedido por `http://`: el login no entra porque el navegador no devuelve la cookie `Secure`). Telnet a los equipos sigue sin identidad: segmentar la red de gestión.
- **Pruebas:** `test_web_access.py` (el bloque del instalador sobre una copia de `.env.example`: defecto, interfaz de gestión, proxy local y remoto, IP inválida rechazada, y que solo la rama de instalación nueva lo llama) y `test_web_cookie_secure.py` (`Secure` y `HttpOnly` con la marca; con la marca, el login por HTTP plano no entra, por HTTPS sí).
- **No hecho:** reparto de secretos por rol (`ZTNMS_SECRET_KEY` única) y la prueba de instalación/actualización con bundle real (`make test-install`/`test-upgrade` sin ejecutar).

## ADR-055 adenda · 2026-11-17 · Reducción de 2 a 1 shard (#5)
- Con `ZTNMS_POLLER_SHARDS_TOTAL` distinto de 0, **el total declarado manda sobre el historial**: solo cuentan los ciclos registrados con ese total; los `x/2` viejos ya no hacen esperar el shard 1 durante un día. Con 0 se sigue aprendiendo el mayor total visto. La prueba `test_scaling_down_from_two_shards_to_one…` (antes `xfail`, ADR-056) ahora pasa: tras `0/2`, `1/2` y `0/1` con el total en 1 hay 1 shard esperado, ninguno caído y todos los nodos «al día».
- **Adenda ADR-058 (2026-11-17), probado en instalación completa:** `scripts/test_install_proxy.sh dist/zt-nms-<versión>-offline.tar.gz` instala el bundle con `--https-proxy` en el servidor aislado y comprueba: el instalador dice «detrás de su proxy HTTPS» y no avisa de HTTP; el `.env` queda con `ZTNMS_WEB_BIND=127.0.0.1` y `ZTNMS_WEB_HTTPS=true`; la web responde en el loopback del servidor; **desde fuera, `http://<ip>:8480` no es alcanzable**; detrás de un proxy TLS de prueba (script de la biblioteca estándar dentro del servidor, `scripts/testenv_https_proxy.py`, que no se distribuye) el login entra con cookie `Secure` y `HttpOnly` y la cookie vuelve por HTTPS. Resultado: PASS sobre el bundle 0.12.0. 
- **Adenda ADR-058, `--web-bind` en instalación completa:** `scripts/test_install_bind.sh dist/zt-nms-<versión>-offline.tar.gz` instala con `--web-bind <IP del servidor>` y comprueba: sin aviso de «todas las interfaces»; `.env` con `ZTNMS_WEB_BIND=<IP>` y `ZTNMS_WEB_HTTPS=false`; Docker publica `<IP>:8480->8480`; la web responde en esa IP y **no** en `127.0.0.1`; desde fuera el login entra por `http://<IP>:8480` con cookie `HttpOnly` y sin `Secure`. PASS sobre el bundle 0.12.0.

## ADR-059 · 2026-11-18 · aceptada · Seleccionar todos los de esta página en Inventario → Nodos
- La cabecera de la columna de selección lleva una casilla «Seleccionar todos los de esta página» (`#node-pick-all`, sin `name`: no viaja con las acciones). `static/js/node_select.js` (CSP `script-src 'self'`) marca y desmarca las casillas `.node-pick` de **esa página** y muestra el estado parcial (`indeterminate`) cuando hay algunos; no guarda selección propia: las acciones masivas (borrar, aplicar política, activar/desactivar ítem) siguen leyendo `.node-pick:checked`. El listado se pagina en el servidor, así que la página solo contiene sus filas y la casilla no puede alcanzar las de otras páginas; con filtros cubre lo que el filtro muestra.
- **Verificado en un navegador real** (Chromium de la imagen oficial de Playwright, `scripts/test_browser.sh` + `tests/browser/node_select.py` contra el stack de desarrollo, 17 comprobaciones): selección total, parcial (1, 2 y 9 de 10), desmarcado total, marcar a mano las 10, «Borrar los seleccionados» = 10 nodos en la página 1 de 4, página 2 con sus propias 10 filas sin arrastrar nada, lista filtrada (2 filas) y ningún error de JavaScript. La imagen se baja una vez (no es parte del producto ni del bundle) y el script instala `playwright==1.49.0` dentro del contenedor. Además `test_nodes_select_page.py` comprueba el HTML y el alcance por página sin navegador.

## ADR-060 · 2026-11-18 · aceptada · Secretos por servicio (auditoría #4, reparto por rol)
- **Qué necesita cada servicio** (revisado contra el código): `ZTNMS_DB_PASSWORD` lo usan todos los servicios de aplicación (la base y el respaldo tienen su propia entrada y no reciben nada más). `ZTNMS_SECRET_KEY` (descifra credenciales SNMP, CLI y de fuentes de datos) la usan **api** (credenciales, pruebas, fuentes), **worker** (discovery, chequeo de estado, sincronización), **poller** (lecturas SNMP y CLI) y **trapd** (resolución de la comunidad); **migrate** solo cambia el esquema y crea el primer admin: no la necesita. `ZTNMS_NTFY_TOKEN` solo lo usa el evaluador de alertas, que corre en el **worker**.
- **Cómo se entrega:** `.env` sigue siendo el único archivo que edita el operador y la clave **no cambia ni se mueve** (instalaciones existentes y restauraciones con su `.env` siguen igual). Lo que un servicio no necesita se le entrega **vacío** desde su `environment` en `docker-compose.yml` (anclas `x-no-key`, `x-no-ntfy`), que gana sobre `env_file`; vacío es el valor por defecto de la aplicación, así que no cambia su comportamiento. Resultado: `migrate` sin clave ni token; `api`, `poller` y `trapd` con clave y sin token; `worker` con ambos.
- **Guardia:** `tests/unit/test_compose_secrets.py` mantiene esa tabla y los `SecretStr` de `Settings` en paso: un secreto nuevo obliga a decidir quién lo recibe.
- **Comprobación operativa:** `ztnms check-secrets [--expect-snmp NOMBRE=COMUNIDAD] [--expect-cli NOMBRE=CLAVE]` descifra todos los secretos guardados con la clave del servicio (Fernet autentica cada token) e imprime solo conteos y `ok`/`mismatch`/`missing`; sale 0 (bien), 1 (fallos) o 3 (el servicio no tiene clave, por diseño en `migrate`). Útil tras actualizar o restaurar.
- **Probado** (bundle 0.12.0, servidor aislado): actualización 0.9.0 → 0.12.0 con una credencial SNMP v2c y una CLI guardadas **antes** de actualizar y un token ntfy falso en el `.env`: api, worker, poller y trapd las descifran con el mismo valor (`ok`), 0 fallos; el entorno real de cada contenedor muestra clave 1/1/1/1 y 0 en migrate, token solo en el worker. Instalación limpia + respaldo programado + restauración en un servidor vaciado con el `.env` guardado: los cuatro servicios descifran lo que trajo el respaldo.
- **No hecho:** una clave distinta por servicio (el cifrado es simétrico: quien descifra necesita la misma clave) ni secretos en archivos de Docker Secrets; Telnet sin identidad.

## ADR-061 · 2026-11-18 · aceptada · Borrado masivo de POPs y POPs que quedan vacíos
- **Dominio** (`core/deletion.py`, sin migración): `review_pops` (nodos que le quedarían, enlaces de otros nodos que apuntan al POP, política/vínculos propios y equipos que la **instantánea en caché** del grafo externo lista para su nemónico), `pops_left_empty` (POPs que quedarían sin nodos al borrar unos nodos) y `delete_pops`, que **vuelve a revisar** cada POP al confirmar y borra con el mismo `delete_pop` del borrado individual. Impedimentos: tiene nodos, o el grafo externo lista equipos de transporte para él; esos POPs **no se tocan** y se informan «requieren revisión» con su motivo y un enlace al borrado individual (donde se elige mover o borrar sus nodos). El transporte del grafo externo no se borra: es de solo lectura. Un `site.delete` de auditoría por POP borrado.
- **Inventario → POPs** (solo admin): casilla por fila y «Seleccionar todos los de esta página» en el encabezado con estado parcial (`static/js/pick_all.js`, genérico, antes `node_select.js`: lo usan Nodos y POPs; cuenta «N seleccionados» y deshabilita el botón sin selección), filtro «solo POPs vacíos», «Borrar los POPs seleccionados…» y «Borrar los N POPs vacíos de este filtro…» (todas las páginas, tope 2.000). Confirmación con POPs afectados, sus nodos, lo que se eliminaría con cada uno, impedimentos y resultado esperado; «Cancelar» es solo un enlace de vuelta (no hace nada). Resultado: borrados y los que requieren revisión.
- **Inventario → Nodos, borrado masivo:** la confirmación lista los POPs que quedarían sin nodos (con sus dependencias) y ofrece «Eliminar también los POPs que queden vacíos» (apagado por defecto); al confirmar se borran los nodos y se vuelve a comprobar cada POP elegido (uno que recibió un nodo entre tanto queda para revisión).
- **Pruebas:** `test_pops_bulk_delete.py` (controles y filtro; vista previa que no borra; re-chequeo cuando llega un nodo entre la vista previa y la confirmación; POP con nodos y POP con transporte en caché; «todos los vacíos del filtro»; **importación que crea nodos y POPs y luego su borrado masivo desde Inventario**, con y sin la casilla; permiso de admin) y, en un Chromium real (`scripts/test_browser.sh`: 17 comprobaciones de Nodos + 34 de POPs): selección total/parcial/desmarcada, página 1 de 3 y 3 de 3, filtro, conteo y botón, vista previa y cancelar conservando los 130 registros, borrado de 9 con 1 en revisión, los 120 vacíos del filtro, y el borrado de 40 nodos ofreciendo y borrando su POP vacío; sin errores de JavaScript.

## ADR-062 · 2026-11-18 · aceptada · Recorrido de Excel verificado en un navegador real, y tres correcciones que salieron de verlo
- **Verificación** (`scripts/test_browser_excel.sh` + `tests/browser/excel_flow.py`, Chromium de la imagen de Playwright contra el stack de desarrollo y tres nodos del laboratorio; 32 comprobaciones; capturas de cada pantalla en el directorio dado): Inventario → «Importar nodos y POPs» → cargar `inventario.xlsx` con `EQUIPO_IP`, `EQUIPO_NOMBRE`, `EQUIPO_MPU`, `EQUIPO_REGION`, `EQUIPO_POP` → «asignar columnas» (los cinco reconocidos y corregibles, credencial elegida en la primera pantalla preseleccionada) → vista previa → «Importar y descubrir» → avance (3 nodos creados, 3 incorporados, discovery completo) → «Verificar el resultado» con 0 ítems activos tras el escaneo → «Elegir qué monitorear» (secciones, Encontrada / No observada / Pendiente, política guardada, plan «se activarían 2 ítems en 2 nodos») → confirmar → ítems activados; sin errores de JavaScript. En ningún paso previo al escaneo aparece selección de monitoreo, tampoco en «Avanzado».
- **Corregido al verlo:** (1) la vista previa mostraba «a actualizar: &lt;built-in method update of dict object…&gt;» (en Jinja `summary.update` es el método de `dict`; ahora se lee por clave) y test que lo cubre; (2) la vista previa cargaba un formulario de umbrales y la verificación de muestra antes de los botones: ahora van plegados en «Opciones del lote» (se abre solos si el lote ya tiene umbrales o hubo un mensaje); (3) en «asignar columnas», «Columnas» queda en su propia tarjeta (se pegaba a los botones de «Qué importar») y la explicación de «sobrescribir las coordenadas» sale de la etiqueta estrecha; y en «Elegir qué monitorear», «1 nodo / 1 ítem» en singular.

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

## ADR-049 adenda · 2026-11-18 · Tiempo de evaluación de las expresiones de ítems CLI acotado
- Pendiente de ADR-049 cerrado: `cli_items.extract_bounded` (y `extract_bounded_async`, usada por el poller y por «Probar expresión») evalúa la expresión **en un proceso hijo con límite de 3 s** y lo mata si se pasa; el mensaje dice que la expresión se descartó y que se simplifique. Las comprobaciones estáticas de `check_regex` siguen (rechazan lo obvio sin lanzar proceso), pero no pueden descartar todo (`(a|aa)+$` las pasa) y un `re.match` de Python no se puede interrumpir desde dentro. Costo aceptado: un proceso por evaluación; los ítems CLI se leen como mínimo cada 300 s y hay a lo sumo 10 por nodo. Prueba: `tests/unit/test_cli_regex_bound.py` (patrón que pasa lo estático y se corta, casos normales iguales, errores con su mensaje).

## ADR-064 · 2026-11-18 · aceptada · Detalle de «Últimos eventos» y «Ver todos los eventos»
- **Pantallas** (`web/routes/events.py`, mismo permiso de lectura de inventario, sin tablas nuevas): `/events` («Ver todos los eventos»: paginado de a 50, filtros por nodo —IP, nombre, y lo que el evento guardó de un nodo ya borrado—, tipo y fecha) y `/events/{id}` (detalle). Cada entrada de «Últimos eventos» abre su detalle y, aparte, la ficha del nodo.
- **Qué guarda cada evento** (`Event.data`, JSON; antes casi vacío): el **nodo** (`core.events.node_ref`: id, IP, nombre sin placeholders, sitio, vendor, modelo) para que el detalle siga leyéndose cuando el nodo se elimina (la FK queda en NULL); **discovery**: resultado completo/parcial, componentes, PDUs, ítems por categoría (capacidades), tablas y errores por tabla, etapas con su estado (las pendientes se marcan) y si guardó el catálogo sin activar; **nodo agregado**: rol y tipo; **cambio de estado**: estado anterior, nuevo y motivo; LLDP: nuevos/perdidos. Los eventos antiguos muestran **solo lo que guardaron** y, donde falta, «detalle no registrado»; los enlaces al catálogo o al lote dicen que son el **estado actual**, no el del momento del evento. Todo `data` pasa por `audit.scrub` al mostrarse (la protección de credenciales no cambia).
- **Por qué se veía «<private>»:** no es un reemplazo de zt-nms (la redacción de secretos usa `***` y no toca nombres). Las grabaciones anonimizadas del laboratorio (LibreNMS) responden `sysName = <private>`; `Node.label` lo tomaba como nombre y los eventos de discovery guardaban «Discovery de <private>». Corrección: `core/names.clean_name` trata como «sin nombre» los placeholders conocidos (`<private>`, `<redacted>`, `(none)`, `n/a`, `unknown`…; un valor con marcado como `<img …>` NO se oculta: se muestra escapado) y `Node.label`/`shown_name` caen al nombre del operador o a la IP; en pantalla, los textos antiguos con `<private>` muestran el nombre que el usuario puede ver (la etiqueta actual del nodo, o lo que el evento guardó) vía `tidy_message`; sin dato, «(nodo sin nombre)». El sysName real del equipo sigue visible tal cual en su ficha («sysName descubierto»).
- **Pruebas:** `test_events_detail.py` (detalle de los tres tipos, eventos antiguos, nodo eliminado, filtros, paginación, enlaces del panel, permisos, mensaje antiguo con placeholder, y que crear un nodo guarda su detalle), `test_names.py` y 26 comprobaciones en Chromium (`scripts/test_browser_events.sh`: enlaces desde el panel, los tres detalles, un evento de nodo eliminado, filtros por nodo/tipo/fecha y paginación).

## ADR-065 · 2026-11-18 · aceptada · «Probar un OID en los seleccionados» desde «Ver brechas»
**Contradicción señalada:** el ítem por OID del lote se ofrecía antes del escaneo (ADR-047) y se retiró de los pasos previos (ADR-057); este alcance lo **repone después del discovery**, sobre los nodos de una brecha, y lo hace masivo. Los endpoints antiguos del lote (`/bulk/{lote}/items…`) no se tocan. El inventario sigue siendo por nodos: el sitio solo agrupa y filtra (ADR-063).
- **Flujo** (Importar → Descubrir → Elegir qué monitorear → Ver brechas → Probar OID → Revisar → Activar → Verificar): en «Ver brechas» se marcan nodos (casilla por fila y de cabecera con estado parcial y conteo, respeta los filtros de la brecha, o «todos los N de esta brecha») y se propone OID, nombre de métrica, tipo, unidad, intervalo y, para una tabla, la columna que da nombre a las instancias.
- **Prueba guardada** (migración 0030, tablas `oid_probe` y `oid_probe_result`): el worker (`modules/discovery/oid_probe.py`, trabajo `oid_probes`) consulta en **tandas de 24 nodos con concurrencia 8** (progreso visible, un commit por tanda, reanuda lo `pending`), con la **credencial guardada** del nodo —herencia nodo → sitio → defecto— y la de **respaldo** si la primera da timeout o rechazo (el mismo orden que la identificación). Un OID escalar se lee con GET; el de una **columna de tabla** se recorre y se listan sus **instancias por nodo** (los índices cambian entre equipos), con nombre opcional desde otra columna. Resultado por nodo: lectura válida, **OID ausente**, **timeout**, credencial rechazada, sin credencial, **falta información** (el OID devuelve varias columnas: dice que indique el de la columna) o error con su causa.
- **Revisión y activación:** la revisión muestra nodos, instancias, métrica, tipo, unidad, intervalo y cuántos ítems son **nuevos, ya activos o una excepción** (lo que el operador desactivó o un ítem con ese nombre e instancia y otro OID; también se reconoce el mismo OID ya monitoreado por otro ítem). La activación se aplica **sobre los resultados guardados** y exige un **token** de exactamente esa selección: si un nodo se eliminó, la instancia ya no está en los resultados o la selección cambió, se pide revisar de nuevo. Es **idempotente** (reintentar no duplica y continúa), por tandas de 100 y **nunca reactiva** lo apagado a mano.
- **Verificación:** «esperando primera muestra / midiendo / error de lectura» con el detalle de cada ítem; un ítem **nuevo** está «midiendo» solo con una muestra válida **posterior a su activación**; se muestran también los que ya estaban activos. Siguen accesibles desde la brecha importar una MIB y el comando autorizado.
- **Pruebas:** `test_oid_bulk.py` (contra los nodos del lab: grupo con lectura válida, OID ausente y timeout; tabla cuyos índices difieren por nodo; revisión sin efectos; token falsificado rechazado; activación repetida sin duplicados; excepción respetada; resultados guardados invalidados al eliminar un nodo; seguimiento hasta «midiendo» con el poller) y 28 comprobaciones en Chromium (`scripts/test_browser_oid.sh`). Hallazgo real del lab: la grabación `vrp_ne05e` no tiene `sysUpTime` ni tabla de interfaces; el recorrido lo muestra como «OID ausente».

## ADR-066 · 2026-11-18 · aceptada · Selección masiva de interfaces por estado y descripción
- **Qué hay** (sin migración; «Elegir qué monitorear», después del discovery): en la sección Interfaces, el panel «Qué interfaces»: **«Todas las interfaces descubiertas»** (por defecto) o **«Filtrar interfaces»**, que combina —con los selectores que ya existían (físicas, con tráfico)— **solo UP** y la **descripción (`ifAlias`**, el `alias` que ya guarda el componente del catálogo) con **varios textos a incluir y a excluir**, **«cualquiera» o «todos» los de inclusión** (subcadena sin distinguir mayúsculas; excluir gana a incluir) y qué hacer con las **interfaces sin descripción** (según los criterios —no cumplen una inclusión—, incluirlas siempre o excluirlas siempre); en la lista aparecen marcadas «sin descripción». Se aplica sobre los nodos del filtro actual (sitio, rol, familia, resultado del discovery) y sobre las **capacidades** que se marquen (estado, tráfico, errores, descartes, velocidad).
- **Antes de confirmar:** cuántos nodos, interfaces e ítems coinciden, cuántas interfaces ya tienen algo activo, y una **lista revisable** (nodo, interfaz, descripción, estado UP/DOWN/admin down, ítems nuevos y ya activos).
- **Modelo:** `monpolicy.Match` gana `alias_include`, `alias_exclude`, `alias_mode` y `alias_empty` (texto libre a buscar, nunca OIDs ni métricas: la prueba de selectores cerrados lo reconoce); `alias_passes` decide y `_item_matches` lo aplica junto a `only_up/only_physical/only_traffic`, así que **el mismo criterio sirve** para el lote, las políticas guardadas y los redescubrimientos. La tabla de reglas de la página de políticas muestra y edita los criterios de descripción de la fila de interfaces.
- **UP es un criterio de activación, no de permanencia:** solo decide qué ítems se crean ahora. Una interfaz activada que después cae **sigue monitoreándose** (así se detecta y se registra la caída: la regla `if-down` abre la alerta); un re-discovery conserva lo ya activado y las excepciones del nodo (identidad de ítem = métrica + instancia) y no activa nada por sí solo en un lote en revisión. Repetir la activación no duplica: hay un único ítem por métrica e interfaz.
- **Criterios reutilizables:** «Guardar esta selección como política reutilizable» (`POST …/review/save-policy`, permiso de gestión de políticas, audita `batch.policy_saved`) crea una política con las capacidades y los criterios y, si se pide, la **asocia a los nodos del lote** (alcance «lote») para que sus re-descubrimientos la sigan; la política se ve y edita en «Selección de monitoreo».
- **Pruebas:** `test_alias_criteria.py` (lógica), `test_iface_selection.py` (contra los nodos del laboratorio: cada combinación comparada con una lectura independiente de los datos descubiertos, lista revisable, activación con un ítem por interfaz, repetición, una interfaz que cae después de activarla —sigue activa y abre la alerta—, excepciones del operador, redescubrimiento que conserva todo, política guardada) y 27 comprobaciones en Chromium (`scripts/test_browser_iface.sh`, en dos tramos: antes y después de que cae una interfaz activada). Con las grabaciones del lab: las interfaces UP «necesarias» (`BRAT-PE1-Six_XG…`, `Management_loopback`), UP excluidas por descripción (`…40GE…`, `…VRF…`), DOWN (`peering`, `transit`) y sin descripción.

## ADR-067 · 2026-11-18 · aceptada · Actualización masiva de nodos existentes desde «Importar nodos»
- **Comprobación previa y corrección de alcance:** la importación no permitía actualizar nodos que ya existen (un nodo en su mismo sitio se marcaba «sin cambios»; las coordenadas solo se aplicaban al crear o mover, y el sitio era obligatorio). El commit `dbee690` lo resolvió solo para **coordenadas**; el usuario aclaró que era un ejemplo y pidió la actualización masiva general con selección de campos. Este ADR reemplaza ese alcance.
- **Dos operaciones dentro de «Importar nodos»:** «Importar nodos nuevos» y «Actualizar nodos existentes» (`/m/discovery/bulk` y `?mode=update`; la ayuda, las columnas obligatorias y la plantilla CSV —`/bulk/template-update.csv`— cambian con el modo). Se reutilizan la carga (pegar, CSV, Excel), la asignación de columnas y la vista previa del import.
- **Recorrido:** (1) cargar y asignar columnas, identificando cada nodo por **IP de gestión actual** o **nombre actual**; el nombre nuevo y la IP nueva son **columnas distintas** (`nodo` / `nodo_nuevo`, `ip_gestion` / `ip_nueva`; usar la misma columna para ambas se rechaza). (2) elegir los **campos**: nombre, IP de gestión, IP safe, sitio del nodo (a un POP que ya existe), rol, tipo de nodo, credencial SNMP primaria y de respaldo, credencial CLI primaria y de respaldo, acceso CLI, puerto CLI, pistas de vendor y modelo y, del **sitio**, coordenadas, región, comuna, dirección y tipo de sitio. (3) solo lo elegido cambia: una columna sin asignar queda fuera, una **celda vacía conserva** el valor y **`[borrar]`** lo borra (solo campos opcionales; rol, sitio, IP y coordenadas no se borran). (4) vista previa **por cambio** (nodo, campo, actual → nuevo) con filas *sin coincidencia*, *ambiguas*, *inválidas*, *en conflicto* (IP que ya tiene otro nodo o que piden varias filas) y valores **contradictorios para un sitio compartido**; los datos del sitio listan **todos los nodos afectados** y confirmar exige reconocerlo si el archivo no los menciona. (5) confirmación consistente: el nodo conserva su **id, historial, muestras y monitoreo** al cambiar nombre o IP (se actualiza la misma fila); cada valor se **revalida** al confirmar (si cambió desde la vista previa es un *conflicto* y no se pisa; si ya tiene el valor nuevo no se aplica dos veces, así que repetir la confirmación no duplica nada: «Esta carga ya se había aplicado»); las filas se bloquean (`FOR UPDATE`) contra dos confirmaciones simultáneas. (6) efectos: nombre y coordenadas son inventario; si cambia la **IP o la credencial SNMP primaria** se ofrece solicitar redescubrimiento con una casilla desmarcada (ADR-073) y si cambia el **acceso CLI** se avisa que la identidad SSH (por nodo, ADR-050) se verifica en la primera conexión. La selección de monitoreo sigue en su flujo posterior al discovery. Cada nodo cambiado recibe un evento «Nodo actualizado» en su historial.
- **Propiedad de cada campo (reglas del inventario):** vendor y modelo son las **pistas del operador** (`hint_vendor`/`hint_model`, que el discovery verifica); lo que el equipo reporta (`vendor`, `model`, `os_version`) **no se edita** y la versión no tiene campo manual. Un tipo de nodo puesto aquí queda manual (`tipo_source`). Los datos del sitio y las credenciales se validan como en sus pantallas (nemónico existente, tipo de sitio y de nodo conocidos, credenciales **por nombre de una guardada**, puerto 1-65535).
- **Campos personalizados:** el proyecto **no tiene** campos personalizados por nodo; agregarlos exige ampliar el modelo (definición del campo —nombre, tipo, alcance— y su valor por nodo, más exportación y filtros). Queda registrado como dependencia, no implementado. Una columna desconocida se ignora al no asignarla.
- **Permisos y datos:** requiere editar el inventario (`core.inventory.edit`), además de poder importar. Las filas son `node_candidate` con `source='inv_update'`; auditoría `candidate.preview`, `candidate.update_confirm` y `candidate.update_discard` (cuentas y hasta 20 cambios, nunca celdas ni claves). Sin migración.
- **Pruebas:** `tests/integration/test_node_update.py` (4), el escenario de `test_audit.py` y 38 comprobaciones en Chromium más una de base de datos (`scripts/test_browser_update.sh`): nombres, coordenadas de un sitio compartido, un parámetro (rol y puerto CLI) y un archivo que combina varios campos, con celdas vacías, conflicto por valor cambiado, cancelación y repetición de la confirmación; los nodos son las mismas filas y conservan historial y monitoreo.

## ADR-068 · 2026-11-19 · aceptada · Identificación unificada de equipos y tablas sin desplazamiento horizontal
- **Una sola forma de decir qué equipo es** (Inventario → Nodos, Alertas —lista y detalle—, «Últimos eventos» del inicio, «Ver todos los eventos» y su detalle): el **nombre completo** como línea principal y la **IP de gestión** como secundaria (`web/templates/_node_ident.html`, macro `node_ident`). Sin un nombre válido (ni del operador ni un sysName real; los marcadores `<private>`… no cuentan) se muestra la **IP** y debajo «**nombre pendiente**». El sitio se muestra con su nemónico y su **tipo de sitio** (R/E, POP, NOC…) desde los campos reales (`site.tipo`, `pop_type`), no desde el nombre.
- **Precedencia del nombre:** `display_name` (el nombre que da o importa el operador) → `attrs.given_name` (importaciones antiguas) → `sys_name` (el del equipo). **El discovery nunca pisa el nombre del operador:** `apply_fingerprint` solo escribe `sys_name`. Corrección: la importación guardaba el nombre del archivo en `sys_name` (que el discovery sobrescribe) y en `attrs.given_name`; ahora lo guarda en `display_name` (al crear y al actualizar), y la **migración 0032** mueve el nombre antiguo a `display_name` donde el operador no había puesto uno (idempotente; no pisa nada). El sysName descubierto, si difiere, se ve como nota «sysName: …».
- **Eventos históricos:** un evento muestra el nombre que **guardó en su momento** (`data.node.name`); si el nodo se renombró después, además dice «**hoy: …**»; un evento antiguo que no guardó nombre muestra el **nombre actual rotulado** «nombre actual del nodo»; un nodo eliminado se identifica con lo que el evento conservó (`core.events.event_ident`).
- **Tablas:** la página puede usar hasta 1.800 px (`.page.wide`); las tablas «fit» (Nodos, Alertas, Eventos) **no tienen barra horizontal**: los textos largos se parten en varias líneas y las filas crecen (los encabezados y los valores cortos no se parten por dentro de una palabra). Nodos agrupa **Nodo** (nombre + IP), **Equipo** (vendor, familia, modelo) y **Sistema operativo** (SO + versión) y conserva selección, tipo, sitio, SNMP, estado, monitoreo, incorporación y catálogo. Bajo 56 rem cada fila pasa a una **ficha** con sus campos rotulados y su casilla; «seleccionar todos» sigue en la cabecera.
- **Pruebas:** `test_node_identification.py` (precedencia, el discovery respeta el nombre, la migración, pantallas con PE, CSG, un nodo renombrado, uno sin nombre válido y uno con solo sysName), `test_migration_0031.py` (0032) y 88 comprobaciones en Chromium (`scripts/test_browser_ident.sh`) a 1165 px, escritorio amplio y móvil: sin desplazamiento horizontal ni texto recortado, nombres, modelos y versiones largos completos, enlaces, Catálogo y acciones accesibles, selección masiva (total, parcial, limpiar) y fichas.

## ADR-069 · 2026-11-19 · aceptada · Laboratorio interconectado (`zt-lab-topo`) y LLDP que reemplaza a los enlaces inferidos
- **Qué hay:** un contenedor nuevo `zt-lab-topo` con 8 nodos simulados **interconectados** que contestan **SNMP y SSH en la misma IP** (hasta ahora el SNMP de `zt-lab-snmpsim` y el CLI de `zt-lab-cli` eran equipos distintos): PE-RAN, R6K, ATN, ACSR, transporte (Raisecom y MINI-LINK) y un nodo aislado, con enlaces recíprocos y de un solo lado, uno redundante y uno de transporte. Se define en `lab/topo/topology.yaml`; `gen_lab_topology.py` genera nodos SNMP, overlays (sysName, `ifAlias` de los puertos de enlace, `ifOperStatus` ligado al estado del enlace), dispositivos CLI, `topology.json`, el diagrama y los archivos de importación `.xlsx` y `.csv`.
- **LLDP por el mecanismo vigente (ADR-033):** el CLI de cada equipo **renderiza** sus vecinos desde la topología y el estado de los enlaces (personas `huawei_vrp` y una nueva `raisecom_ros`); el discovery los lee y los guarda como siempre. Un extremo solo ve al vecino si tiene LLDP y el enlace está arriba. Los puertos se validan contra las interfaces de la grabación; las descripciones de las grabaciones se vacían para que no aparezcan enlaces inferidos que el plan no tiene.
- **Caída y recuperación de un enlace** (`lab_link.py down|up <Ln>`): cambia a la vez el `ifOperStatus` SNMP de los dos puertos (variación `subprocess` de snmpsim) y los vecinos LLDP de ambos extremos.
- **SSH:** cada equipo tiene su clave ed25519 **persistente** (volumen); las huellas se importan por el procedimiento existente (CLI › Identidad SSH › Importar, origen «inventario»). No se versionan claves.
- **Corrección de producto encontrada al probar:** un nodo que recibe sus vecinos LLDP **después** de su discovery (p. ej. tras importar sus huellas SSH) conservaba los enlaces inferidos por descripción hasta la siguiente corrida periódica, y el grafo mostraba un enlace «inferido» a un POP junto al enlace LLDP real. «LLDP gana siempre» (ADR-041) ahora se aplica en cuanto se guardan los vecinos (`collect_node` borra los `topology_link` del nodo).
- **Límites:** las familias con simulación genérica o ficticia (R6K, ATN, ACSR, MINI-LINK) siguen pendientes de datos reales; Ericsson no tiene parser LLDP (sus extremos no ven vecinos); el estado de un enlace en el grafo sigue la lectura del poller (≤ 5 min con el intervalo por defecto).
- **Pruebas:** unitarias de la topología y de los archivos de importación, integración contra el lab (vecinos exactos del plan, recíprocos y de un lado, nada para el aislado, caída/recuperación en ambos extremos, sin duplicados, LLDP sobre enlaces inferidos) y 44 comprobaciones en Chromium en tres fases (`scripts/test_browser_topo.sh`).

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

## ADR-072 · 2026-11-19 · aceptada · Vista previa y reintento de asignación masiva

- **Inventario → Credenciales → Asignar a nodos** pagina 50 equipos y conserva los filtros de lote, sitio, búsqueda y lista de nodos. El operador elige entre las casillas de la página y todos los resultados del filtro.
- La vista previa fija los nodos elegidos y muestra solo los cambios por equipo. El método y el puerto se pueden ajustar por separado. Se muestran los cambios de acceso efectivo por herencia cuando difieren de los valores configurados directamente. Una credencial SSH/Telnet elegida pasa al primer lugar y conserva las alternativas hasta el límite del pool.
- La confirmación requiere los permisos de CLI e inventario y un borrador autenticado de 30 minutos, ligado al usuario. Revalida filtros, IP y valores bajo bloqueo de fila. Guarda cada equipo en un punto de recuperación separado dentro de la transacción, conserva los datos ajenos al cambio y reconoce como «Sin cambios» un ajuste que ya se aplicó.
- Los resultados distinguen aplicados, sin cambios y fallidos. El reintento abre una vista previa nueva limitada a los fallidos. La lectura de claves SSH sigue como acción explícita desde los resultados de asignación.

## ADR-073 · 2026-11-19 · aceptada · Actualizar inventario sin redescubrir por defecto

- «Actualizar nodos existentes» confirma los cambios de inventario sin solicitar etapas de descubrimiento por defecto. Conserva el identificador, el historial, las muestras, los campos sin elegir y la selección de monitoreo.
- Si la vista previa incluye cambios de IP de gestión o credencial SNMP primaria, se ofrece una casilla desmarcada. Si el operador la marca, la confirmación encola `identify` y sus etapas dependientes para los nodos elegibles que realmente cambiaron.
- Los resultados indican si se encoló el redescubrimiento. Siguen vigentes la revalidación, el reconocimiento del alcance de sitios compartidos y los reintentos idempotentes de ADR-067.

## ADR-074 · 2026-11-19 · aceptada · Orientación en la incorporación de nodos

- Los cuatro pasos se muestran en las pantallas existentes. El paso activo se marca con `aria-current="step"`. El fragmento HTMX de progreso cambia de Importar a Descubrir según la fase del trabajo. Los estados del lote y la evidencia por nodo conservan su significado.
- Desde progreso, se puede pasar a la selección cuando el lote ya tiene nodos. Una verificación vacía indica cómo activar ítems o quitar el filtro. La activación confirmada sigue llevando a la verificación de muestras.
- Los trabajos de solo creación muestran su propia salida hacia Inventario → Nodos. La actualización de nodos existentes conserva su recorrido. Sin cambios de rutas, esquema, descubrimiento ni recolección.

## ADR-075 · 2026-11-19 · aceptada · Distinguir las políticas en el menú Monitoreo

- «Cómo recolectar» abre `/inventory/policies` para intervalos, espera, reintentos y límites del descubrimiento. «Qué monitorear» abre `/policies` para elegir qué capacidades del catálogo activar.
- Los encabezados siguen los nombres del menú. La selección por lote enlaza a «Qué monitorear» después de guardar una política reutilizable. Las dos pantallas usan «Sitio» para el alcance sobre los nodos de un sitio.
- Se conservan las URL, el modelo de políticas y los permisos existentes. El menú sigue siendo la entrada compartida.

## ADR-076 · 2026-11-20 · propuesta · Fuentes SQL para enriquecer inventario

**Estado al 2026-11-20. Propuesta futura.** El operador confirmó que su
fuente actual es Neo4j. ADR-045 mantiene su integración de solo lectura,
el mapa de esquema y la caché de transporte. Es el único conector
disponible hoy en **Fuentes de datos**. SQL queda fuera del alcance
actual y su incorporación no condiciona la validación de Neo4j.

El diseño histórico propone incorporar PostgreSQL, MySQL/MariaDB y SQL
Server por etapas para inventario y enriquecimiento. Cada motor se
ofrecería cuando su conexión y lectura sean operativas. Los criterios
siguientes se conservan para cuando exista una fuente SQL concreta.

- **Conexión.** Reusar alta, estado, auditoría, cifrado y programas de
  `datasources`. Una credencial externa nombrada se elige o crea desde
  el formulario de fuente y se almacena cifrada. Las credenciales
  actuales de Neo4j siguen funcionando por su ruta vigente. El adaptador
  exige una cuenta con acceso de lectura acotado y establece límites de
  conexión, consulta y filas. La primera etapa lee una tabla o vista
  elegida del catálogo. Los identificadores proceden del catálogo y se
  citan por dialecto, y los valores se parametrizan. Una consulta libre
  queda para una etapa con validación específica del motor.
- **Vista previa.** Transformar la lectura acotada en filas y usar la
  asignación de columnas y el servicio de actualización masiva de
  inventario (ADR-067/073), con entrada a su vista previa habitual.
  Elegir IP de gestión o nombre como identificador y marcar los campos
  que la fuente puede actualizar. Mostrar coincidencias, ambigüedades,
  errores, alcance de sitios compartidos y actual → nuevo. Un exceso
  del límite se informa y deja la vista sin aplicación.
- **Precedencia.** Vacío en origen conserva el destino. La primera
  política programable rellena campos vacíos elegidos y deja los
  valores manuales o descubiertos. Una política futura de sustitución
  requiere trazabilidad por campo y comprobar que el valor vigente aún
  corresponde a la escritura de esa misma fuente. Las diferencias se
  pueden revisar por separado. Solo se actualizan registros existentes.
  El programa no configura borrados, cambios de identidad, discovery
  ni activación de monitoreo.
- **Ejecución.** Una sincronización manual parte de una vista previa.
  Una programación exige identidad, mapeo y campos aprobados, valida
  de nuevo inventario y alcance compartido, serializa por fuente y
  registra encontradas, ambiguas, omitidas, conflictos y aplicadas.
  Repetir la misma lectura deja inventario intacto. Un fallo de la
  fuente termina esa ejecución con su historial y mantiene operativo
  el NMS. La interfaz separa error de conexión de error de esquema.
- **Aceptación del primer motor.** Motor real confirmado, base de
  laboratorio del mismo dialecto, prueba de conexión correcta y
  fallida, tabla/vista acotada, credencial guardada o nueva, coincidencia
  ambigua, actualización repetida, valores vacíos/manuales y campos
  fuera de selección conservados en Chromium. Verificar también que la
  programación deja historial y que Neo4j sigue sirviendo transporte.

**Roadmap.** M12 provee el marco de fuentes. M8 y ADR-067/073 proveen la
actualización de inventario. M14 conserva la conversión de ítems y
umbrales de Zabbix/PRTG. Los adaptadores SQL amplían M12 y reutilizan M8.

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

**Pruebas.** Cliente con Ollama simulado (`tests/unit/test_ai_inference.py`), cada herramienta y
el protocolo sin modelo (`tests/integration/test_ai_mcp.py`), el agente con un modelo guionado y
dos pruebas de extremo a extremo contra el Ollama real, que se omiten si no hay uno alcanzable
(`tests/integration/test_ai_agent.py`). `scripts/ask_agent.py` hace una pregunta de solo lectura.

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

**Adenda (2026-11-25, certificación de v0.14.0).** El bundle de 0.14.0 se construyó desde el commit
del tag en un worktree desechable (`build_bundle.sh` empaqueta `HEAD`), para certificar exactamente
lo etiquetado y no commits posteriores. La actualización se certificó desde `0.13.0-rc.2` (única
línea con bundle, instalación limpia y restauración verificadas) y no desde 0.12.0, cuyo entorno y
clave originales no existen. Ambas pruebas pasaron. El `ZTNMS_MODULES` de fábrica no incluye `ai`,
por lo que lo certificado no cubre el asistente de M15.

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

**Certificación de `v0.15.0` (2026-11-26).** Bundle `38adf217…7495` (1 101 922 849 bytes): `make test-install` PASS, `make test-upgrade`
desde `0.13.0-rc.2` PASS (elegida como en 0.14.0: es la línea con bundle, instalación limpia y restauración verificadas; el
entorno de 0.12.0 sigue sin existir) y desde `0.14.0` PASS (la ruta real de un cliente actual). La primera construcción se descartó
sin entregarla por dos defectos hallados en la verificación en Chromium (series internas en el resumen de inicio; isolation forest
sin aislar el punto evaluado); el tag `v0.15.0`, que nunca se había publicado, se recreó sobre el commit corregido.

**Adenda (2026-11-26, `v0.15.1`).** Revisando la lectura por API de M14 se halló que `urllib` seguía redirecciones HTTP: una
respuesta 3xx saltaba la validación de destino de `base_url` y reenviaba al nuevo host las cabeceras con el token (Zabbix/PRTG)
o `x-api-key` (motor del asistente). Decisión: **ninguna llamada saliente con credencial sigue redirecciones**; un 3xx es un
error («el servidor respondió con una redirección; no se sigue»). Aplicado en `legacy_api._urllib` y
`ai/inference._urllib_http`, con una prueba cada una contra un servidor local que redirige. `v0.15.0` conserva el defecto.

**Adenda (2026-11-26, `v0.15.2`).** La misma regla se aplicó a ntfy (`alerting/notify._post`): el token Bearer ya no puede seguir
una redirección a otro host. Con eso ninguna llamada saliente del producto con credencial sigue redirecciones. Si el servidor
ntfy redirige (p. ej. http→https), un 3xx cuenta como envío fallido y hay que configurar la URL final en `ZTNMS_NTFY_URL`.

**Adenda (2026-11-26, `v0.15.3`; hallazgo alto de la revisión de Antigravity).** `base_url` solo restringía IP **literales**: un
nombre DNS que resolviera a una dirección link-local pasaba. Decisión: la lectura Zabbix/PRTG (`legacy_api._urllib`) **resuelve el
nombre una sola vez, exige que TODAS las direcciones resueltas pasen el filtro** (link-local, no especificadas y multicast, también
como IPv4 mapeada en IPv6; loopback y redes privadas siguen permitidas porque el origen legítimo es un host interno) **y conecta a
esa IP ya validada**, de modo que una segunda resolución (DNS rebinding) no cambia el destino. El nombre sigue en `Host` y en la
verificación del certificado TLS. Consecuencia: **esta lectura ya no usa proxy de entorno** (la comprobación presupone conexión
directa; un proxy resolvería por su cuenta). Queda abierto, por decisión de protocolo, que PRTG envía el token en la query de la
URL: usar HTTPS hacia PRTG (los registros de un proxy o del servidor pueden conservarlo).

**Adenda (2026-11-26, `v0.15.4`; hallazgos medios y bajo de la revisión de Antigravity).** (1) **PRTG fuera de la POC:** su hallazgo
(clave en la query) queda **pendiente y sin tocar**; se documentó que el manual de Paessler admite `Authorization: Bearer`, y el trabajo
hecho se conserva en la rama `wip/prtg-cabecera-fuera-de-alcance`. (2) **Clave del asistente:** la clave guardada sigue al **destino
efectivo** (host sin distinguir mayúsculas, puerto 443 implícito o explícito), no a la grafía de la URL; cambiar host o puerto efectivo
sigue exigiendo reingresarla. (3) **ntfy:** el contrato ya se cumplía (`tick()` captura `HTTPError`, no marca el envío y registra el
fallo sin datos sensibles); solo se añadió el código HTTP al log.

## ADR-083 · 2026-11-26 · aceptada · Ronda web: Inicio como estado de la red, pregunta a la IA y menú persistente

**Contexto:** pedido del usuario sobre la POC (`v0.15.4`, que se conserva en la demo).
**Decisiones:**
1. **Inicio abre la sesión.** `ZTNMS_AI_BRIEFING_ON_LOGIN` pasa a **false** por defecto (un `.env` con `true` conserva el salto al
   resumen). El resumen (reglas, sin modelo) se muestra en Inicio con su fecha y enlaces a la evidencia.
2. **Fallas = alertas.** Inicio lista las alertas abiertas y las resueltas en 24 h (filtro de 7 días), pendientes primero, con dónde,
   desde cuándo, severidad, atención y responsable. Estados que se guardan: **pendiente (`active`), reconocida (`acknowledged`) y
   resuelta (`resolved`)**. «Tomada» y «en revisión» **no existen** y no se inventan; añadirlos pide un modelo y una migración.
3. **Pregunta a la IA** (`/api/v1/ai/chat`, permiso `ai.view`, auditada como `ai.ask`): alcance toda la red, sitio filtrado o falla
   elegida; pide equipo, interfaz o routers OSPF solo si la pregunta los necesita (reglas de texto en `ai/chat.py`, no un modelo).
   Reutiliza las herramientas de lectura, el agente MCP y las reglas de evidencia. Sin modelo responde con un cuadro del alcance y dice
   que no interpreta la pregunta libre. Con modelo, el agente puede leer fuera del alcance elegido: la respuesta lo advierte.
4. **Conversación en el navegador** (`sessionStorage`, por usuario y pestaña; se borra al salir): el refresco de 30 s, un filtro o
   recargar la redibujan sin volver a preguntar. No se guarda en el servidor (sin migración); no sigue a otro dispositivo.
5. **Menú:** el grupo de la página actual llega abierto desde el servidor; en escritorio la barra expandida se recuerda (`localStorage`)
   y empuja el contenido en vez de taparlo; tocar la página ya no la cierra. En móvil sigue siendo un cajón que arranca cerrado y al
   abrirlo muestra el grupo activo desplegado.
6. **Grupo «IA / ML»** (solo con el módulo `ai`): Asistente operacional, Anomalías (antes «Análisis asistido»), Resumen de IA,
   Documentos (RAG) y Motor del asistente (admin). **No hay pantalla de «conectores de IA»**: el motor es lo único configurable.

**Adenda (2026-11-26, corrección de la ronda web tras la revisión del usuario).** (1) Inicio: indicadores operativos arriba y **un
solo panel** al final, «Resumen de red y asistente» (resumen fechado → fallas → conversación); sustituye las tres tarjetas. El motor es
un detalle del chat, no un hallazgo. (2) **Las preguntas sobre fallas las cuenta el servidor** con la misma consulta que la lista
(`ai/alerts_view.py`): «ahora» = abiertas de cualquier antigüedad; «recientes» y «resueltas en 7 días» con ventana; cero filas = «0 alertas
abiertas registradas»; una consulta fallida se informa; cobertura (nodos sin monitorear, muestras antiguas) aparte; sin documentos. Con
modelo, solo se le ofrece `alerts_search` con el alcance elegido; se rechaza lo que contradiga el recuento, no se duplica evidencia y sus
observaciones quedan plegadas bajo la evidencia. Causa reproducida: el modelo contaba solo `state='active'`, inventaba consultas y a
veces concluía «datos insuficientes». `event_search` tolera `hours` vacío o fuera de rango (el error visto por el usuario no se
reprodujo en 8 corridas; es la única herramienta con ese argumento). (3) Resumen, lista y chat toman el sitio o la falla de la dirección
de la página, así comparten alcance. Herramientas MCP: ahora 7.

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

## ADR-085 · 2026-11-27 · en desarrollo · Diagnóstico de la alerta elegida con documentación citada en el chat de Inicio

1. **Cuándo:** con una alerta elegida, «¿qué pasó?», «¿qué reviso primero?», causas o pasos. «¿Desde cuándo y qué evidencia hay?» y las
   preguntas que nombran otro tipo de alarma conservan su respuesta. El operador no elige RAG ni escribe términos.
2. **Búsqueda:** el mismo texto completo de `core/doc_search` y el permiso `core.documents.view` (se comprueba antes de leer fragmentos).
   La consulta sale del **tipo de alarma** (`ai/diagnosis.TOPICS`, por tipo de alarma, nunca por equipo). Fabricante y modelo ordenan y
   limitan: otro fabricante se descarta y se dice; otro modelo, sin modelo o sin fabricante se usa con su límite escrito. El tipo de
   interfaz solo prioriza páginas.
3. **Las recomendaciones son frases literales** (líneas numeradas o con viñeta y frases que empiezan por un verbo de comprobación, bajo un
   título o página del tema), cada una con documento, página o sección y enlace que la resalta. El modelo **solo elige y ordena
   identificadores**; no redacta. Sin modelo o con una respuesta inválida rige el orden del documento y se dice.
4. **Contenido documental = referencia:** una frase que parece una orden se omite (no llega al modelo) y se avisa. Excepción: «ejecute /
   run … display|show» no cuenta como orden por sí sola, porque así piden mirar los manuales. Nada se ejecuta; lo que implica intervenir
   se marca.
5. **Sin documentación pertinente** quedan los hechos observados y se dice. Una lectura de más de 15 minutos no afirma el estado actual.
6. **Límites:** es búsqueda por palabras (sin embeddings); un manual cuyos pasos no sigan esas formas o no nombren el tema no aparece; no
   se probó con manuales reales de óptica; con un motor externo configurado, los fragmentos citados y los datos de la alerta viajan a él,
   como el resto de la evidencia del asistente.


## ADR-086 · 2026-11-27 · en desarrollo · Traps explicados al mostrarlos y diagnóstico de la alarma de trap con sus fuentes

1. **Lo guardado no se reescribe.** El receptor conserva OID, tipos y valores; símbolo, descripción y valores interpretados se calculan al
   mostrar con las MIB cargadas en ese momento (`alerting/trap_view`), así que importar una MIB explica también los traps ya guardados.
2. **Solo una definición exacta da nombre y significado:** notificación para el trap; escalar o columna para una variable. Si solo se
   reconoce un prefijo se muestra el OID y se dice. El resolvedor incluye las notificaciones (antes ignoradas).
3. **La alarma de una regla guarda lo que la regla pedía al abrirse** (`detail.opening`) y las recepciones que contaron
   (`detail.trigger_events`); editar la regla no cambia esa explicación. Las alarmas anteriores muestran la regla actual y lo advierten.
   Sin migración: son claves nuevas del JSON.
4. **Chat:** observado (trap), significado (MIB), por qué se abrió (regla) y recomendación (documento), cada línea con enlace; la pregunta
   decide qué bloque va primero. Sin trap de recuperación no se afirma el estado actual. Lo que un tipo de alarma no demuestra se dice
   como hipótesis (`HYPOTHESES`, por tipo de alarma, nunca por equipo): MAC flapping no demuestra un bucle L2.
5. **Sin cambios:** el modelo solo elige y ordena frases citadas (ADR-085); puede dejar fuera comprobaciones pertinentes.

## ADR-087 · 2026-11-27 · en desarrollo · El modelo ordena la lista completa de comprobaciones; no la recorta

Reemplaza la parte de ADR-085 punto 3 y ADR-086 punto 5 que dejaba al modelo **elegir** comprobaciones.

1. El servidor conserva y muestra **todas** las comprobaciones recuperadas (hasta 20, de 4 páginas; si hay más se avisa), cada una con
   identificador y cita, en el orden de la guía.
2. El modelo propone el orden y, opcionalmente, una frase de prioridad. Se acepta solo si trae cada identificador exactamente una vez,
   respeta los prerrequisitos que la redacción indica y, si cambia el orden, hay una **prioridad** (no basta el porqué de hacer el paso):
   la guía la da al nuevo primero, citada literalmente; si es condicional, un dato guardado citado habla de la condición. Si no, rige el
   orden de la guía y se dice. La frase del modelo se rotula como suya.
3. La evidencia sola, sin que la guía dé prioridad, **no** cambia el orden: no se puede verificar su pertinencia.
4. Los prerrequisitos se leen de la redacción (conservador: ante la duda se conserva el orden).

## ADR-088 · 2026-11-28 · en desarrollo · «Preguntar a la IA» responde «¿Qué pasó?» en el mismo clic

El clic solo seleccionaba la alarma y dejaba la conversación vacía.

1. Al dibujar el chat de una alarma elegida, el **servidor** arma una respuesta breve con lo guardado: qué y en qué equipo, por qué se
   abrió (umbral), última recepción o lectura, atención y «¿ocurre ahora?». No usa modelo, no busca documentos y no consulta equipos.
2. No es un turno de la conversación: pertenece al contexto. Por eso un refresco, una recarga o volver a la fila no la duplican y no
   queda en la auditoría de preguntas.
3. «Pendiente de atención» y «sigue ocurriendo» se dicen por separado. Con lo guardado nunca se afirma que continúa.
4. Si la alarma no guardó su umbral (anterior a ADR-086, o reglas de métricas que no lo anotan), se dice; en las de trap se muestra la
   regla actual rotulada como tal.
5. Con una alarma elegida, la conversación muestra **solo** lo preguntado sobre ella; lo demás sigue en la pestaña y vuelve al quitar la
   selección o al volver a su fila (cambia lo que hacía ADR-084 al seleccionar).
6. La evidencia va plegada y la caja de la siguiente pregunta, justo debajo.

## ADR-089 · 2026-11-28 · en desarrollo · «Analizar con IA»: el modelo redacta sobre evidencia citada y el sistema la verifica

1. La tarjeta de la alarma elegida tiene el **resumen con datos guardados** (sin modelo) y, a petición, un **análisis con IA**: una sola
   llamada al modelo configurado. Elegir la fila, refrescar o recargar no la hace; el análisis queda en la pestaña.
2. Para un nodo sin respuesta se separan apertura, última actualización de la alarma (la pone el evaluador: **no** es una consulta al
   equipo), último intento fallido y última lectura exitosa, con protocolo y resultado (`modules/ai/reach.py`). Se corrige ADR-088 y el
   diagnóstico del chat, que presentaban la actualización de la alarma como lo último observado.
3. Cada frase del modelo debe citar evidencia ofrecida (el esquema solo admite esos identificadores). Se descarta y se cuenta si trae
   cifras u horas que la cita no tiene, un estado o causa sin respaldo, una acción, algo sobre «ahora», o toma un dato de la alarma como
   consulta al equipo. **La verificación acota; no garantiza que una frase aceptada sea correcta o útil**, y así se dice en pantalla.
4. El modelo no recomienda: «qué revisaría primero» es el pasaje literal de la guía (orden de ADR-087, en la misma llamada). Sin guía se
   dice que falta.
5. Una repregunta con la alarma elegida y «con modelo» usa la misma evidencia (antes podía salir de la alarma con las herramientas
   generales). «¿Qué reviso primero?» sigue como en ADR-087; las preguntas sobre otros tipos de alarma o traps, como antes.
6. Fuera de esta etapa: MCP en vivo y consola SAFE.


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

## ADR-091 · 2026-11-29 · en desarrollo · Motivo de cierre efectivo, orden e identidad del linkDown y texto de la óptica

Corrige los hallazgos 1 a 7 del informe de revisión y precisa ADR-090. Sin migración.

1. **«Recuperación confirmada por sondeo»** es el único motivo que afirma una recuperación: una lectura válida (o la respuesta del
   nodo) que cumple el criterio **que sostenía la alarma**. Ese criterio (reglas del mismo sentido y sus límites) se guarda en la
   alarma (`detail.holding`).
2. Si desactivar, eliminar, cambiar, reemplazar o relajar una regla deja de sostenerla y la lectura no cumple el criterio anterior,
   se cierra como **«cambio de configuración: …»** identificando la acción; también cuando no queda ninguna regla (cambia ADR-090, que
   la dejaba abierta). Un cambio de reglas se evalúa en la siguiente pasada, sin esperar otra lectura. Si sigue en infracción con las
   reglas nuevas, queda abierta y el cambio se anota en el historial. Ítem: «se desactivó el ítem», «dejó de exponerlo», «se quitó».
3. **linkUp y traps de recuperación** son avisos del equipo («El equipo notificó que el enlace volvió»), con la lectura posterior que
   lo confirme o contradiga cuando existe. Los cierres anteriores a esta decisión se muestran sin afirmar recuperación.
4. Rótulos de actividad: Recuperación confirmada, Recuperación notificada, Cierre por configuración, Cierre manual, Cierre automático.
5. **linkDown:** las lecturas se fechan al **iniciar** la consulta (`last_at` y muestras; `last_polled_at` sigue siendo el guardado).
   Solo cierra una lectura «up» iniciada después del último linkDown y de la **misma interfaz** (un único componente vigente con ese
   ifIndex y el mismo nombre). Si es ambiguo, la alarma se conserva, también ante un linkUp. Un linkDown nuevo dentro de la ventana de
   deduplicación abre una alarma si ninguna cubre el puerto; las repeticiones se agrupan; una retransmisión no cuenta.
6. **Texto de una métrica abierta:** «RX mejoró a −19,5 dBm. Alarma en aviso. Faltan 0,5 dB para alcanzar el cierre en −19 dBm.»

**Límite de la identidad:** se verifica contra el catálogo. Si el equipo reasigna el ifIndex y el discovery aún no lo vio, no se
detecta.

**Siguen abiertos** los hallazgos 8 (título y umbral de apertura tras cambiar de severidad), 9 (redondeo en límites no enteros) y 10
(«no hay una lectura reciente» tras un fallo inmediato).

**Adenda (2026-11-30, revisión de ADR-091, A a D).** El evaluador cierra cada alarma de linkDown en su propia transacción y el receptor
aísla cada trap (savepoint, un reintento; lo no guardado no se confirma como inform ni se recuerda). Un linkDown abierto sin conocer la
interfaz lo cierra el linkUp del mismo ifIndex, como aviso; una lectura no. En alarmas anteriores a ADR-091 el criterio solo se infiere
si la regla que la sostiene es la de apertura y sigue igual (las de estado no tienen umbrales). Sin reglas vigentes, la pantalla anuncia
el mismo cierre que escribe el evaluador.

**Adenda (2026-11-30, G1 a G4).** Una alarma numérica anterior a ADR-091 que es crítica, o que tiene una regla inferior de su sentido, no
tiene criterio verificable (los límites de esa regla no se guardaron). El motivo que anuncia la pantalla, también en alarmas de nodo, sale
de la misma función que usa el evaluador. En trapd, un fallo de una regla o de la correlación reintenta el trap; si persiste se guardan el
trap y su alarma de enlace, el inform no se confirma y la retransmisión ejecuta solo lo pendiente, sin duplicar el evento ni abrir lo que
una recuperación posterior ya cerró.

## ADR-092 — Asistente: buscar el equipo, la pregunta a la vista y la respuesta explicada (2026-12-01)

1. En la pantalla del asistente el equipo se elige con un buscador por parte del nombre o de la IP (`/api/v1/ai/nodes`, 10 resultados);
   la pregunta va antes del resumen y las respuestas dejan a la vista solo el bloque que contesta.
2. El formulario de toda la evidencia (equipo, serie, OSPF) sale de esa pantalla: queda en `/m/ai/assistant/detalle`, sin enlace.
3. «Cómo se obtuvo esta respuesta» (`modules/ai/explain.py`) muestra únicamente lo que registra el código que respondió: datos con su
   hora, pasaje, aplicabilidad, criterios de orden y qué recibió el motor.
4. La recuperación no cambia; es textual ([RECUPERACION-RAG](RECUPERACION-RAG.md)). El grafo visual espera a validar los pasajes.

## ADR-093 — Salud de la recolección: se juzga el trabajo, no la frecuencia de los ciclos (2026-12-01)

**Contexto.** «El poller no completa ciclos» saltaba si el último `poller_cycle` tenía más de 180 s. El poller solo escribe un ciclo cuando
hubo algo que leer, así que con un ítem cada 300 s el aviso aparecía unas dos de cada cinco veces sin ninguna lectura perdida. La regla
`system.poller.lag` (atraso de los ciclos) no avisaba de un poller detenido: sin ciclos no hay atraso.

1. **Una sola decisión** (`modules/selfhealth/work.py`), usada por la pantalla Sistema, `/api/v1/system/health` y la alerta. Degradado si
   hay una lectura **vencida** (pasó el momento en que el poller la habría hecho más 90 s en SNMP o 180 s en CLI, contando fase, backoff y
   horario) o un recolector **sin señal** (ni informe de carga, que es cada minuto, ni ciclo en 5 min).
2. Cada carril (SNMP, SSH/Telnet) está en uno de cuatro estados: sin trabajo programado, esperando el próximo sondeo, consulta fallida o
   trabajo vencido. Una consulta fallida es atención, no degradación del poller.
3. **Un incidente, un aviso:** el colector interno abre una alerta crítica (`system:poller`) por el motor existente; ntfy la cuenta como
   cualquier otra. Solo se cierra como recuperación cuando cada carril afectado guarda una **muestra válida posterior a la detección**; la
   evidencia queda en la alerta, en el evento y en la pantalla. Si el trabajo afectado se desactiva, se cierra como cambio de configuración.
4. Se retira la regla `system.poller.lag`; el atraso y la antigüedad de los ciclos quedan como medidas rotuladas con su ventana.
5. La lista de nodos cuenta el informe de carga como señal del recolector; el chequeo alternativo de estado sigue contando solo ciclos.

**Límites.** Depende del worker (colector, evaluador y ntfy): si cae, no hay aviso. Si tras volver el poller el equipo sigue sin responder,
el incidente continúa abierto porque no hay muestra que confirme la recuperación. Un ítem reactivado se fecha desde que el colector lo ve.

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

## ADR-097 — Correlación del diagnóstico con la topología de transporte (2026-12-02, en desarrollo y en revisión)

- **Cuándo:** solo para la alarma de un nodo cuya gestión habitual falló (`reached_by` = consola SAFE o ninguna) y con una fuente de transporte activa (módulo `datasources`). Parte del diagnóstico guardado; no vuelve a conectarse a equipos y copia sus lecturas.
- **Mapa:** método `area` del adaptador de transporte (Neo4j, solo lectura, caché): vecindad **física** del nodo hasta los agregadores (`AGG_DEVICE`), acotada a 8 niveles y 300 equipos. Un «tramo» es un enlace sin el cual el nodo pierde todo camino a un agregador; con caminos alternativos no se señala ninguno.
- **Regla:** `tramo probable` exige (a) que nada monitoreado detrás del tramo responda y (b) una caída **observada** en la ventana en el puerto del vecino anterior hacia él (muestra `if.oper_status` o trap `linkDown`). Solo coincidencia de topología = «dependencia compartida, sin falla observada». Lo demás = causa no determinada. Lo registrado en el mapa se muestra aparte de lo observado.
- **Ventana:** desde 15 min antes de la alarma; el informe se completa cada 30 s durante 20 min tras el diagnóstico mientras la alarma siga abierta.
- **Persistencia:** evento `correlation` de la línea de tiempo (`alert_event`, solo anexado); se escribe una versión nueva solo si cambia lo que dice. **Sin migración.**
- **Auditorías:** solo `audit_log` de zt-nms: una consulta acredita una consulta; un cambio, un cambio en el registro de zt-nms. No hay fuente que acredite cambios de configuración en los equipos: el informe lo dice siempre.
- **Guía:** búsqueda textual en Documentos, filtrada por aplicabilidad, con el párrafo citado; sin pasaje, se declara.
- **Redacción:** por reglas. **El LLM no redacta en esta entrega** (queda como paso posterior, sobre la misma evidencia).
- **Límites:** el impacto de enlaces paralelos se trata como una sola adyacencia; un puerto se reconoce por el nombre exacto que usa el mapa; probado solo con grafo y observaciones sintéticas.

## ADR-098 — Correcciones de la revisión de `d69c4fd`: permisos del informe, «tramo probable» y acceso SAFE (2026-12-02, en desarrollo y en revisión)
- **Auditoría en el informe (SEC-01):** el informe guardado las conserva, pero `correlation_gather.latest` las quita en el servidor salvo permiso `core.audit.view`; vale también para los informes ya guardados. La API de lectura no entrega el informe.
- **«Tramo probable» (F-01 a F-05):** exige, todo vigente: ningún equipo detrás respondiendo ni sin información, vecino anterior respondiendo, **cada** puerto hacia el tramo con última observación «caído», ningún enlace paralelo sin puerto en el mapa y mapa sin recorte. El informe dice qué lo permite o qué lo impide. `warning` no es silencio: hace falta consultas sin respuesta en un chequeo reciente.
- **Un mismo incidente:** muestra, trap y alarma de ese puerto se agrupan y se rotulan como una sola falla; otras alarmas van aparte y no cuentan como evidencia.
- **Credencial SAFE (SEC-02, migración 0041):** `node.console_credential_id` es la única que se envía por la línea, un solo intento. Sin ella o rechazada, el intento termina y lo dice. No se completa sola: las líneas existentes quedan sin lectura hasta que un operador la asigne. El límite (el nombre solo se ve tras el login) se muestra al configurar la línea.
- **Una sesión por línea (SEC-03):** bloqueo consultivo de PostgreSQL por (dirección del servidor, puerto), común a web y worker; la segunda solicitud espera hasta 60 s y, si no, informa «línea ocupada». Tras `quit` se espera a que la línea muestre el cierre (hasta 5 s) antes de soltarla. Además rigen los límites de sesiones por nodo y globales.
- **Identidad (SEC-04):** el nombre del prompt, entero, debe ser el `sysName` descubierto. Ni el nombre del operador ni formas cortas; sin `sysName` no hay lectura por consola. **Consecuencia pendiente de decisión:** un equipo cuyo `sysName` incluye el dominio y cuyo prompt no, queda sin lectura.
- **Actor (SEC-06):** la sesión por la IP de gestión se audita con quien la pidió; los intentos detenidos antes de conectar dejan `cli.refused` o `console.refused`.
- **Límites:** el bloqueo no reconoce dos nombres distintos del mismo servidor; no protege de sesiones ajenas a zt-nms; sin cierre visible, la línea se suelta a los 5 s sin confirmación.

## ADR-099 — Estado vigente y episodios de un puerto; identidad esperada y reserva de la línea SAFE (2026-12-02, en desarrollo y en revisión; ajusta ADR-097 y ADR-098)
- **Estado del puerto:** decide la observación más reciente de la ventana, sea cual sea. Solo `down`/`lowerLayerDown` es una caída vigente; `up` es recuperación; `unknown`, `notPresent`, `testing` u otro se muestran y no acreditan nada. Un trap de enlace se asigna por nombre o por `ifIndex`; un `linkUp` que no permite saber su puerto impide dar por caído cualquiera.
- **Episodios:** cada recuperación cierra la caída; la siguiente es otro episodio (se rotula con su hora). Solo la caída vigente cuenta a favor; las anteriores se listan aparte. Solo una alarma de estado de ese puerto se une a un episodio.
- **Nodo objetivo:** se juzga por su chequeo actual, no por la alarma que lo abrió.
- **Líneas paralelas:** `line_count` del mapa exige tantos puertos registrados como líneas.
- **Identidad esperada (migración 0042):** `node.console_expected_name` (solo administrador, auditado) o, si está vacío, el `sysName` entero. Coincidencia **exacta, con mayúsculas y minúsculas**. Sin ninguno de los dos, o sin credencial SAFE, no se abre conexión.
- **Reserva de línea (tabla `console_line`, reemplaza el bloqueo consultivo):** una fila por (servidor, puerto). No retiene conexiones ni cupos mientras se espera. Si la sesión pudo quedar abierta en el equipo (cierre no visto en 10 s, otro equipo que ya recibió la credencial, proceso muerto), la línea queda reservada 600 s y se informa hasta qué hora. Se confirma el cierre si la línea se cierra o ofrece un nuevo acceso (`Username:`, `login:`, «Press ENTER/RETURN»).
- **Cancelación:** la limpieza (`quit`, cierre, reserva, auditoría `cancelled`) se completa aunque se cancele de nuevo; un diagnóstico pedido a mano queda «cancelado» y el de una alarma se reintenta.
- **Límites:** no hay forma en la web de liberar una reserva antes de que venza; las señales de cierre de equipos reales no están verificadas; no se envía `quit` a un equipo distinto; los alias de un mismo servidor siguen sin reconocerse; Telnet viaja en claro y la credencial llega antes de conocer el nombre.

## ADR-100 — Asignar la consola SAFE al agregar un nodo y desde una planilla (2026-12-02, en desarrollo y en revisión)
- **Una sola regla:** ambos caminos usan `core.console.assign` y `set_expected_name`, las funciones de la ficha. Permisos iguales: línea y credencial con `core.inventory.edit`; nombre esperado solo con `cli.manage`. Sin migración.
- **Servidor:** se indica por nombre o, si no hay uno con ese nombre, por su dirección. Si varios comparten la dirección, es ambiguo. La «IP safe» del nodo es informativa y no interviene.
- **Planilla:** columnas `servidor_consola`, `puerto_linea`, `credencial_safe`, `nombre_prompt`. Con la identificación «su IP o, si falta, su nombre exacto», el nombre debe coincidir tal cual (con mayúsculas). Una celda vacía conserva; la línea no se borra desde una planilla (se hace en la ficha); `[borrar]` quita la credencial o el nombre esperado.
- **Vista previa:** por fila, consola actual, propuesta y resultado (asignación nueva, reemplazo, completa datos, sin cambios, conflicto, sin coincidencia, ambigua, inválida). Una línea de otro nodo o pedida dos veces en el archivo es conflicto; no se intercambian ni se trasladan líneas en una sola carga.
- **Pendiente de credencial SAFE:** la línea se guarda sin credencial y no se abre hasta asignarla (ADR-099).
- **Concurrencia:** `assign` toma un bloqueo consultivo de la transacción, de modo que dos guardados no dan la misma línea a dos nodos. La confirmación revalida: si la línea cambió o se ocupó, es conflicto.
- **Auditoría:** `node.console_line` y `node.console_expected_name`, como en la ficha, con el lote.
- **Sin conexiones:** guardar e importar no abren sesiones de consola. Un diagnóstico automático de una alarma posterior sí usa la línea con su credencial (ADR-095).
- **Límites:** no hay restricción única en la base (SEC-07 sigue abierto); un servidor cuyo nombre es la dirección de otro se resuelve por nombre.

## ADR-101 — Consola SAFE en los tres flujos; una línea es dirección y puerto (2026-12-02, en desarrollo y en revisión; ajusta ADR-100; migración 0043)
- **Identidad de la línea:** (dirección del servidor, puerto TCP), cualquiera sea el registro. Lo comprueban `core.console` y un disparador de la base **solo en los cambios**: los conflictos que ya existan no impiden migrar.
- **Conflicto existente:** se muestra en la ficha y en «Consolas SAFE», la línea **no se abre** y lo resuelve una persona quitando la línea en la ficha. No se decide solo.
- **Orden de bloqueos:** todo el que escribe líneas toma el bloqueo consultivo antes de bloquear filas de nodos.
- **Servidor nuevo desde el alta o la importación:** solo con `cli.manage`; Telnet si no se indica otro; SSH exige la credencial del servidor. «Actualizar nodos existentes» no registra servidores. Un nombre mal escrito en un alta de administrador registraría un servidor con ese nombre: la vista previa lo dice («se creará»).
- **Importar nodos nuevos:** columnas de consola en la plantilla y el mapeo; se crean al confirmar, revalidando permisos, módulo y conflictos; una fila cuya consola falla no crea su nodo. Para nodos que ya existen la consola de la fila se ignora y se dice.
- **Vista previa:** una celda de consola vacía no pide nada ni entra en conflicto; con consola, el nombre del nodo debe coincidir exacto; con un servidor no identificado se muestra lo pedido.
- **Cargas:** las actúa quien las preparó o un administrador.
- **Límites:** un nombre DNS y su IP no se reconocen como el mismo destino; los hallazgos de diagnóstico y correlación de `9b6049b` siguen abiertos (otra ronda).

## ADR-102 — Identidad de referencia de la línea SAFE y respuesta de otro equipo (2026-12-02, en desarrollo y en revisión; sustituye la regla de identidad de ADR-098/099)
- **Orden (pedido del usuario):** nombre exacto configurado en Avanzado (`cli.manage`) → nombre del nodo en inventario → sysName descubierto. Coincidencia exacta, con mayúsculas.
- **Consecuencia que cambia:** antes el nombre de inventario no acreditaba la línea. Ahora quien puede renombrar un nodo (`core.inventory.edit`) influye en qué equipo se acepta y al que se envían comandos de lectura; el renombre queda auditado.
- **Sin referencia utilizable** (ninguna, o un nombre con espacios o menor de 3 caracteres): la asociación se guarda como «Pendiente de verificación» y no se abre la línea. No se pasa en silencio a la referencia siguiente.
- **Otro equipo:** «La consola respondió como X. Se esperaba Y. Revise la asignación o el cableado de la línea N». Se cierra la conexión antes del primer comando; el estado es desconocido; el diagnóstico guarda esperado, observado, servidor, dirección, puerto y hora; se ve en la alarma y en la ficha.
- **Límites:** el nombre solo se ve tras el login (la credencial SAFE ya llegó); no se envía `quit` al equipo ajeno y la línea queda reservada 600 s (ADR-099).

- **Correcciones tras la revisión de `5000bb0`:** los renombres por planilla e importación dejan `node.rename` por nodo; actualizar existentes al importar exige `core.inventory.edit`; el texto del equipo se limpia (controles, secuencias y marcas bidireccionales) y se marca ante la IA y MCP; «Consolas SAFE» lista las líneas cuyo equipo esperado difiere del sysName. **Se mantiene** que un operador cambia la identidad aceptada al renombrar (es el orden pedido); se avisa en la ficha y en la vista previa.

## ADR-103 — Cierre de pendientes de consola SAFE, importación, MCP y correlación (2026-12-02)

Correcciones sobre `1979ab4` y sobre la ronda de correlación de `9b6049b`. Sin migración ni módulo nuevo. No cambian reglas
operativas acordadas (prioridad de identidad, coincidencia exacta, asociación sin sysName, reserva de 600 s).

- **Identidad:** el prompt se conserva entero; si no coincide por caracteres invisibles, parecidos o muy largos, se dice dónde
  difiere. La verificación guarda la **dirección** del servidor: al cambiarla queda como histórica y la línea, pendiente. Los
  registros sin dirección (versión anterior) también son históricos.
- **Vistas previas anteriores:** el destino aprobado se toma del texto que se mostró; si no se puede saber, hay que
  «Regenerar vista previa» antes de confirmar.
- **Revisión de líneas:** «Consolas SAFE» lista todas las líneas; un administrador marca revisada una discrepancia (queda en
  `attrs.console_review` y en auditoría). Es solo constancia: no habilita ni bloquea sesiones.
- **Permisos y texto externo:** el trabajo en segundo plano revalida al usuario; toda la respuesta MCP se limpia y el texto del
  equipo se declara dato externo.
- **Reserva:** una sesión viva renueva su reserva; un diagnóstico que falla a medias queda «fallido» y conserva la auditoría.
- **Correlación:** un puerto repetido es un puerto; dos caídas en el mismo segundo son dos episodios; una alarma posterior a la
  recuperación no se liga a la caída anterior; cuando el orden no se puede determinar, el informe lo dice; un puerto
  deshabilitado administrativamente no acredita una falla; un mapa sin camino no se llama redundante.
- **Web:** se retira «Preguntas listas»; el asistente queda con preguntas libres.

**Adenda tras las revisiones de `91b1bbd`:** la verificación y la vista previa incluyen también el protocolo del servidor; un
puerto deshabilitado se lee del atributo que guarda el discovery; con orden dudoso no se asocian alarmas a una caída; un nombre
exacto con caracteres invisibles se rechaza; `sql_query` marca sus filas como dato externo; un fin de conexión después de un
«quit» que no salió no confirma el cierre.

### Adenda (2026-12-03): cuatro pendientes del cierre de `a08c0ab`

- La justificación de correlación cita una lectura por **puerto**, aunque no se sepa dónde empezó la caída.
- En un aviso `missing` propio se omite solo el texto externo citado que parezca instrucción: se conservan la indicación y los
  id. Si las citas juntas parecen una instrucción, el aviso se rehace solo con texto propio e id. Como segunda barrera, un aviso que aún parezca instrucción se sustituye entero en la salida común de MCP y antes de
  entregarlo al modelo. La detección es por patrones: no reconoce toda instrucción posible.
- Un método MCP desconocido responde `-32601` con mensaje fijo.
- Las MIB incorporadas se cargan al migrar la aplicación; la prueba que las necesita las prepara ella misma.

## ADR-104 — El destino del diagnóstico es el equipo seleccionado; las preguntas históricas solo leen (2026-12-04, sin migración)

- **Defecto corregido:** con un equipo o una alarma seleccionados, el chat no leía el nombre escrito: «Diagnostica B ahora»
  con A seleccionado diagnosticaba A y podía abrir la línea SAFE de A.
- **Conectar exige una petición completa y reconocida:** «Diagnostica X ahora», «haz un diagnóstico de X», «CPU actual de X»
  (formas en `modules/ai/destination.py`). Una frase que solo habla de diagnóstico o CPU no conecta. El destino escrito se
  resuelve contra **todos** los nombres e IP de **todos** los equipos, por cortos que sean; se conecta solo si resuelve a un
  único equipo y es el seleccionado. Se prefiere no conectar y pedir la orden completa.
- **Destino distinto, compartido o desconocido:** se muestran el seleccionado y el pedido y no se ejecuta nada. Cambiar el
  contexto y confirmar son dos acciones; al confirmar se envía una orden sobre «este equipo». Igual con una alarma de contexto.
- **Preguntas históricas** («¿Ya se hizo el diagnóstico?», «¿Se intentó por consola?»): solo leen `node_diagnosis` y abren cero
  sesiones. Una sola alarma `#n` o un solo equipo escrito sin ambigüedad sustituyen al seleccionado para esa lectura; con dos
  candidatos, un nombre parcial o una alarma que no existe o no es del equipo nombrado se pide precisión. Con un equipo, el
  episodio es su alarma de equipo sin respuesta abierta (si no, la última). Sin intento de línea registrado: «No consta un
  intento de consola SAFE en este episodio». Los diagnósticos pedidos a mano no pertenecen a un episodio y se señalan aparte.
- **Solo una orden reconocida se puede confirmar.** Ante una pregunta o frase suelta se pide precisión, sin botón que la
  convierta en orden. Un equipo llamado como una palabra de la orden («AHORA», «ya») la vuelve ambigua y no se ejecuta.
  El filtro de alarmas anterior nunca aporta el equipo de una orden ni de una pregunta histórica.
  El clic de confirmación viaja marcado (`confirmed`) y solo fija el destino de una orden sobre «este equipo».
- **Texto externo:** un detalle del equipo que parezca una instrucción no se repite en la respuesta.
- **Auditoría:** la discrepancia queda como `ai.target_conflict`.
- **Límites:** las formas reconocidas son un conjunto cerrado en español; la herramienta MCP `diagnosticar_nodo` recibe el id
  del equipo y no cambia; con una alarma como contexto, nombrar su propio equipo responde con lo guardado; la comparación de
  nombres usa los primeros 5000 equipos del inventario.

## ADR-105 — El chat no se conecta por texto: un diagnóstico en vivo exige confirmar un botón (2026-12-04, sin migración)

**Contexto.** Tres rondas de revisión de ADR-104 encontraron frases nuevas con las que interpretar texto libre conectaba (o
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
- **Correcciones tras la revisión de `2b995ec`:** el ejecutor recibe la IP confirmada y no contacta nada si el nodo ya tiene
  otra (la relectura es única; los diagnósticos de alarmas no la pasan); solo se une a un diagnóstico en curso confirmado para
  la misma IP; un equipo nombrado además de una alarma también se responde, avisando que se usa su último episodio; «por»
  introduce nombres cortos.
- **Alcance de las preguntas históricas (tras la revisión de `56cd0cd`):** la pregunta se divide en partes por «o», «y» y
  «ni»; **todas las referencias de una parte deben ser del mismo equipo** (número de alarma, nombre, «ese equipo»). «Ese
  episodio», «esta alarma» y «aquí» son lo seleccionado. Cada parte es una respuesta; si una parte se contradice o no hay
  seleccionado al que referirse, no se responde: se dice por qué y se pide precisión. Máximo cinco.

## ADR-106 — Dos IA: Claude Code implementa y Codex revisa; Antigravity retirado (2026-12-07, sin migración)

**Decisión del usuario.** Reemplaza la regla de las tres IA (2026-12-02). Claude Code desarrolla y prueba; Codex (ChatGPT) revisa
funcionalidad y también seguridad y riesgos operacionales, en solo lectura y sobre una copia limpia del commit fijado
(`scripts/revision_codex.sh`). Antigravity / Gemini sale del flujo activo: sin invocaciones automáticas, esperas ni
recordatorios; sus informes anteriores se conservan como historial. Si Codex no está disponible la entrega queda pendiente de su
revisión; las pruebas de Claude Code no la sustituyen. Tras el informe se detiene el trabajo y el usuario decide qué corregir.
**Motivo registrado:** la cuota de Antigravity se agotó durante la ronda de `a514177` (error 429, ~144 h).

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

### Adenda a ADR-107/108 (2026-12-07): tres hallazgos graves de Codex

- «Elegir después» ya no guarda en el nodo las reglas de la carga ni asocia su política preseleccionada; el sistema no aplica
  reglas que un nodo manual solo trae de la carga, y al elegir una política se descartan las asociaciones de carga sin autor.
  Efecto visible: tras «Importar y descubrir», la ficha del nodo ya no aparece premarcada con las categorías del archivo.
- El autodiagnóstico de fuentes de datos comprueba solo el puerto: nunca envía el secreto guardado (la prueba con inicio de
  sesión sigue en «Fuentes de datos», solo administrador).
- Recolector de walks: columnas de las 7 tablas Huawei que lee el perfil; el anonimizador cubre vecino BGP (IPv4/IPv6), VRF,
  parámetros de alarma y nombre del destino SNMP. No probado contra un equipo real.

### Adenda a ADR-108 (2026-12-08): Huawei en el anonimizador es una lista cerrada

Dos rondas de fugas mostraron que tapar casos no alcanzaba. Bajo `1.3.6.1.4.1.2011` solo salen las columnas que lee el perfil;
todo texto o binario de ellas se sustituye (también fabricante y número de parte de los ópticos: la lista de texto permitido
está vacía); lo demás, y las filas con índice no reconocido, se descarta y se cuenta. Ningún sustituto puede ser un valor real
del walk. El recolector pide exactamente esas columnas. Otros fabricantes y las MIB estándar siguen con las reglas anteriores.

### Adenda a ADR-108 (2026-12-08): para validar el perfil Huawei se comparte un resumen sin valores, no un walk

Decisión del usuario tras tres rondas de fugas: el walk y el anonimizador quedan **solo para uso dentro de la red del
operador** (lo dicen las herramientas y `docs/LAB.md`). Para validar el perfil, `tools/summarize_walk.py` lee el walk en esa
red e informa, por cada una de las 34 columnas Huawei del perfil, si tiene filas, cuántas, el tipo de dato y la forma del
índice. Todo texto que imprime es una constante de la herramienta y lo único variable son los conteos. No sirve como
grabación de pruebas ni dice modelo o versión del equipo.

Segunda ronda (mismo día): `.walk`, `.meta`, `.snmprec`, salida anonimizada, mapa e informe quedan legibles solo por su
dueño; el `.meta` guarda el tipo de error y no el mensaje; `--solo-huawei` recolecta únicamente las columnas del perfil; y
el resumen solo dice «no responde» tras una consulta correcta sin filas (si no, «desconocido»).


Tercera ronda (mismo día): el resumen solo da por completa una captura cuyo `.meta` termina en el total del recolector y ese
total coincide con las filas del `.walk`; el recolector crea sus archivos de nuevo y se detiene si no puede protegerlos o
escribirlos; el conversor no escribe en un archivo que no pueda proteger. Los enlaces en carpetas ajenas no se resuelven en
código: la guía exige una carpeta nueva y privada.

### Adenda (2026-12-08): ninguna muestra de la red real sale de ella

Decisión del usuario, que amplía la de los walks: capturas, salidas de CLI, tablas de enrutamiento, exportaciones, corpus y
eventos se revisan dentro de la red del operador y no se entregan, tampoco anonimizados. La regla y lo que sí puede salir
están en `LAB.md`, «Datos de la red real».

## ADR-109 — Generación por fuente de datos y bloqueo solo para escribir (2026-12-09, migración 0045)

La guarda comparaba el texto de la dirección (A→B→A dejaba pasar una respuesta vieja) y tomaba un bloqueo compartido que luego
se ampliaba para actualizar (interbloqueo), sostenido en la sincronización durante las consultas remotas. Ahora: contador
`generation` (dirección, usuario o contraseña), bloqueo exclusivo (`FOR UPDATE`) tomado solo cuando ya están las respuestas
remotas, y `sync_source` no escribe en la fila hasta el final. En el resumen del walk, un registro que no concuerda con las filas
de su columna sale «conflicto», nunca «sí».

## ADR-110 — La consola CLI se abre sin formularios; el estado sale de lo que ocurrió, no de un sondeo (2026-12-09, sin migración)

La pantalla del nodo pone primero el menú de comandos; el acceso (método, puerto, credencial), la identidad SSH y la consola
SAFE quedan plegados y se abren solos cuando hacen falta. Una clave SSH por aceptar se muestra arriba (no se envían credenciales
sin ella, ADR-070). La lista de la pestaña CLI dice «Listo», «Aceptar clave», «Revisar clave», «Configurar» o «Sin acceso».
zt-nms no sondea puertos: se usa la configuración efectiva (la misma del discovery), la identidad SSH **del puerto que se va
a usar** y el resultado del último intento real (tabla `node_cli_reach`, no `node.attrs`, para que discovery o diagnóstico no
lo pisen). El resultado se liga a dirección, método, puerto, credenciales (resumen de usuario y secreto cifrado) y claves
aceptadas: si algo cambia deja de contar, y un intento anterior que termina tarde no reemplaza a uno posterior. «Listo» exige
un intento correcto; sin él dice «Sin probar»; un perfil sin comandos de consola dice «Sin comandos». La credencial SNMP no
sirve como acceso SSH/Telnet. La auditoría de ejecuciones no cambia.
Adenda (2026-12-09): el resumen de la credencial sale de la misma lectura que usa la conexión; abrir sesión cuenta como
intento correcto aunque falle el comando; la auditoría `cli.run` se confirma en su propia transacción apenas termina la
ejecución, antes de la nota (si no puede, va con la transacción del llamador).

## ADR-111 — Ninguna contraseña sin identidad verificada o autorización explícita (2026-12-10, migración 0047)

Decisión del usuario: cerrar las tres excepciones que Codex señaló (lote25, hallazgo 1) antes de pensar en equipos reales.

1. **SSH:** se elimina la «transición» de ADR-070 (pantalla, ruta, ajustes y rama de conexión). Sin clave aceptada no hay
   credenciales, sin excepciones. La migración borra los ajustes `ssh.hostkey_report_*`.
2. **Telnet:** no puede verificar al equipo y viaja en texto plano. No se envía nada hasta que un administrador lo autorice
   **por nodo** (ficha CLI o en lote en «CLI › Identidad SSH»).
3. **Consola SAFE:** el prompt solo se ve después del login. No se envía la credencial hasta que un administrador confirme
   que **esa línea va a ese nodo**. Sin confirmación la línea no se abre. La comprobación del prompt se mantiene.

La autorización (`node_cli_consent`) guarda quién y cuándo, queda en auditoría (`cli.consent_grant` / `cli.consent_revoke`)
y se liga a lo que se vio: Telnet a dirección, puerto y **qué listas de credenciales** se enviarán; SAFE a servidor,
dirección, método, línea y credencial.

Adenda tras la revisión de Codex de `ca0d3c2` (2026-12-10, migración 0048):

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

### Adenda (2026-12-10): lo que todavía no existe también espera (migración 0049)

Codex (sobre `d939461`) mostró que un bloqueo de fila no frena un `INSERT`: un puerto global nuevo o una lista de
credenciales de mayor precedencia podían cambiar el destino mientras salía la contraseña.

- `cli_send_gate`: tabla siempre vacía usada solo como bloqueo. Las escrituras de `cli_credential_link` y de los ajustes
  `cli.default*` la toman en `ROW EXCLUSIVE` (compatibles entre sí) mediante disparadores; el envío la toma en `SHARE
  NOWAIT` mientras escribe la contraseña. Se descartó bloquear `app_setting` entera: la comparten latidos y contadores
  (una importación de MIBs habría impedido conectar).
- El envío bloquea además el sitio del nodo (método y puerto heredados).
- Autorizar toma primero el bloqueo de clave del nodo: así espera a una edición en curso sin tener nada que esa edición
  necesite (interbloqueo de la primera confirmación SAFE).

### Adenda (2026-12-10): cambios sobre muchos nodos, conexiones propias e intercambio de claves (migración 0050)

Sobre la revisión de `d69d07c`:

- Renombrar un ajuste `cli.default*` y `TRUNCATE` de `app_setting` o `cli_credential_link` también pasan por la compuerta y
  anulan autorizaciones.
- Anular bloquea primero los nodos (`FOR KEY SHARE`), para esperar una edición sin tener la fila que esa edición necesita.
- Los cambios sobre muchos nodos (valores globales, sitio, asignación masiva, borrados, actualización masiva) hacen cola
  con un bloqueo consultivo (`core/bulk_lock.py`), tomado antes de cualquier fila (después del de líneas de consola). La
  asignación masiva recorre en orden de nodo y un interbloqueo o fila ocupada deja ese nodo para reintentar.
- La comprobación usa **conexiones propias** (sin el pool de las peticiones, que podían agotarlo), con
  `lock_timeout` de 200 ms. Cada envío abre y cierra una conexión.
- Si el equipo está renegociando claves SSH cuando toca escribir la contraseña, no se entrega (`asyncssh` la habría
  encolado). Usa dos atributos internos de `asyncssh` 2.24.1: al cambiar de versión hay que repetir su prueba.

Medido en la VM de desarrollo (base temporal, 10.000 nodos): cambio global 0,16 s; 8, 20 y 50 comprobaciones simultáneas,
sin rechazos, medianas 71, 163 y 369 ms. No se midió con equipos ni en el servidor de destino.

Se mantiene por diseño: un envío puede demorar milisegundos (como máximo, lo que tarda en escribirse la contraseña) un
cambio de listas, valores globales o del sitio; y un cambio en curso puede hacer fallar una lectura, que no envía nada.

### Adenda (2026-12-10): lo escrito en una sesión abierta sale ya o no sale; mover nodos también hace cola

Sobre la revisión de `e00dd1a`:

- La contraseña del equipo detrás de una consola va por un canal SSH ya abierto (o por Telnet), donde `drain()` puede
  volver con bytes pendientes. `write_secret` no cede: se niega si la ventana no admite todo, si hay un intercambio de
  claves o algo en cola, y si tras escribir queda algo dentro del proceso corta la conexión y lo descarta.
- Mover nodos, la importación que actualiza nodos y guardar un servidor de consolas toman la cola de cambios masivos antes
  de cualquier fila (después del bloqueo de líneas).

### Adenda (2026-12-10): la contraseña del inicio de sesión tampoco queda en cola; borrar toma primero los nodos

Sobre la revisión de `0407d9e`:

- Tras escribir la contraseña del inicio de sesión SSH (`password` o `keyboard-interactive`), y antes de soltar el
  bloqueo, si queda algo sin salir del proceso se corta la conexión. Probado con el socket realmente atascado.
- El borrado de nodos toma primero sus filas (`FOR NO KEY UPDATE`, que no frena las inserciones del recolector). El
  interbloqueo con guardar el acceso CLI se reprodujo antes de corregirlo.

### Adenda (2026-12-10): zt-nms no lee configuración SSH local

Sobre la revisión de `a861587`: las conexiones SSH del producto (lectura de la clave y sesión) usan `config=None`. Un
`ProxyJump` o `ProxyCommand` en `~/.ssh/config` ponía una segunda cola entre la contraseña y el equipo, fuera del alcance
de la comprobación. Consecuencia: ningún ajuste de un archivo `ssh_config` afecta a zt-nms (la imagen no trae ninguno).

## ADR-112 — La community de un trap solo vale para los nodos que usan ese perfil (2026-12-14, sin migración)

**Contexto:** `trapd` aceptaba desde cualquier nodo conocido la community de cualquier perfil marcado «para traps», con una
caché de 30 s. Pedido del usuario: validar por nodo, como Zabbix.

**Decisión:** por cada datagrama, una consulta resuelve el nodo por la IP de origen y el perfil que le aplica (misma
precedencia que el sondeo: nodo → política del rol → sitio → por defecto; `inventory.applied_credential_id`). Se acepta
solo si ese perfil es v2c, está marcado y su community coincide. Sin caché. El conteo «nodos que pueden enviar traps» usa
la misma expresión. La credencial de respaldo del nodo no cuenta.

**Consecuencias:** una community dedicada solo a traps, distinta de la de consulta, deja de aceptarse (no hay campo aparte
por nodo). Una consulta más por datagrama.

## ADR-113 — «Degradado» en Traps es un problema del receptor, no la falta de traps (2026-12-15, sin migración)

**Contexto:** la tarjeta Traps quedaba «Degradado» tanto con el receptor caído como tras 5 min sin traps, y con ningún nodo
configurado para enviar un receptor caído se veía «Sano».

**Decisión:** degradado solo si el receptor no reporta (señal cada 15 s; sin ella 60 s), dice no estar escuchando, lleva 60 s
atascado, perdió 3 o más traps por fallo (en los últimos 5 min, o sin que después se guardara un lote completo) o descarta
por cola llena; haya o no
nodos que envíen. La falta de traps es «Sano, sin traps recientes», sin aviso ni alarma. `zt-trapd` escribe su señal al
arrancar (no al minuto) e informa `listening`. El evento `system.trapd.silent` conserva su clave y ahora significa
«receptor caído». Sin el módulo `alerting` la tarjeta dice «sin datos: sin receptor».

**Consecuencias:** un equipo que deje de enviar traps ya no se detecta por el silencio. La página y la API leen la señal en
vivo; 90 s de margen al arrancar («sin datos»). Sin información no se abre ni se cierra ningún aviso; el aviso antiguo por
silencio se cierra diciendo que ya no aplica. No se detecta: puerto o dirección mal publicados, cortafuegos ni pérdidas del
sistema operativo antes del socket.

## ADR-114 — Endurecimiento tras la revisión general (2026-12-18, sin migración)

**Decisiones:** (1) los servicios usan un rol sin superusuario que crea `ztnms migrate`, no una revisión de Alembic, para
que volver atrás siga siendo posible; la purga de auditoría pasa por una función `SECURITY DEFINER` que conserva 30 días.
(2) El freno de accesos es por origen y en memoria (la web es un proceso); el bloqueo de cuenta no afecta a un origen sin
fallos recientes. (3) Sin sesión el cuerpo de una petición no pasa de 64 KiB. (4) El evaluador escribe cada alarma bajo un
punto de retorno. (5) «Salud» avisa de disco y respaldos.

**Consecuencias y límites:** quien controle un servicio puede seguir leyendo y escribiendo datos (incluidas filas nuevas de
auditoría), pero no cambiar el esquema ni borrar lo reciente. Con muchas direcciones distintas, un ataque de contraseñas
tiene un intento por dirección mientras la cuenta está bloqueada. El cambio de clave exige los servicios detenidos.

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
si falta, así que «ztnms migrate» repara cualquier trabajo ausente. Los tres bajos
de ADR-112 (C112-02 a 04) se cierran en el mismo cambio.

**Límites:** el umbral es fijo (48 h) y no distingue un trabajo pausado a propósito; un fragmento vacío que nadie borró también
cuenta; el costo de consultar los fragmentos cada minuto no se midió en una base con muchísimos fragmentos. Revisión de Codex:
Revisión externa (rondas 1 y 2: producción no; ronda 3 pendiente de dictamen). Anotados sin corregir: R2-06 (dos recolectores podrían pisar
`job_first_seen`) y R2-08 (la prueba de «menos infinito» no aísla el trabajo afectado).

**Adenda ADR-115 (ronda 3, 2026-12-22):** los plazos de las políticas se comparan como texto de intervalo (PostgreSQL
considera `1 month = 30 days`); una referencia «primera vez visto» ilegible o futura se trata como de 49 h (problema hasta que
un trabajo termine bien) en vez de reiniciarse a «ahora»; la prueba del rol reactiva solo los trabajos que ella pausó. Límite
conocido: quien borre la referencia entera o la reescriba con una hora válida reciente sigue pudiendo ocultar un trabajo sin
ejecuciones; no es escalada de privilegios. R3-03 (trabajos pausados o alterados) espera decisión del usuario.
