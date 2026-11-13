# Roadmap — zt-nms

Regla: un hito a la vez. Un hito se cierra solo cuando cumple **todos** sus criterios y `make test` pasa.

**Regla de instalabilidad (desde M1, ADR-008).** Además de sus criterios propios, ningún hito se cierra si:
- **(a) Instalación limpia:** el bundle offline (`make bundle`) no se instala y funciona en un entorno limpio,
  sin el repositorio y sin internet.
- **(b) Actualización:** instalar el bundle del hito sobre la versión anterior no conserva los datos
  (migraciones automáticas, sin pérdida de nodos, usuarios, documentos ni historial).

Ambas pruebas se automatizan (`make test-install`, `make test-upgrade`) y su resultado se anota al cerrar el hito.

Desde ADR-030 el servidor MCP es M7 y los hitos siguientes se corrieron un número (poller M8 … IA M12);
los ADR anteriores conservan la numeración vieja.

Estado: ⬜ pendiente · 🟨 en curso · ✅ terminado

| Hito | Nombre | Estado |
|---|---|---|
| M0 | Esqueleto + BD + laboratorio mínimo | ✅ 2026-11-11 |
| M1 | Instalable mínimo: imagen con roles, web con usuarios, módulos, documentos, bundle offline | ✅ 2026-11-11 |
| M2 | SNMP v2c/v3 + fingerprint (alta de nodo en la web) | ✅ 2026-11-11 |
| M3 | Base de conocimiento: MIBs + documentos con texto completo + auditoría y respaldos | ✅ 2026-11-12 |
| M4 | Incorporación: políticas, pipeline, alta masiva, discovery base + perfil, catálogo | ✅ 2026-11-12 |
| M5 | Motor CLI + LLDP por CLI + validador sitio/nodo + CLI web + dashboard de inicio (ADR-033) | ✅ 2026-11-12 |
| M5b | Vista web de topología (Cytoscape.js) + pool de credenciales CLI + v2c limpio (ADR-034) | ✅ 2026-11-13 |
| M6 | Poller + series de tiempo + vista de datos: completa el flujo «agregar nodo → catálogo → activar → ver datos» (ADR-035) | ✅ 2026-11-13 |
| M7 | Alertas, eventos y receptor de traps v2c (`alerting`, `zt-trapd`) + notificación ntfy opcional (ADR-036) | ✅ 2026-11-13 |
| M7b | Notificaciones por canales, ventanas de mantenimiento, disponibilidad, alerta de auto-monitoreo, traps v1/v3 (resto del antiguo M9) | ⬜ |
| M8 | POP (sitio con nemónico) + importación masiva Excel + paginación y descubrimiento escalonado (v0.9.0, ADR-037) | 🟨 |
| M9 | Validadores con motor de reglas (enlace, nodo, POP, MPLS), evidencia e historial, SNMP + CLI (antes M8) | ⬜ |
| M10 | Servidor MCP (herramientas de solo lectura, tokens por usuario) (antes M9) | ⬜ |
| M11 | Topología multi-fuente (vecindades IGP/BGP/LDP/MPLS) (antes M10) | ⬜ |
| M12 | Conectores de datos externos (opcional) (antes M11) | ⬜ |
| M13 | IA + RAG (activable; agente con el mismo registro de herramientas que MCP) (antes M12) | ⬜ |
| Backlog | microondas · perfiles con walks reales · BD más liviana · `.hdx` · ZIP de manuales | — |

## M0 — Esqueleto del repo y laboratorio mínimo
- Estructura `src/ztnms/` según ARCHITECTURE §3, `pyproject.toml` (uv), `ruff`, `mypy`, `pytest`, `Makefile`.
- `docker-compose.yml` con `zt-db` (TimescaleDB + pgvector) y Alembic inicializado (migración vacía).
- `.env.example` completo. `docs/DECISIONS.md` con ADR-001 (stack) y ADR-002 (BD única Postgres).
- Laboratorio mínimo: contenedor snmpsim con 3 nodos (1 Huawei VRP, 1 Cisco, 1 genérico).
**Terminado cuando:** `make up` levanta la BD sana; `snmpwalk` responde desde los 3 nodos simulados;
`make test` y `make lint` pasan; no se tocó ningún recurso Docker ajeno.

**Cierre M0 (2026-11-11):**
- `make up` → `zt-db` healthy (PG 16.15 + TimescaleDB 2.31.0 + pgvector 0.8.7); `make migrate` aplica 0001.
- `snmpwalk` responde en 172.31.10.11 (Huawei VRP), .12 (Cisco IOS-XE) y .13 (genérico); ver `docs/LAB.md`.
- `make lint` y `make test` pasan (unit + integración BD y laboratorio).
- `scripts/check_foreign_docker.sh compare`: recursos Docker ajenos (incl. `ollama-general`) sin cambios.
- Decisiones de implementación: ADR-006.

## M1 — Instalable mínimo
- **Imagen única** `zt-nms:<ver>` (Dockerfile multi-stage, uv, usuario no root) con roles por `ZTNMS_ROLE`:
  `migrate`, `api` (y `poller`/`trapd`/`worker` como procesos vacíos que arrancan sus módulos activos).
- **Compose completo** de producto: `zt-db`, `zt-migrate` (corre Alembic y termina), `zt-api` (puerto 8480).
- **Web** FastAPI + Jinja2 + HTMX, sin build de frontend (estáticos vendorizados, sin CDN: funciona offline).
- **Usuarios locales:** contraseñas con argon2, sesión por cookie (servidor, en BD), roles admin / operador /
  lectura, cambio de contraseña, gestión de usuarios (admin). **Primer admin** creado en la instalación.
