# Cierre de la primera versión instalable (V1)

Preparado 2026-11-18 a partir de `ROADMAP.md`, `DECISIONS.md` (ADR-001…067), las pruebas y las comprobaciones del laboratorio. **Solo laboratorio:** nada de esto
se ha visto contra la red real. Alcance de V1: **PE-RAN, ATN/ACSR, R6K y transporte** (microondas/óptico), con prioridad en **descubrimiento, continuidad de
recolección, alertas, recuperación y respaldo**.

Leyenda: ✅ implementado **y verificado en el laboratorio** · 🟨 implementado, **necesita datos reales** para validarse · ⬜ falta.

## 1. Funciones transversales

| Función | Estado | Evidencia / qué falta |
|---|---|---|
| Alta de nodo, POP/sitio como dato del nodo, importación CSV/Excel/lista, **actualización masiva de existentes** (ADR-063, 067) | ✅ | pruebas de integración + Chromium (Excel, OID, eventos, actualización); sin datos reales de la empresa (regla del repo) |
| Fingerprint e identificación por perfil (Huawei VRP, Cisco IOS/IOS-XE/XR, Raisecom, Ericsson IPOS/MINI-LINK TN, net-snmp) | ✅ lab · 🟨 real | 5 familias identificadas solas (`test_family_flow`); reglas `PE \bNE40E` y familia `acsr` son **supuestas** (`validated: false`) |
| Discovery completo, parcial (presupuesto agotado) y por timeout; re-discovery con diff; repetirlo no duplica | ✅ | `test_family_flow`, M10; el nodo que no responde queda «falló» sin identidad |
| Catálogo por capacidades, políticas, selección masiva, interfaces por UP y descripción, ítems por OID y por comando CLI | ✅ | ADR-043/047/051/065/066, Chromium |
| Poller: continuidad, contadores (wrap/reinicio), carriles SNMP/CLI, shards | ✅ | `test_poller*`, `scripts/lab_resilience.py` 20/20 en el stack vivo: tras reiniciar el poller la primera muestra llega en **46 s** y tras reiniciar PostgreSQL en **51 s**, sin duplicados ni silencios mayores a un intervalo (ítems de 300 s); `docs/bench/resilience-lab.md` |
| Benchmark del poller: 50 nodos a 60 s durante **1 h** | 🟨 | [Ensayo completo](bench/poller-m6.md): 31.760/43.200 muestras y atraso registrado de 20,9 s. Queda corregir la cadencia y perfilar el tiempo por nodo con telemetría fiable. |
| Alertas (reglas globales/lote/nodo/ítem, histéresis, caída y recuperación), eventos, historial | ✅ | `test_family_flow` (la caída abre y la recuperación cierra), resiliencia en vivo (caída del simulador: alertas abiertas y resueltas solas, historial conservado) |
| **Detección de nodo caído** | 🟨 decisión de operación | con `ZTNMS_STATUS_CHECK_S=300` y 2 fallos seguidos tarda **5–10 min** en marcar «sin respuesta» y ≈ 5 min en volver a UP; si la operación necesita menos, se baja el valor (mín. 30 s) |
| Traps v2c (≥ 99 % de 1.000 en 10 s) y su correlación con el nodo | ✅ lab · 🟨 real | falta **un trap UDP real** contra el `zt-trapd` del stack vivo (equipo real o generador fuera del host) |
| Traps **v1** y **v3** | ⬜ | M7b (ADR-019/036); la red real usa v2c |
| Notificaciones: **ntfy** | 🟨 | probado solo contra un servidor HTTP local; sin servidor real |
| Notificaciones: correo, Telegram, Teams, webhook genérico | ⬜ | M7b |
| **Ventanas de mantenimiento** (silenciar por nodo/sitio) | ⬜ | M7b |
| **Reportes de disponibilidad** por sitio/nodo | ⬜ | M7b |
| Auto-monitoreo (Sistema, alerta de atraso del poller) | ✅ | M9 |
| Respaldo programado y «Respaldar ahora», restauración, instalación limpia y actualización conservando datos | ✅ | `make test-install` / `make test-upgrade` (resultado de esta preparación en la sección 5); restauración de un respaldo vivo en una base aparte con conteos idénticos (`lab_resilience.py`) |
| Seguridad: identidad SSH, secretos por servicio, HTTPS/proxy, auditoría | ✅ lab · ⬜ Telnet | Telnet **sin identidad** (segmentar la red de gestión; ADR-050/058) |
| Topología LLDP **por CLI** (ADR-033) | ✅ Huawei (lab) · 🟨 Raisecom (parser con muestras sintéticas) · ⬜ Ericsson | sin parser Ericsson hasta tener una salida real |
| Mapa de POPs, estado de sitio, impacto de un nodo por LLDP | ✅ lab | el mapa se vio en navegador con teselas OSM; falta ver con coordenadas reales |
| Fuentes de datos externas / Neo4j de solo lectura (M12) | ✅ lab ficticio · 🟨 real | grafo real sin verificar (propiedades atípicas, tamaño, coste de `shortestPath`) |
| Correlación de ruta end-to-end e impacto IP+TX (M13) | ⬜ | no es requisito de V1 si el impacto por LLDP y el grafo externo bastan |
| Importadores Zabbix/PRTG (M14), IA/RAG (M15), escala 1.000+ (M16), loops L2 (M17), afectación 3G/4G/5G (M18) | ⬜ | posteriores a V1 |