- `GET /health` (vivo) y `GET /health/ready` (BD y migraciones al día).
- **Sistema de módulos** (ARCHITECTURE §3.1): manifiesto, `ZTNMS_MODULES`, cargador, menú, permisos,
  migraciones por módulo; un módulo de ejemplo mínimo que lo ejercita. El manifiesto incluye el punto de
  extensión de **capas de topología** (§3.4, `TopologyLayer`/`LayerValue`), validado por el cargador y
  probado con una capa de prueba, aunque ningún módulo real lo use todavía. Paquetes del esqueleto reubicados en `modules/`.
- **Documentos:** subir, listar, descargar y borrar (según rol) en la BD.
- `make bundle` (offline: `docker save` + compose + `install.sh` + `.env` generado) y `docs/INSTALL.md`.
**Terminado cuando:** se instala desde el bundle en un entorno limpio sin repo y sin internet; el admin entra,
crea un usuario de cada rol y cada rol ve solo lo que le corresponde; se sube y descarga un documento;
`/health/ready` responde OK; actualizar de un bundle M1 a otro M1 posterior conserva usuarios y documentos;
`make test` y `make lint` pasan; no se tocó ningún recurso Docker ajeno.

**Cierre M1 (2026-11-11):**
- Instalación limpia: `make test-install` con `zt-nms-0.1.0-offline.tar.gz` (≈ 1 GB) en el servidor aislado
  `zt-test-dind` (sin internet verificado, solo el bundle): **PASS** — admin con cambio forzado, un usuario por
  rol con sus permisos, documento subido/descargado con el mismo sha256, `/health/ready` OK.
- Actualización: `make test-upgrade OLD=dist/zt-nms-0.1.0-rc1-offline.tar.gz` → 0.1.0: **PASS** — respaldo
  `pg_dump` previo, usuarios, documento e historial de versiones conservados (mismo esquema; ADR-018).
- `make lint` y `make test` pasan (127 tests: unit + integración BD, web y laboratorio, en la BD `ztnms_test`).
- Módulos: contrato con manifiesto (incluye `topology_layers`, ADR-014) y módulo `about` de referencia.
- Recursos Docker ajenos (incl. `ollama-general`) sin cambios. Decisiones: ADR-018.

## M2 — SNMP v2c/v3 + fingerprint
- Módulo `snmp` (adaptador de fuente): get, getbulk, walk acotado (máx. PDUs y segundos), **v2c y v3**
  (SHA/SHA-224/256/384/512, AES-128/192/256), timeouts y reintentos.
- Perfiles de credencial reutilizables (v2c o v3, secretos cifrados); perfil por defecto editable en la web,
  sobrescribible por sitio y por nodo.
- `discovery/fingerprint`: sysObjectID/sysDescr (y una sonda opcional) → vendor, familia, SO, versión, perfil.
- Web: sitios, perfiles de credencial, alta de nodo (IP, sitio, rol, perfil SNMP opcional, método CLI y
  puerto) con **"Probar credenciales"**, resultado del fingerprint.
- Laboratorio: Huawei, Cisco, Raisecom y Ericsson; al menos un nodo respondiendo por v3.
- Benchmark: 50 nodos simulados, 20 OIDs cada uno → informe de tiempo y CPU (ADR de librería SNMP).
**Terminado cuando:** fingerprint correcto en todos los nodos del laboratorio dados de alta desde la web
(v2c y v3); "Probar credenciales" distingue éxito, timeout y error de autenticación; cambiar el perfil por
defecto de v2c a v3 cambia cómo se consultan los nodos que lo heredan; credenciales cifradas y ausentes de
logs; ADR del benchmark; actualización desde el bundle 0.1.0 con cambio de esquema real; regla de
instalabilidad cumplida.

**Cierre M2 (2026-11-11):**
- Laboratorio: 10 nodos v2c (5 Huawei: NE8000, NE40E/CX600, NE05E, S5720, CE12800; Cisco IOS-XE; Raisecom
  ROS; Ericsson IPOS y MINI-LINK TN; genérico) con aislamiento por IP, y un nodo **v3 real** (net-snmp por
  proxy, plan A) con todos los niveles y SHA-1/SHA-2 + AES-128/192/256; variantes Reeder "-C" probadas.
- Fingerprint correcto en los 11 nodos dados de alta **desde la web** (test de integración); familia y
  versión/release de VRP; ATN y CX por convención, marcados "sin validar". Variante AES de VRP: sin confirmar.
- "Probar credenciales" distingue OK, timeout, usuario desconocido, autenticación, privacidad (con diagnóstico
  authNoPriv) y nivel. Migrar un sitio de v2c a v3 = cambiar solo su perfil (test).
- Credenciales cifradas (solo bytes Fernet en BD) y ausentes de logs y páginas (tests).
- Vendor nuevo = YAML + grabación, sin código (test con vendor ficticio); `make profiles-check` 10/10.
- Benchmark: pysnmp se mantiene (ADR-021): 50 nodos × 20 OIDs = 0,59 % (v2c) / 0,69 % (v3) de un núcleo.
- Instalación limpia 0.2.0: **PASS**. Actualización 0.1.0 → 0.2.0 con migración 0003: **PASS** (respaldo,
  datos conservados, módulos nuevos activados). `make lint` y `make test` pasan (234 tests).
- Decisiones de implementación: ADR-022.

## M3 — Base de conocimiento: MIBs compiladas + documentos con texto completo
- Pipeline pysmi → JSON → tablas `mib_module/mib_object/mib_notification`.
- **(Confirmado por el usuario — ADR-020)** Documentos: metadatos de aplicabilidad (vendor, familia/modelo,
  versión de software, tipo: configuración/alarmas/troubleshooting), extracción de texto por página (PDF,
  Word, HTML, texto) en el rol `worker`, **OCR offline con Tesseract** para PDF escaneados, evaluación de
  `.hdx`/`.chm` de Huawei, y **búsqueda de texto completo** (PostgreSQL) filtrable por metadatos con
  resultado documento + página. Sin IA.