## 2. Por familia del alcance

### PE-RAN (Huawei NE40E / CX y afines)
- ✅ Interfaces, CPU/RAM/temperatura, BGP, OSPF, MPLS (LDP, TE, VRF, pseudowires, BFD), DDM óptico, alarmas, LLDP por CLI — **contra grabaciones** de VRP (`vrp_ne`, `vrp_ne8000`) y el lab.
- 🟨 La grabación `vrp_ne` está catalogada como NE40E pero su sysDescr **no trae modelo** y el comentario del perfil dice CX (placas CX68): no se corrige sin dato real. Los nombres de `hw_entity_state`/`hw_optical` **no se han verificado** contra un equipo real (sus MIB `OPTIX-*` no compilan).
- 🟨 El VRP virtualizado (`docs/plans/lab-vrp.md`) se descartó por instrucción: no hay un VRP «vivo» donde probar CLI y SNMP juntos.

### ATN / ACSR (Huawei acceso)
- ✅ ATN: perfil y grabación **sintética** (`huawei-atn-sim`) con todas las categorías del catálogo; importación por nombre (nemónico del hostname) y tipo de nodo.
- 🟨 ACSR: la familia `acsr` es un patrón **supuesto**; falta un sysDescr/sysObjectID reales. ATN real: sin grabación pública.

### R6K (Ericsson Router 6000)
- ✅ Perfil `ericsson-ipos` verificado con la grabación SSR 8020 (interfaces, CPU, MPLS básico); credenciales v2c/v3.
- 🟨 Sin **modelos confirmados** (sin sugerencia de tipo), sin parser LLDP Ericsson (⬜ hasta una salida real), sin DDM verificado en equipo real.

### Transporte (microondas y óptico)
- ✅ MINI-LINK TN: potencia Tx/Rx, estado, ES/SES/UAS/BBE, capacidad; categoría `transport_radio`; reglas de alerta de radio; enlaces `transport` en la topología; DDM de Raisecom y Ericsson dentro de `optics`.
- 🟨 **Modulación adaptativa y capacidad actual** solo se probaron con el nodo **FICTICIO** `.23` (valores inventados).
- ⬜ `transport_optical` (lambdas, OSNR, EDFA; falta OPT-IF-MIB), `transport_protection` (SNCP/MSP/anillos), Huawei RTN/OptiX (las MIB de radio no compilan), Cisco óptica coherente, BER/SNR/MSE de radio (la MIB no lo expone como magnitud).
- 🟨 Neo4j real (ver arriba).

## 3. Comprobaciones con datos reales (lista concreta)

**Nada de esta lista se entrega como muestra, tampoco anonimizado** (`LAB.md`, «Datos de la red real»): se revisa dentro de la red del operador y fuera solo va lo que esa sección enumera.

1. **Identificación y descubrimiento en un equipo real de cada tipo** (modelo, versión y `sysObjectID`; en Huawei, además, el resumen sin valores): un **PE-RAN** (NE40E o CX, el que sea), un **ATN**, un **ACSR**, un **R6K** y un **MINI-LINK con modulación adaptativa** (la tabla ACM). Si hay RTN/OptiX o óptica coherente Cisco en el alcance, uno de cada uno.
2. **Revisión de la salida de CLI de vecinos LLDP** (`display lldp neighbor`, `show lldp neighbors detail` o equivalente) de Huawei, Raisecom y Ericsson, con un par de vecinos conocidos, para validar el parser Raisecom y escribir el de Ericsson.
3. **Neo4j real**: nombres de etiquetas, propiedades y tipos de relación (sin valores), orden de magnitud, y una cuenta de **solo lectura** configurada en tu instalación para medir allí el coste de `shortestPath`.
4. **Nomenclatura**: la regla de formación de los nombres por tipo (ATN, ACSR, R6K, PE), con ejemplos inventados, y comprobar allí con los nombres reales las reglas de extracción del POP.
5. **Qué debe alertar y cómo avisar**: lista de alertas deseadas con severidad (p. ej. enlace caído, Rx bajo, modulación degradada, nodo caído, CPU), **canales** de notificación a habilitar (ntfy real, correo/SMTP, Telegram, Teams, webhook) y **ventanas de mantenimiento** habituales. Con eventos reales, cada canal se prueba solo contra un destino dentro de tu red.
6. **Traps**: qué equipos los envían, su versión (v1/v2c/v3) y los OID de enterprise que importan; idealmente **un trap real** hacia el `zt-trapd` de tu instalación, nunca al de desarrollo.
7. **Escala y retención**: cantidad de nodos, interfaces medias por nodo, intervalo deseado y cuántos meses de historial, para dimensionar, corregir el déficit medido en el ensayo de 1 h y preparar el de 24 h.
8. **Servidor destino**: CPU, RAM, disco, SO y versión de Docker/Compose, si hay proxy HTTPS o solo red de gestión, y qué tipo de destino, dentro de tu red, recibe los respaldos (sin direcciones ni rutas).
9. **Identidad SSH**: cargar en tu instalación las huellas de los equipos con CLI (no se entregan); decir si hay equipos solo con Telnet.
10. **Raisecom**: modelo, versión y `sysObjectID` reales (y si exponen DDM por SNMP).

## 4. Módulos y piezas antes del bundle final

**Módulos de fábrica (`ZTNMS_MODULES`)**, ya existentes y verificados: `about, snmp, discovery, mibdb, cli, topology, selfhealth, datasources, validators, poller, alerting` (el `.env` de desarrollo ya los tiene; `make check-env` lo comprueba).

**Falta construir para que V1 cubra el alcance de operación (M7b):**
1. **Canales de notificación** (correo, Telegram, Teams, webhook) además de ntfy — dentro de `alerting`.
2. **Ventanas de mantenimiento** por nodo/sitio (silencian alertas, quedan en el historial).
3. **Disponibilidad** por sitio/nodo (reporte) sobre el estado ya registrado.
4. **Traps v1 y v3** en `trapd` (si los equipos reales los usan; v2c ya está).
5. Cerrar el criterio de **transporte óptico/protección** solo si el alcance de V1 lo exige; si no, se declara fuera de V1.

**No necesarios para V1** (placeholders vacíos `ai`, `connectors`, M13–M18).

**Antes de generar el bundle final:** (a) la lista anterior decidida (construida o declarada fuera de V1), (b) los datos reales 1–2 y 5–6 incorporados como perfiles/reglas, (c) cerrar el déficit del benchmark de 1 h (50 nodos) y perfilar el tiempo por nodo, (d) un trap UDP real recibido, (e) versión y tag (`1.0.0`), `make bundle`, `make test-install` y `make test-upgrade` desde la versión previa, (f) copia del `.env` con `ZTNMS_SECRET_KEY` y plan de respaldo fuera del servidor y dentro de la red del operador.

### Puertas de entrega para el otro servidor

| Clase | Pendiente verificable |
|---|---|
| Instalación técnica | Confirmar requisitos del destino (§3.8), modo de acceso, espacio y destino de respaldos fuera del servidor, dentro de la red del operador. Identificar la versión instalada si se trata de una actualización. Construir el bundle de entrega con versión nueva, commit y checksum. Probar instalación limpia, actualización desde el origen identificado, restauración con la misma clave de cifrado, descifrado de credenciales y continuidad de muestras. |
| Decisión de alcance V1 | Confirmar qué canales adicionales a ntfy son obligatorios, si mantenimiento y reportes de disponibilidad entran en la primera entrega, y si se incluye óptica/protección. Decidir traps v1/v3 según los emisores reales. Registrar lo que se difiere antes de versionar el bundle final. |
| Evidencia para operar | Matriz por modelo/versión con SNMP y LLDP, nomenclatura y huellas SSH; trap UDP representativo y entrega al canal escogido; esquema y medición de Neo4j si se habilita; carga y retención para dimensionar. Los resultados de laboratorio se registran como tales. |
| Diferible | Canales, mantenimiento, disponibilidad y cobertura de traps o transporte que el alcance aprobado deje fuera. La correlación avanzada y los demás hitos posteriores siguen en el roadmap. |