- Set inicial: MIB-II, IF-MIB, ENTITY-MIB, ENTITY-SENSOR-MIB, IP-MIB, BGP4-MIB, OSPF-MIB, MPLS-*-STD-MIB,
  LLDP-MIB, CISCO-CDP-MIB, SNMPv2-MIB + Cisco/Huawei/Raisecom/Ericsson que se consigan.
  **Ajuste (ADR-027 D1):** en el bundle solo las IETF/IANA; las de vendor (y LLDP-MIB, CISCO-CDP-MIB) se
  importan en cada instalación con **importación masiva** (archivos, ZIP o carpeta del servidor; compilación en
  segundo plano, dependencias entre archivos, reporte compiló/falló y por qué).
- Resolución OID↔nombre por prefijo más largo, enums, índices de tabla. MIBs estándar compiladas en la imagen.
- **Operación (ADR-023):** **auditoría** (registro append-only de quién hizo qué: altas, bajas, cambios de
  usuarios, credenciales, sitios, nodos, documentos; vista web para admin, exportable) y **respaldos
  programados de la BD** con retención (servicio `zt-backup` con la imagen de la BD — ADR-027 D2 —, `pg_dump`
  diario, N copias, estado visible en la web).
**Terminado cuando:** traduce ida y vuelta los OIDs de todas las grabaciones del lab; reporte de MIBs
que fallan al compilar sin detener el pipeline; cada acción de escritura de la web queda en la auditoría
(usuario, acción, objeto, antes/después sin secretos) y nadie puede editarla ni borrarla desde la web; un
respaldo programado se crea, respeta la retención y se restaura en un entorno limpio; un manual PDF con texto, uno escaneado (OCR), un `.docx` y
un HTML de prueba quedan buscables y la búsqueda devuelve documento y página correctos filtrando por
vendor/versión/tipo; el OCR funciona sin internet; regla de instalabilidad cumplida.

**Cierre M3 (2026-11-12):**
- MIBs: 61 módulos IETF/IANA versionados (`mibs/ietf`, origen + sha256, nunca de LibreNMS) compilados en el
  build de la imagen y cargados por `post_migrate`. **Todos los OIDs de todas las grabaciones del lab** se
  traducen ida y vuelta (test); en ramas estándar 11 437/11 437 resuelven a su objeto. Con las MIBs de vendor
  importadas desde la referencia (solo desarrollo): Huawei 6937/6937, Raisecom 241/241, LLDP 134/134,
  Ericsson 1200/1240 a nivel de objeto.
- Importación masiva con reporte por módulo; las definiciones repetidas de HUAWEI-MIB se corrigen y se informan
  (Huawei de la referencia: 11 → 226 de 240 compilan; las 14 restantes tienen errores reales de la MIB).
- Auditoría append-only (trigger) en **todas** las rutas de escritura, logins y pruebas SNMP, sin secretos;
  un test recorre las rutas y falla si una nueva no audita. Página admin con filtros y CSV.
- Respaldos: `zt-backup` (programado + "respaldar ahora", retención, archivos 600, latido); **restauración en
  un servidor borrado** con `packaging/zt-restore.sh` probada en `make test-install`.
- Documentos: metadatos de aplicabilidad, extracción por página (PDF, `.docx`, `.odt`, HTML, texto y `.chm`),
  OCR Tesseract eng+spa sin internet, búsqueda PostgreSQL con documento + página (+ etiqueta impresa) y
  filtros; enlace "Manuales para este equipo" desde el nodo. Evaluado con manuales NE40E reales: 11 701
  páginas/temas en 31 s, búsquedas de 7–104 ms (ADR-028). `.hdx`: sin muestra, pendiente.
- Bus LISTEN/NOTIFY real y servicio `zt-worker`. Imagen 361 → 510 MB (Tesseract 106 MB, 7-Zip 7 MB).
- Instalación limpia 0.3.0: **PASS** (incluye OCR sin internet, respaldo programado y restauración).
  Actualización 0.2.0 → 0.3.0 con migraciones 0004–0008: **PASS** (datos conservados; el documento subido en
  0.2.0 queda buscable; `mibdb` activado; límite de documentos 50 → 200 MB). `make lint` y `make test` pasan.
- Decisiones: ADR-027 (implementación) y ADR-028 (manuales reales, `.chm`, límites).

## M4 — Incorporación de nodos: políticas, pipeline, alta masiva, discovery y catálogo
- **Políticas** heredables global → sitio → rol → nodo (ARCHITECTURE §4.8): perfil SNMP, método CLI, etapas de
  discovery, frecuencias, modo del catálogo (preguntar / activar recomendados) e intervalo por categoría.
  Esquema sin listas de OIDs/métricas (test de ADR-024 extendido al esquema de políticas).
- **Pipeline de incorporación** (§4.9) en el rol `worker`, con `pipeline_stages` en el contrato de módulos;
  estado por etapa y nodo en la web con reintento. Etapas de M4: identificar, descubrir, catálogo.
- **Pista de vendor/modelo** en el alta (§4.1): verificación, aviso de discrepancia, uso de la pista mientras
  el nodo no responde.
- **Alta masiva** (pegar lista o CSV) con vista previa y detección de duplicados; candidatos (`node_candidate`).
- **Discovery** (§4.3): base genérica de MIBs estándar para todo equipo + parte `discover` de los perfiles YAML
  (escritos nuevos; LibreNMS solo como referencia, ADR-007). **Prioridad: Huawei** (NE40E/NE8000, ATN/CX,
  switches S/CE; ATN/CX validados con walks reales anonimizados), **luego Cisco, Raisecom y Ericsson**.
- **Catálogo** (§4.4): categorías con conteos (Base, Interfaces con filtros, Ópticas con umbrales del
  transceptor, MPLS, LLDP), "activar recomendados", selección por ítem/categoría, intervalo por categoría.
- Re-discovery periódico por política y bajo demanda.
- **Exportación de inventario** (ADR-023): nodos, sitios, componentes e interfaces a CSV y Excel, con filtros.
- **Herramientas de muestras CLI (ADR-029)**, para que el operador junte salidas reales mientras avanzan M4–M6:
  `tools/collect_cli.py` (solo Python estándar; SSH con el cliente OpenSSH del sistema vía pty, Telnet propio;
  **lista cerrada** de comandos `display`/`show` por vendor más los de sesión para quitar la paginación;
  rechaza cualquier otro; pausas, timeouts y secretos nunca en `argv`) y `tools/anonymize_cli.py` (mismo
  `mapping.json` que los walks: IPs, nombres, prompts, descripciones, números de serie; verificación de fugas).
  Probadas contra un equipo simulado `zt-lab-cli` (SSH + Telnet con prompts y salidas de prueba) que M5 reutiliza.
**Terminado cuando:** cada nodo del lab produce su catálogo con conteos por categoría, incluso un nodo sin
perfil de vendor (solo base genérica); ningún discovery supera su presupuesto; con política "automático" los
recomendados se activan solos y con "preguntar" no se activa nada; una política de sitio/rol cambia las etapas
que corren; un CSV de 50 nodos del lab se importa con vista previa y detecta duplicados; el pipeline muestra el
estado de cada etapa por nodo y permite reintentar; una pista de vendor errónea genera aviso de discrepancia;
re-discovery detecta interfaz nueva/eliminada; el inventario se exporta a CSV y Excel; el recolector CLI saca las
salidas de `zt-lab-cli` por SSH y Telnet y rechaza un comando fuera de su lista, y el anonimizador no deja fugas
(código 2 si queda un valor original); regla de instalabilidad cumplida.

**Cierre de M4 (v0.4.0, 2026-11-12):**
- Entregado: políticas heredables, pipeline en el `worker` (identificar → descubrir → catálogo), pista de vendor,
  alta masiva con vista previa, motor de discovery declarativo con base genérica + perfiles Huawei/Cisco/Raisecom/
  Ericsson, catálogo web, re-discovery, exportación CSV/Excel, `tools/collect_cli.py` y `tools/anonymize_cli.py`
  (probados contra `zt-lab-cli` por SSH y Telnet; rechazan comandos fuera de la lista y no dejan fugas), migración 0009.
- Perfiles Huawei: validados con las grabaciones del simulador (`make profiles-check`, 11/11 casos, 6 de `huawei-vrp`).
- **Laboratorio VRP virtualizado (`docs/plans/lab-vrp.md`): no operativo.** Imágenes VDI de NE40E/CX no llegan al
  prompt con vrnetlab (virtio ni IDE; sin salida por consola serie). Pendiente: qcow2 oficial u otra configuración
  QEMU. Limitación conocida: los OID de VRP virtualizado no se validaron.
- `HUAWEI-ENTITY-EXTENT-MIB` no compila (`HUAWEI-MIB` de la referencia: símbolo duplicado), así que `hw_entity_state`
  y `hw_optical` quedan sin verificar de nombre de MIB (sí contra grabaciones).
- Instalación limpia 0.4.0: **PASS** (`make test-install`). Actualización 0.3.0 → 0.4.0 (migración 0009): **PASS**
  (`make test-upgrade`, datos conservados, respaldo previo OK). `make lint` y `make test` (378 tests) pasan. El e2e de
  instalación espera ahora al `zt-worker` (la identificación es asíncrona desde M4). El bundle (1,1 GB) no contiene
  imágenes de vendor, `lab/` ni LibreNMS.
- Decisiones: ADR-031 (M4), ADR-029 (herramientas CLI), ADR-032 (lab VRP).

## M5 — Motor CLI + LLDP por CLI + validador + CLI web + dashboard (ADR-033)
Orden: E6 → E2 → E5 → E3 → E1. **LLDP se descubre solo por CLI (SSH/Telnet), nunca por SNMP.**
- **E6 Laboratorio:** `zt-lab-cli` responde `display lldp neighbor` (y `… detail`) y `show lldp neighbors detail` con
  vecindades coherentes entre los tres equipos simulados (si A ve a B, B ve a A), más un vecino desconocido.
- **E2 Motor CLI + LLDP** (módulos `cli` y `topology`): sesión SSH (asyncssh) y Telnet propio, solo lectura, lista
  permitida por perfil (clave + parámetros tipados, ADR-029), límites de sesiones, auditoría. Parsers LLDP Huawei VRP,
  Cisco IOS XE/XR, Raisecom (sintético, `validated: false`); Ericsson sin parser. Tabla `lldp_neighbor`, matching por
  chassis_id / IP de gestión / sysName, etapa `lldp` periódica (política `topology_refresh_hours`, 12 h por defecto) y refresco por nodo.
- **E5 CLI web:** menú de claves permitidas por nodo, salida monoespaciada, rol `operator`, advertencia de Telnet,
  cada ejecución en `audit_log`.
- **E3 Validador de sitio/nodo** (módulo `validators`, mínimo): `GET /api/v1/validate/site/{site}` y `/node/{id}`,
  lecturas SNMP en vivo (CPU, RAM, uptime, oper/admin, ópticas, CRC/drops, MPLS descubierto) de ambos extremos de cada
  vecindad LLDP; semáforo OK/DEGRADADO/DOWN con umbrales en `validations/optics.yaml`; pestaña "Validador".
- **E1 Dashboard** (en `about`): contadores de nodos (con filtro), interfaces ("sin datos" en errores/potencias hasta M8),
  servidor (CPU/RAM/disco/uptime), eventos; HTMX cada 30 s. Estado de nodo por chequeo `sysUpTime` cada 5 min
  (`ZTNMS_STATUS_CHECK_S`); tabla `event`; migración 0010.
**Terminado cuando:** los parsers pasan sus fixtures; ningún comando fuera de la lista llega al equipo (ni por la web);
el LLDP del lab se descubre por CLI por SSH y Telnet con matching correcto y vecino desconocido visible; el validador
muestra ambos lados de un enlace P2P del lab y detecta una interfaz caída; la CLI web audita cada comando; el dashboard
se refresca solo y sus contadores filtran el inventario; regla de instalabilidad cumplida (0.4.0→0.5.0, tag `v0.5.0`).