Los resultados históricos de instalación limpia y actualización 0.9.0 → 0.12.0
corresponden a esos artefactos, anteriores a la migración 0032. El tar de 0.12.0
puede servir como origen adicional de actualización si representa el destino.
Los checksums de ambos tar históricos coinciden con sus archivos `.sha256`.
El empaquetador rechaza una versión si su tar o su checksum ya existen.
El tar se publica después de su checksum. Una interrupción abrupta entre
ambos pasos puede dejar solo el checksum, que bloquea la reutilización de la
versión hasta que el operador compruebe el estado del artefacto.
El tar de salida necesita una versión distinta.

### Línea base aceptada para el piloto interno

`0.13.0-rc.2` verifica instalación limpia y restauración aislada.
`rc.1` queda rechazado por los permisos de lectura de la imagen.
Siguen pendientes la certificación de actualización desde 0.12.0
por falta del entorno histórico y su clave, y el rollback de versión.
El restaurador del árbol posterior superó una interrupción SIGTERM de
`pg_restore` y el reintento completo en un motor aislado con el RC.2
como base. El tar y su manifiesto conservan su contenido original.
[Detalle y evidencia del piloto](HANDOFF.md#m7b--candidato-instalable-local-0130-rc2).

### Procedimiento de rollback pendiente de ensayo

En un motor Docker aislado, identificar el bundle de origen y verificar
su checksum, registrar imágenes y migraciones, y comprobar el respaldo
previo al cambio con la clave de ese origen. Ensayar primero el avance
con `scripts/test_upgrade.sh` y puertos privados definidos mediante
`ZTNMS_TEST_WEB_PORT`, `ZTNMS_TEST_DB_PORT` y `ZTNMS_TEST_TRAP_PORT`.
Para volver, detener el candidato, iniciar la imagen anterior en una
base de ensayo vacía y restaurar el respaldo **anterior al cambio** con
la configuración y clave preservadas. Verificar revisión Alembic,
readiness, recuentos, descifrado y continuidad de muestras antes de
considerar el rollback demostrado. La responsabilidad de facilitar el
origen es del custodio de respaldos y de Marcel. **Un respaldo con datos reales y su clave no salen de la
red del operador:** el ensayo con él se hace allí; en desarrollo (y para Codex) solo con un respaldo sintético.

### Opciones de alcance operativo pendientes de aprobación

- **V1 operativa con alcance seleccionado.** Antes del candidato se
  implementan los canales, mantenimiento, reportes y versiones de traps
  exigidos para la primera operación. Registrar la selección explícita y
  las funciones diferidas junto con el alcance óptico/protección.
- **V1 operativa con M7b completo.** Las cuatro piezas forman parte del hito
  de entrega. El benchmark de laboratorio, las comprobaciones del destino
  y el trabajo M11/M12 respaldado por evidencia pueden avanzar en paralelo.

### Decisión de alcance (2026-11-26, usuario)

**Aprobada la opción A (alcance seleccionado) para la POC con `v0.15.4`, sin piezas nuevas de M7b.** Quedan **diferidos**: los canales de
notificación adicionales a ntfy, las ventanas de mantenimiento, el reporte de disponibilidad y los traps v1/v3. M11 sigue en pausa
(óptica y protección fuera). El ensayo de 24 h de M16 espera ventana. **La conexión a equipos reales se autoriza por separado.**

## 5. Verificaciones de esta preparación (2026-11-18)

| Verificación | Resultado |
|---|---|
| Suite completa (`pytest tests`, sin `test_import_volume` ni `cli_collect`/`counter_wrap`) sobre el árbol con la actualización masiva y los nodos simulados | **975 pasados, 2 saltados, 11 deseleccionados, código 0** |
| Actualización masiva de nodos existentes (ADR-067) | commit `9996362`; 4 pruebas de integración, escenario de auditoría y 38 comprobaciones en Chromium + 1 de base de datos |
| Nodos simulados de varias familias, de extremo a extremo (discovery completo/parcial/timeout, interfaces por UP, activación repetida, muestras, OID ausente, caída y recuperación) | commit `70706bb`; `tests/integration/test_family_flow.py` |
| Resiliencia en el stack vivo con el laboratorio | commit `6abf61f`; 20/20, código 0 (sección 3 de `docs/bench/resilience-lab.md`) |
| Bundle, instalación limpia y actualización | ver el informe final de la sesión (hashes y códigos) |

**Límites de las pruebas simuladas:** el simulador es estático (las muestras de contadores avanzan, pero un enlace no «cae» solo): la caída de interfaz se inyecta donde el poller convierte la
respuesta en muestra; la caída de nodos se provoca parando el contenedor del simulador. Nada de esto sustituye a un equipo real.