**Cierre de M5 (v0.5.0, 2026-11-12):**
- Entregado: E6 (LLDP coherente en `zt-lab-cli`), E2 (motor CLI SSH+Telnet, lista cerrada por perfil, credenciales CLI cifradas con
  herencia nodo→sitio→defecto, parsers LLDP Huawei/Cisco XE/XR/Raisecom, tabla `lldp_neighbor`, etapa y refresco periódico),
  E5 (consola CLI web por menú de claves, auditada), E3 (validador de sitio/nodo, `GET /api/v1/validate/site|node`), E1 (panel de
  inicio con contadores que filtran, servidor, eventos, HTMX 30 s) y chequeo de estado por `sysUpTime`. Migración 0010.
- Instalación limpia 0.5.0: **PASS**. Actualización 0.4.0 → 0.5.0: **PASS**. La primera instalación limpia falló por `asyncssh`
  ausente de la imagen (solo estaba en el grupo del laboratorio): corregido y con test (`test_runtime_dependencies.py`).
- Limitaciones conocidas: parser Raisecom sin salida real (`validated: false`); Ericsson sin parser; claves SSH no verificadas;
  RAM en % solo si el equipo reporta `mem.usage`; errores/potencias del panel de inicio «sin datos» hasta M8; el validador no usa
  `scale_from` (sensores con escala SI) en vivo.
- Decisiones: ADR-033.

## M5b — Vista web de topología, pool de credenciales CLI y alta v2c (v0.6.0, ADR-034)
- **Topología (E4):** Cytoscape.js 3.30.2 vendorizado (hash en `VENDOR.md`), `GET /api/v1/topology/graph` en formato Cytoscape JSON,
  disposición automática por fuerzas (otras: concéntrica, círculo, cuadrícula), filtros por sitio/vendor/estado, colores por estado
  (nodo: chequeo `sysUpTime`; enlace: estado de sus extremos y del LLDP), vecinos desconocidos como rombos punteados, paneles de nodo y
  de enlace (el enlace se lee en vivo por SNMP en ambos extremos reutilizando el validador). Es un grafo de red, **no un mapa**:
  `site.lat/lon` ya viajan en los datos del nodo para un hito posterior.
- **Pool de credenciales CLI:** sets con nombre reutilizables, lista ordenada con fallback por nodo/sitio/defecto, un solo cambio de
  contraseña actualiza todos los nodos del set; migración 0011 (conserva los datos de 0.5.0).
- **SNMP v2c limpio:** el alta de nodo pide solo la community; v3 sigue existiendo, plegado.
- **E5:** comandos de ópticas en el menú CLI (Huawei, Cisco IOS XE y XR) con interfaz tipada del inventario. **E6:** el simulador
  responde ópticas coherentes con el LLDP.
**Terminado cuando:** el grafo del laboratorio (LLDP aprendido por CLI por SSH y Telnet) muestra 3 enlaces P2P vistos por ambos extremos
y 1 vecino desconocido; filtros y paneles funcionan; el fallback de credenciales solo avanza ante un rechazo de autenticación; la
migración 0011 conserva y revierte los datos; regla de instalabilidad cumplida (0.5.0 → 0.6.0, tag `v0.6.0`).
- **Cierre (2026-11-13):** instalación limpia 0.6.0: **PASS**; actualización 0.5.0 → 0.6.0 (migración 0011): **PASS**, datos conservados. Suite: 442 pasados + 1 corregido (test de alta v2c).
**Limitación conocida:** el front-end del grafo (JS + Cytoscape) no se pudo ejecutar en el entorno de desarrollo (sin navegador ni
Node); se probaron el API, los fragmentos y el cableado estático. Conviene mirarlo una vez en un navegador.

## M6 — Poller + series de tiempo + vista de datos (antes M8; ADR-035)
Objetivo: que un operador agregue un nodo (IP + community v2c), vea su catálogo, active lo que quiera y **vea datos**, sin tocar un template.
- **Esquema de series (migración 0012):** `sample` (hypertable: tiempo, ítem, valor), `sample_status` (enums, solo al cambiar), agregado
  continuo `sample_1h`; compresión y retención por `ZTNMS_RETENTION_RAW_DAYS` (30) y `ZTNMS_RETENTION_1H_DAYS` (365).
- **Módulo `poller` (rol `poller`):** toma los `monitored_item` activos, agrupa por nodo e intervalo, lee por SNMP con los OID del catálogo
  (sin templates), contadores a tasa/s con wrap 32/64 y reinicio, escala del catálogo, límites por nodo y global, shard `node_id % N`,
  escritura por lotes. Marca el estado del nodo según responda o no (reemplaza al chequeo de `sysUpTime` en nodos con ítems activos).
  Servicio `zt-poller` en compose, instalador y bundle.
- **Vista de datos:** pestaña «Datos» del nodo con valor actual y gráficos SVG generados en el servidor (1 h, 6 h, 24 h, 7 d); catálogo con
  último valor y última lectura; panel de inicio con errores y potencias degradadas reales.
- **Catálogo en modo automático por defecto** (los recomendados se activan al terminar el discovery), con intervalos sugeridos de 300 s.
- **Auto-monitoreo de zt-nms** (ADR-023): lag y duración de ciclos del poller, consultas en vuelo, timeouts, tamaño de la BD.
- Diagnóstico de primer discovery contra red real: qué tablas respondió el equipo y cuáles no.
**Terminado cuando:** alta con community desde la web, el pipeline corre solo, los recomendados se activan, el poller escribe muestras y la
vista de datos las muestra (prueba punta a punta en el laboratorio); tasas verificadas contra valores conocidos con wrap y reinicio; 50
nodos simulados a 60 s sin atraso durante 1 h; auto-monitoreo visible; regla de instalabilidad cumplida (0.6.0 → 0.7.0).

**Cierre de M6 (v0.7.0, 2026-11-13):**
- Entregado: migración 0012 (hypertables `sample`/`sample_status`, agregado continuo `sample_1h` en tiempo real, últimos valores, ciclos del
  poller); módulo `poller` y servicio `zt-poller` (compose, instalador, restauración); tasas de contadores con wrap 32/64, reinicio y reboot;
  estados guardados solo al cambiar; estado del nodo mantenido por el poller; vista de datos con gráficos SVG del servidor (sin librería JS);
  catálogo con último valor; panel de inicio con errores/ópticas reales y salud del poller; diagnóstico de discovery por nodo; catálogo en
  modo automático por defecto. Prueba punta a punta con el laboratorio y el lector SNMP real: alta con solo la community → fingerprint →
  discovery → recomendados activados → poller → datos visibles.
- Suite completa: **474 pasados**, 0 fallos (dos pruebas se ajustaron al modo automático por defecto y se agregó una que lo fija).
- Instalación limpia 0.7.0: **PASS**. Actualización 0.6.0 → 0.7.0 (migración 0012): **PASS**, datos conservados.
- **Benchmark (`docs/bench/poller-m6.md`, 3 rondas de 60 s, 50 nodos simulados):** 711/711 muestras, 0 errores, atraso máx. 1,5 s,
  CPU ~23 % de un núcleo, 230 MB. **No cumple todavía lo prometido:** el objetivo era 1 hora sin atraso (solo se midieron 3 min) y la
  lectura de un nodo tardó 12 s de media para ~5 ítems (probable costo de crear una sesión SNMP por nodo y ronda, más el simulador en el
  mismo host; sin confirmar). Queda como pendiente medir 1 h y perfilar ese tiempo antes de escalar.
- Limitaciones conocidas: el front-end del grafo de M5b y los gráficos no se vieron en un navegador (sin Node/navegador en la VM; los SVG se
  verifican como XML); p95 del agregado de 1 h no incluido (avg/min/max/n); el discovery sigue validado solo con grabaciones del simulador.
- Decisiones: ADR-035.


## M7 — Alertas, eventos y receptor de traps v2c (v0.8.0, ADR-036)
Módulo `alerting` + servicio `zt-trapd` (rol `trapd`). Solo lectura sobre la red; SNMP v2c.
- **Motor de reglas:** regla = `metric_key` + condición + umbral de disparo + umbral de recuperación (histéresis) + duración mínima +
  severidad. Por tipo de métrica, nunca por equipo. Precedencia: anulación en un ítem > sección `alerts:` del perfil de vendor > valores por
  defecto en un YAML de datos; las ópticas usan primero los límites del propio transceptor. Solo alerta lo que el operador activó.
  Un worker evalúa despertado por el poller al cerrar cada ronda.
- **Eventos y alertas:** `alert_rule`, `alert` (estado actual: active → acknowledged → resolved, con resolución automática) y `alert_event`
  (hypertable append-only: umbral, trap, ack, resolución, nota). Etiquetas: severidad, ack manual con autor, causa raíz, nota.
- **`zt-trapd`:** receptor v2c (UDP 1162; 162 en producción), solo communities de los perfiles marcados «para traps» e IP conocida (si no:
  evento `invalid_community`/`unknown_source` con límite de frecuencia), decodificación con mibdb, deduplicación en ventana configurable,
  vínculo al nodo por IP, pares `linkDown`/`linkUp` abren y cierran la alerta de interfaz.
- **Web:** pestaña «Alertas» (activas, historial, filtros por severidad/nodo/sitio, ack, línea de tiempo), sección «Traps» y conteo por
  severidad en el panel de inicio.
- **Notificación ntfy** (opcional, apagada por defecto): `ZTNMS_NTFY_URL`/`ZTNMS_NTFY_TOPIC`/token opcional solo por entorno, mensaje con
  conteos por severidad y sin nombres; las pruebas usan un servidor HTTP local.
**Terminado cuando:** enlace caído, CPU alta y potencia degradada del laboratorio abren la alerta correcta y la cierran solos al recuperarse;
ráfaga de 1.000 traps en 10 s con ≥ 99 % recibido; trap de origen desconocido o community inválida queda como evento; ack desde la web;
suite, lint y mypy en verde; regla de instalabilidad cumplida (0.7.0 → 0.8.0, tag `v0.8.0`).

**Cierre de M7 (v0.8.0, 2026-11-13):**
- Entregado: migración 0013 (`alert_rule`, `alert`, `alert_label`, hypertable `alert_event` de solo anexado); motor de reglas con histéresis,
  duración mínima y escalado; reglas por defecto en `alerts/default.yaml` (datos, sin OID), sección `alerts:` de los perfiles, límites propios del
  transceptor y reglas del operador (global/nodo/ítem) editables desde la web; evaluador despertado por el poller; alerta de nodo caído;
  `zt-trapd` (v2c, informs, verificación de community y origen, eventos «rechazados» con límite por minuto, deduplicación, vínculo al nodo,
  linkDown/linkUp abren y cierran alertas sin duplicar las del poller); pestaña «Alertas» (activas, historial, detalle con línea de tiempo, ack,
  etiquetas, resolución manual, traps decodificados, reglas), API de solo lectura y conteo por severidad en el inicio; ntfy opcional (apagado
  por defecto, solo conteos, sin nombres, token por entorno).
- Suite completa: **529 pasados**, 0 fallos. Instalación limpia 0.8.0: **PASS**. Actualización 0.7.0 → 0.8.0 (migración 0013): **PASS**, datos
  conservados y `alerting` agregado a `ZTNMS_MODULES` por el instalador.
- Ráfagas medidas contra un socket UDP real en loopback: 1.000 traps en 10 s sin pérdida (criterio ≥ 99 %) y 2.000 sin pausas, 2.000 de 2.000.
  Dependen del buffer UDP del kernel (aquí `net.core.rmem_max` = 25 MB); en un servidor con el valor de fábrica conviene subirlo (ver INSTALL).
- **Verificación manual pendiente:** enviar un trap UDP real desde el host al puerto publicado de `zt-trapd` del stack vivo
  (`lab/traps/trapgen.py`, con `uv run`). No se hizo: el `.env` de desarrollo tenía los módulos viejos y `zt-trapd` arrancó sin workers.
  Los tests usan el receptor en proceso con un socket real, no el contenedor publicado.
- Otros pendientes: la ntfy nunca se probó contra un servidor real (solo uno local; no se envió nada a internet ni se usó el topic);
  benchmark de 1 hora del poller y los 12 s por nodo (M6) siguen sin hacerse; los umbrales por defecto salen de simulaciones, no de la red real;
  el contenido de `alerts/default.yaml` y los gráficos/grafo nunca se vieron en un navegador (sin Node/navegador en la VM).
- Decisiones: ADR-036.

## M7b — Notificaciones por canales, mantenimiento y disponibilidad (resto del antiguo M9)
- Canales de notificación (correo SMTP, Telegram, Teams, webhook JSON) con reglas por severidad/sitio/tipo, reintentos y registro de envíos.
- Ventanas de mantenimiento (silencian alertas y notificaciones por nodo o sitio; los eventos se registran marcados «en mantenimiento»).
- Reportes de disponibilidad por sitio y nodo desde los estados de alerta; alerta de auto-monitoreo (lag del poller, BD, respaldo vencido).
- Traps v1 y v3 (traps e informs, usuarios de los perfiles de credencial).

## M8 — POP (sitio con nemónico) + importación masiva Excel (v0.9.0, ADR-037)
- **Parte 1, correcciones del laboratorio:** communities del snmpsim por familia de vendor, credenciales SNMP del lab sembradas con
  `make lab-seed` (solo lab), potencias ópticas sintéticas en snmpsim y verificación en vivo del validador.
- **POP = nemónico = sitio físico** (aditivo sobre la tabla `site`: `nemonico` único, `tipo`, `region`, `direccion`, `comuna`).
  API `/api/v1/pops` (alias de `/sites`), pestaña «POPs», nodos sin POP visibles (LEFT JOIN, filtro «sin POP»).
- **Importación masiva** extendiendo `core/candidates.py`: `.xlsx` (sin guardar el archivo), mapeo de columnas (nunca community),
  importación de solo POPs, extracción de nemónico con reglas editables, vista previa obligatoria, idempotencia, auditoría con conteos.
- **Escala:** paginación de nodos, importación en segundo plano con progreso, descubrimiento escalonado con límite; tests de 1.000 y 10.000 filas.
- `make check-env` (compara `ZTNMS_MODULES`, no reescribe el `.env`) y regla de datos de empresa en CLAUDE.md.
**Terminado cuando:** criterios del prompt de M8 cumplidos, `make test` pasa, bundle + instalación limpia + actualización 0.8.0→0.9.0, tag v0.9.0.

## M9 — Validadores con motor de reglas (antes M8; ADR-036, renumerado por ADR-037)
- Módulo `validators` (ARCHITECTURE §7.1): definiciones YAML, mini-lenguaje de reglas seguro, recolección
  desde lo almacenado o en vivo (SNMP/CLI, solo lectura, con límites), historial `validation_run/result`.
- **Validadores SNMP + CLI (ADR-029):** cada dato (`fact`) de una validación declara su fuente SNMP y, por
  vendor/familia, el comando CLI (clave de la lista permitida del perfil) y el parser de su salida. **Regla:
  lo que SNMP entrega bien se lee por SNMP; CLI solo si SNMP no lo da o el perfil lo marca como poco
  confiable (con motivo y prueba).** La evidencia dice qué fuente se usó.
- **Prioridad Huawei para MPLS:** parsers de `display mpls ldp session`, `display mpls l2vc` /
  `display l2vpn`, `display bfd session all`, `display interface brief`, `display transceiver verbose`; luego
  Cisco: `show mpls ldp neighbor`, `show l2vpn xconnect` / `show xconnect all`, `show bfd neighbors`.
  Cada parser pasa sus fixtures sintéticos y, cuando el operador las aporte, las salidas reales anonimizadas.
- Validaciones iniciales: enlace P2P, nodo, sitio, MPLS. Umbrales de ópticas por tipo (`validations/optics.yaml`).
- Botón "Validar" en nodo, sitio y enlace; API; reporte exportable (HTML/JSON/CSV).
- Capa de estado para la topología (§3.4): color verde/amarillo/rojo/gris en el mapa.
**Terminado cuando:** en el lab, cada validación inicial da OK sobre la red sana y detecta su falla
(enlace caído, óptica fuera de rango simulada, vecino LLDP incoherente, sesión BGP/LDP caída) con evidencia
(valor, umbral, fuente, timestamp); funcionan con IA apagada; agregar una validación nueva = solo un YAML
(probado); el mapa se colorea por la capa de estado; la validación MPLS del lab usa SNMP donde hay datos y CLI
(contra `zt-lab-cli`) solo para lo que SNMP no da, y la evidencia lo indica; una validación que referencia un
comando ausente de la lista permitida del perfil no carga (error con archivo y campo); los parsers Huawei y
Cisco pasan sus fixtures; regla de instalabilidad cumplida.

## M10 — Servidor MCP (antes M9; ADR-037) (módulo `mcp`, activable)
- **Registro de herramientas de solo lectura** en el contrato de módulos (campo `tools`, ARCHITECTURE §3.5):
  cada módulo aporta las suyas con entrada/salida tipadas, permiso y rol mínimo. Es el mismo registro que
  usará el agente de IA en M12 (las mismas capacidades, una sola implementación).
- Herramientas iniciales: estado de nodos y sitios (identificación, pipeline, catálogo, última validación),
  ejecutar un validador y leer su resultado, topología LLDP (vecinos de un nodo, enlaces de un sitio), buscar y
  resolver en MIBs, buscar en manuales (documento + página), y **ejecutar en vivo un comando CLI de la lista
  permitida** del perfil del nodo (por clave y parámetros tipados, vía el adaptador `cli`; salida en texto y,
  si hay parser, estructurada).
- **Nunca** comandos de configuración ni modo config; no existe herramienta de escritura (un test falla si se
  registra una). Cambios de configuración serían otro módulo, con aprobación humana por cambio: fuera de alcance.
- Transporte HTTP de MCP (*Streamable HTTP*) en el rol `api` (`/mcp`, mismo puerto que la web); librería con
  ADR al empezar el hito.
- **Tokens por usuario** (`api_token`: hash, prefijo visible, nombre, vencimiento, último uso, revocación),
  creados en la web y mostrados una sola vez; el token tiene el rol de su usuario (los mismos de la web; un
  usuario desactivado invalida sus tokens). Sirven también para la API REST.
- **Cada llamada en la auditoría** (usuario, herramienta, argumentos sin secretos, resultado, duración).
  **Límites:** llamadas por minuto por token, sesiones CLI concurrentes del MCP (además de los límites del
  adaptador por nodo y globales) y comandos CLI por minuto (`ZTNMS_MCP_*`).
- Se activa con `ZTNMS_MODULES` (`mcp`); las herramientas visibles dependen de los módulos activos.
**Terminado cuando:** un cliente MCP de prueba lista y llama las herramientas con un token; un token de
`lectura` no puede ejecutar CLI en vivo ni validadores en vivo, uno de `operador` sí; un token revocado o
vencido es rechazado; un comando fuera de la lista permitida o un parámetro que no está en el inventario del
nodo nunca llega al equipo (probado contra `zt-lab-cli`); cada llamada aparece en la auditoría; los límites de
frecuencia y de sesiones CLI se cumplen bajo carga; con el módulo desactivado `/mcp` no existe y todo lo demás
funciona igual; regla de instalabilidad cumplida.


## M11 — Topología multi-fuente (antes M10)
- containerlab con `zt-lab/frr-snmp` (FRR + snmpd + lldpd AgentX); vecindades OSPF/BGP/LDP y sesiones MPLS
  como enlaces lógicos sobre la topología física; consulta de impacto.
- Guía de dimensionamiento validada.
**Terminado cuando:** la topología del lab (física y lógica) se descubre sola y refleja un enlace caído;
regla de instalabilidad cumplida.

## M12 — Conectores de datos externos (opcional) (antes M11)
- Módulo `connectors` (ARCHITECTURE §10): MySQL, PostgreSQL, SQLite, CSV/Excel; solo lectura; credenciales
  cifradas; ADR de drivers.
- Flujo web: conectar → explorar con vista previa → mapear a sitio/nodo/enlace/inventario → simular → importar;
  mapeos guardados, importación única o programada; exportar/importar paquete para servidores sin acceso.
- Contraste con lo descubierto: confirmado / importado no verificado / conflicto (gana lo descubierto,
  diferencia a revisión). Caso de uso: base LLDP del usuario (muestra anonimizada).
**Terminado cuando:** una base de prueba (MySQL y SQLite del lab, y un CSV) se mapea e importa desde la web;
la simulación coincide con el resultado real; un dato que coincide queda confirmado, uno nuevo queda "no
verificado" y uno contradictorio no pisa lo descubierto y aparece en revisión; el conector nunca escribe en
la fuente (probado con usuario de solo lectura); zt-nms funciona igual con el módulo desactivado; regla de
instalabilidad cumplida.

## M13 — IA + RAG (parte del producto, activable) (antes M12)
- Activable con `ZTNMS_AI_ENABLED`; con IA desactivada todo lo demás funciona igual.
- **Fuente principal: manuales de vendor** con metadatos (vendor, familia/modelo, versión de software, tipo);
  el RAG filtra por esos metadatos según el fingerprint del nodo consultado y **cita documento y página**.
- Otras fuentes: MIBs, eventos y alertas con sus etiquetas (ack, causa raíz, falso positivo), inventario y
  topología.
- Embeddings sobre la base de texto por página de M3; búsqueda híbrida texto completo + pgvector,
  combinada con filtros SQL (nodo, sitio, tiempo, severidad, tipo de fuente, metadatos del documento).
- Backend de embeddings y LLM configurable: GPU local, Ollama externo o API. **Nunca** usar el contenedor
  `ollama-general` de esta VM salvo que el usuario lo configure explícitamente.
- Agente con herramientas de solo lectura **del mismo registro que el servidor MCP (M7)** (consultas SQL
  acotadas, estado de nodo, topología, documentos, **validadores**, CLI en vivo de la lista permitida) que **cita sus fuentes**; explica resultados de validadores y nunca
  inventa chequeos.
**Terminado cuando:** con IA desactivada todo funciona igual (tests sin IA pasan); con IA activa responde
preguntas sobre eventos, inventario y documentos del lab citando los datos usados (documento y página en
el caso de manuales, filtrados por el fingerprint del nodo); ninguna herramienta del
agente puede escribir; regla de instalabilidad cumplida.

## Backlog
- Transporte de microondas: Huawei RTN 950/980, gama de microondas Ericsson (LibreNMS tiene la grabación `ericsson-ml`).
- Perfiles que solo se pueden validar con walks reales anonimizados.
- Evaluar una imagen de BD más liviana para reducir el bundle (hoy ~1 GB por `timescaledb-ha`).
- Documentos Huawei `.hdx` (HedEx): implementar cuando haya una muestra (ADR-028).
- Subir un ZIP con varios manuales (un documento por archivo, mismos metadatos) y sugerir vendor/familia/versión
  leyendo la portada del manual (ADR-028).
- Búsqueda entre idiomas (consulta en español sobre manuales en inglés): con la búsqueda semántica de M12.
- Conectores para inventarios Zabbix/PRTG; LDAP; NETCONF/gNMI y northbound de gestores de vendor (como adaptadores de fuente).
