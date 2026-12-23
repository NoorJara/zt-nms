# Laboratorio simulado — zt-nms

No hay equipos reales Cisco/Huawei/Raisecom/Ericsson disponibles. El desarrollo y las pruebas se hacen
contra nodos simulados. Todo lo del laboratorio vive en `lab/` y **nunca** se instala en producción.

## Referencia LibreNMS (solo lectura)
Clon de LibreNMS en `lab/reference/librenms` (ignorado por git, ~1,1 GB), fijado al tag estable `26.10.2`
(commit `17387db6dcb8`). Para recrearlo:
```bash
git clone --depth 1 --branch 26.10.2 https://github.com/librenms/librenms.git lab/reference/librenms
```
Sirve para consultar qué OIDs/tablas y reglas de detección usa cada OS
(`resources/definitions/os_detection/*.yaml`, `resources/definitions/os_discovery/*.yaml`;
hay `vrp`, `ios`, `iosxe`, `iosxr`, `raisecom`, `raisecom-ros`, `ericsson-ipos`, `ericsson-tn`,
`ericsson-ml`, `ericsson-6600`). Licencia GPLv3: **nunca** se copia nada al producto (ADR-039).

## Datos de la red real: se revisan dentro, no se entregan
Regla del usuario (2026-12-08). **Ninguna muestra de la red del operador sale de ella, tampoco anonimizada:** walks,
capturas de paquetes o de traps, salidas de CLI, tablas de enrutamiento y MPLS (OSPF, LFIB, LDP, BGP, VRF), exportaciones
de Zabbix o PRTG, volcados del grafo, nombres de equipos y sitios, huellas SSH, mediciones, documentos internos y eventos.
Se revisan y prueban dentro de esa red. La VM de desarrollo y los revisores externos están fuera.

**Qué puede salir** (esta es la única lista; los demás documentos remiten a ella):
- modelo, versión de software y `sysObjectID` de los equipos;
- producto, edición y versión de los sistemas que se conectan (Neo4j, Zabbix o PRTG), sin direcciones ni nombres;
- las MIB del fabricante que se puedan compartir, y de una notificación los tipos de sus varbinds y los OID **tal como los
  define la MIB**: nunca el OID de instancia copiado de un trap, cuyo índice puede llevar una IP, una MAC o un nombre;
- nombres de etiquetas, relaciones y propiedades de un esquema, e índices, sin valores;
- características del servidor (SO, arquitectura, CPU, RAM, disco, Docker y Compose), versión y esquema de zt-nms y orden de
  magnitud de la escala;
- el resumen sin valores de la sección siguiente;
- la conclusión de una prueba («coincide» o «no coincide», y qué falló, sin citar datos), decisiones y requisitos, con
  ejemplos inventados.

**Riesgo aceptado (usuario, 2026-12-08):** aunque no llevan valores, los conteos, la forma de los índices, los nombres de un
esquema, los OID propietarios y la combinación de modelos y versiones pueden ayudar a reconocer la red a quien ya sepa algo
de ella.

**Servicios externos conectados al producto:** también sacan datos reales, sin que nadie entregue nada. El asistente con la
**API de Anthropic** (o un Ollama fuera de la red) le envía la pregunta y la evidencia; un servidor **ntfy** externo recibe
el conteo de alertas por severidad; y el **mapa** pide teselas a un servidor público desde el navegador. Con datos reales: modelo solo local o sin
modelo, ntfy propio o desactivado, y `ZTNMS_MAP_TILE_URL` vacío o con teselas propias.

Las pruebas del proyecto usan datos sintéticos con la misma forma. Donde otro documento pida «datos reales», «muestras» o
«capturas», se entiende así.

## Walks de equipos reales (solo dentro de la red del operador)
> **No compartir.** El walk y todo lo que sale de él, **también anonimizado**, se queda en la red del operador. El
> anonimizador deja pasar nombres de clientes y circuitos, vecinos, datos LLDP e IPv6, aunque termine en 0 (HANDOFF).
> Lo único pensado para salir es el **resumen sin valores** (`tools/summarize_walk.py`), y el operador lo lee antes.

Herramientas en `tools/` (prioridad Huawei ATN/CX, que no tienen grabación pública). `collect_walk.sh` solo necesita
net-snmp y bash; los `.py`, solo Python 3 estándar: todo corre en un servidor sin internet.

**Antes de recolectar: carpeta nueva y privada.** Las herramientas escriben por nombre de archivo; en una carpeta donde
otros pueden escribir, un enlace preparado podría desviar la salida. Trabajar siempre en una carpeta recién creada, que solo
tu usuario puede abrir, redirigir con `>` (no con `| tee`) y borrarla al terminar:
```bash
ZT="/ruta/a/zt-nms"
d="$(mktemp -d "$HOME/walk.XXXXXX")" && cd "$d" && echo "OK: $d"    # si no aparece OK, no siga
```

**Resumen sin valores** (para saber qué columnas del perfil Huawei trae un equipo):
```bash
"$ZT"/tools/collect_walk.sh --host 10.0.0.1 --out equipo --solo-huawei   # pide solo las 34 columnas Huawei
python3 "$ZT"/tools/summarize_walk.py equipo.walk > resumen.txt
```
Por cada columna: si responde, cuántas filas, tipo de dato y forma del índice. No lleva valores, textos, direcciones,
números de índice ni nombres de archivo; sí revela cantidades (módulos, alarmas, vecinos). Compartir solo el resumen de
una captura propia. **El resumen debe decir `Captura: completa.`**: si la recolección se interrumpió, falló al escribir o
`equipo.meta` no es de ese `equipo.walk`, dice `INCOMPLETA`; si terminó pero alguna consulta falló o no quedó registrada, dice `CON FALLOS`.
«Completa» no protege contra archivos editados a mano. En
los dos casos no sirve como resultado de las columnas marcadas (repetir la captura). `responde=no` se dice únicamente cuando `equipo.meta` registra una consulta correcta sin filas; tras
un error, un corte por tiempo o sin registro dice `desconocido`. **No demuestra que el descubrimiento funcione** (filtros,
escalas y umbrales dependen de los valores), no dice modelo ni versión del equipo y no sirve como grabación de pruebas.
Después, borrar `equipo.walk` y `equipo.meta`.

**1. Recolectar** (en un servidor de la red del operador; solo lectura, ramas acotadas):
```bash
"$ZT"/tools/collect_walk.sh --list                                   # ramas que recorre y por qué
"$ZT"/tools/collect_walk.sh --host 10.0.0.1 --out atn-sitio3         # v2c: pide la comunidad sin mostrarla
"$ZT"/tools/collect_walk.sh --host 10.0.0.1 --out pe1 -v 3 --user ops --level authPriv --auth SHA-256 --priv AES-128
```
- Recorre: system, IF-MIB (ifTable/ifXTable), ENTITY-MIB, ENTITY-SENSOR-MIB, LLDP-MIB, MPLS-LSR/TE/LDP,
  configuración de MPLS-L3VPN y PW-STD, OSPF (general, áreas, interfaces, vecinos), BGP4 (peers), las
  columnas que lee el perfil de siete tablas Huawei (estado de entidad, ópticas, ventiladores, fuentes, alarmas
  activas, vecinos BGP por familia y pseudowires), escalar de versión ROS de Raisecom. **No** recorre: árbol completo, tablas de rutas, `bgp4PathAttrTable`, LSDB de OSPF, tabla
  de rutas de VRF. `--extra <oid>` agrega ramas puntuales (se rechazan solo los prefijos de rutas conocidos: revise el OID antes).
- Cuidado con el equipo: GETBULK con `--max-repetitions 10`, timeout por consulta (`--timeout 5`), tiempo
  máximo por rama (`--branch-limit 300`, deja lo obtenido) y pausa entre ramas (`--pause 2`).
- Secretos: por variable de entorno (`ZTW_COMMUNITY`, `ZTW_AUTH_PASS`, `ZTW_PRIV_PASS`) o pregunta sin eco;
  van a un `snmp.conf` temporal (600) que se borra: nunca en la línea de comandos (`ps`) ni en la salida.
- Salida: `<out>.walk` (OIDs numéricos, textos en hex, sin pérdida) y `<out>.meta` (ramas, filas, tiempos y tipo de
  error: `timeout`, `authentication` o `rc=N`). El mensaje de net-snmp, que nombra el equipo, solo se muestra en
  una terminal (no va a un log redirigido). Ambos se crean de nuevo (se borran los de una corrida anterior con el mismo `--out`) y quedan legibles solo
  por tu usuario; si no se pueden proteger o escribir, la recolección se detiene. El `.snmprec`, la salida anonimizada, el
  mapa y el informe también quedan privados; el conversor no escribe nada en un archivo que no pueda proteger.

**2. Convertir y anonimizar** (en el mismo servidor o dentro de la red; el resultado tampoco sale):
```bash
python3 "$ZT"/tools/walk2snmprec.py atn-sitio3.walk > atn-sitio3.snmprec
mkdir -m 700 anon
python3 "$ZT"/tools/anonymize_walk.py atn-sitio3.snmprec --map mapping.json \
    -o anon/huawei-atn910-sitio3.snmprec
```
La comunidad o las claves a borrar se toman de `ZTW_COMMUNITY`, `ZTW_AUTH_PASS` y `ZTW_PRIV_PASS`; cargarlas sin dejarlas
en el historial: `read -rs ZTW_COMMUNITY; export ZTW_COMMUNITY`.
- En los campos y formatos que reconoce (el resto sale igual), reemplaza de forma **consistente** (el mismo `mapping.json` para todos los walks de la red): IPs (valores,
  texto, índices de BGP/OSPF/LLDP, identificadores LDP) por 198.18.0.0/15; sysName y nombres LLDP por
  `node-NNN`; sysContact; sysLocation por `location-NNN`; ifAlias, descripciones de puertos LLDP,
  entPhysicalAlias/AssetID y descripciones de VRF por `desc-NNN`; nombres de VRF (en índices) por `vrf-NNN`;
  números de serie por `SN-NNN`; MACs (conserva el OUI del fabricante); y cualquier valor que contenga uno de
  esos secretos. Opcional `--ifdescr` si las descripciones de interfaz son texto libre.
- Conserva lo necesario para identificar y descubrir: `sysObjectID`, `sysDescr` (modelo y versión), nombres de
  interfaz, contadores y estados. Así LLDP, BGP y OSPF siguen coincidiendo entre walks de distintos nodos.
- **Verificación de fugas, parcial:** termina con código 2 si reconoce en la salida un valor que había marcado como
  sensible (los de menos de tres caracteres no se buscan). **Código 0 no significa que no queden datos reales.**
- `mapping.json` y `<salida>.report.txt` contienen los valores reales. Ni ellos ni el `.snmprec` anonimizado se
  comparten. `.gitignore` excluye `*.walk`, `*.meta`,
  `mapping*.json` y `*.report.txt`.

**3. Agregar como prueba de regresión** (solo en una copia del proyecto **dentro de la red del operador**):
1. Copiar el `.snmprec` anonimizado a `lab/recordings/real/` (fuera de git por defecto).
2. No llevarlo a la VM de desarrollo ni a ningún revisor externo.
3. Declarar lo esperado en `lab/recordings/real/cases.yaml`:
   ```yaml
   - recording: huawei-atn910-sitio3.snmprec
     expect: {profile_id: huawei-vrp, family: atn, model: ATN 910C-B, os_version: "8.180"}
   ```
4. `make test` ejecuta esos casos (`tests/integration/test_real_walks.py`); sin walks reales el test aparece
   como *skipped* con el motivo. Si el walk valida una regla marcada `validated: false` (ATN, CX), se agrega
   también como caso `validation` del perfil y la familia pasa a `validated: true`.
5. Opcional: servirlo en snmpsim agregando una línea en `lab/snmpsim/nodes.conf` (`real/<archivo>`).

Las herramientas se prueban contra el laboratorio (`tests/integration/test_walk_pipeline.py`: recolectar →
convertir → anonimizar → el fingerprint sigue identificando el equipo, en v2c y v3).

## Qué valida y qué no
| Valida | No valida |
|---|---|
| Discovery, fingerprint, catálogo, poller, BD, alertas, traps, topología, UI | Bugs de firmware reales |
| Escala (prueba puntual ~500 nodos) | Índices raros, contadores que se reinician de forma inesperada |
| Fallas: interfaz caída, BGP caído, nodo sin respuesta, timeouts | Tablas lentas u OIDs declarados pero no implementados |

Un walk real solo se usa como regresión dentro de la red del operador (ver «Walks de equipos reales»).

## Uso rápido
```bash
make lab-up     # descarga grabaciones fijadas, construye imágenes, recrea contenedores y espera "healthy"
snmpwalk -v2c -c zt-huawei 172.31.10.11 system
snmpget -v3 -l authPriv -u ztv3-sha512-aes256 -a SHA-512 -A zt-lab-auth-512 -x AES-256 -X zt-lab-priv-256 \
        172.31.10.21 sysDescr.0
make lab-down   # elimina SOLO el proyecto compose zt-lab
```

Nodos v2c (`lab/snmpsim/nodes.conf`). La comunidad es **una por familia de vendor** (`zt-huawei`, `zt-huawei-sw` para el switch,
`zt-cisco`, `zt-raisecom`, `zt-ericsson`, `zt-generic`); cada IP sigue respondiendo solo a la comunidad de su entrada. Las
credenciales SNMP `lab-*` correspondientes y su asignación a los nodos se siembran en la BD de desarrollo con `make lab-seed`
(`NODES=1` crea además los nodos que falten); es una herramienta de laboratorio, no parte del producto:

| IP | Comunidad | Grabación | Equipo | sysObjectID |
|---|---|---|---|---|
| .11 | `zt-huawei` | `librenms/vrp_ne8000-m8` | Huawei NetEngine 8000 M8, VRP 8.200 | 2011.2.360.1.9 |
| .17 | `zt-huawei` | `librenms/vrp_ne` | Huawei NE40E/CX600 (tarjetas `CX68…`; `sysDescr` sin versión) | 2011.2.62.30 |
| .18 | `zt-huawei` | `librenms/vrp_ne05e` | Huawei NE05E-SQ (acceso, clase ATN), VRP 8.220 | 2011.2.297.14 |
| .19 | `zt-huawei-sw` | `librenms/vrp_5720` | Huawei switch S5720, VRP 5.170 | 2011.2.23.291 |
| .20 | `zt-huawei` | `librenms/vrp_ce12804-entity` | Huawei switch CE12800, VRP 8.150 | 2011.2.239.1 |
| .12 | `zt-cisco` | `librenms/iosxe_asr920` | Cisco ASR920, IOS-XE | 9.1.2102 |
| .14 | `zt-raisecom` | `librenms/raisecom-ros` | Raisecom RAX711 (ROS), con LLDP | 8886.23.191 |
| .15 | `zt-ericsson` | `librenms/ericsson-ipos_ssr8020` | Ericsson SSR 8020 (IPOS) | 193.218.1.17 |
| .16 | `zt-ericsson` | `librenms/ericsson-tn_tn` | Ericsson MINI-LINK TN | 193.81.1.1.3 |
| .23 | `zt-ericsson` | `synthetic/ericsson-minilink-ficticio` | **FICTICIO** (M11, ADR-044): MINI-LINK TN con valores **inventados**; agrega las tablas de modulación adaptativa (ACM) y capacidad que la grabación real del TN no trae (`lab/scripts/gen_ericsson_minilink_ficticio.py`). Prueba que el perfil lee esas tablas, no que un TN real responda así | 193.81.1.1.3 |
| .13 | `zt-generic` | `synthetic/generic-linux` | net-snmp Linux, contadores que avanzan | 8072.3.2.10 |
| .22 | `zt-huawei` | `synthetic/huawei-atn-sim` | **Sintético** (escrito para zt-nms): Huawei ATN 910C-B con todas las categorías del catálogo (interfaces, ópticas con umbrales, CPU/memoria, LLDP, BGP, OSPF, LDP, TE, PW, VRF) | 2011.2.999.1 |

(OIDs abreviados: prefijo `1.3.6.1.4.1.`.) No hay grabación pública de un ATN ni de un CX "puros": sus reglas de
fingerprint quedan marcadas "sin validar con grabación" hasta validarlas con un walk real dentro de la red del operador.

Nodo SNMPv3 (`zt-lab-snmpd-v3`, 172.31.10.21): net-snmp `snmpd` real que **solo habla v3** (contexto vacío, como
los equipos) y reenvía por proxy v2c los datos del nodo Raisecom ROS (.14), así tiene identidad y datos reales.
Usuarios (`lab/snmpd-v3/v3-users.conf`, datos de prueba, no secretos):

| Usuario | Nivel | Auth | Priv |
|---|---|---|---|
| `ztv3-noauth` | noAuthNoPriv | — | — |
| `ztv3-sha` | authNoPriv | SHA-1 | — |
| `ztv3-sha256-aes128` | authPriv | SHA-256 | AES-128 |
| `ztv3-sha384-aes192` | authPriv | SHA-384 | AES-192 (Blumenthal) |
| `ztv3-sha512-aes256` | authPriv | SHA-512 | AES-256 (Blumenthal) |
| `ztv3-sha-aes256` | authPriv | SHA-1 | AES-256 (Blumenthal) |

Variantes **Reeder ("-C")** de AES-192/256 (las que usan muchos Cisco): net-snmp no las implementa, así que se
prueban contra snmpsim con **contexto explícito** (= la comunidad): `ztv3-sha-aes256c` en .13 (contexto
`zt-generic`) y `ztv3-sha-aes192c` en .16 (contexto `zt-ericsson`), ambos con SHA-1.

La web de desarrollo (`zt-api`, en la red `zt-nms`) alcanza el laboratorio porque `make up` agrega
`docker-compose.labnet.yml` cuando existe la red `zt-lab-sim` (solo desarrollo). Benchmark: `make bench-snmp`
crea y borra un contenedor temporal `zt-lab-bench` con 50 nodos en .30–.79.

Para agregar un nodo v2c: una línea `<ip> <comunidad> <grabación>` en `nodes.conf` (IP en .2–.127, comunidad
única) y `make lab-up`.

## Capa 1 — snmpsim (identidad de vendor y volumen)
- Paquete `snmpsim` (lextudio) 1.2.2. Responde con datos de archivos `.snmprec` (`OID|tipo|valor`).
  Las versiones de la imagen salen de `uv.lock` (grupo `lab`, `make lab-requirements`, con hashes).
- Un nodo simulado = **una IP + una comunidad + un archivo `.snmprec` + un motor SNMP propio** de snmpsim
  (`--v3-engine-id auto --data-dir … --agent-udpv4-endpoint …` por nodo). Así cada IP responde solo a su
  comunidad: la limitación de M0 (cualquier IP respondía a cualquier comunidad) quedó resuelta en M2.
- Contenedor `zt-lab-snmpsim` en la red Docker `zt-lab-sim` (172.31.10.0/24), una IP por nodo simulado.
  Docker asigna IPs dinámicas solo en .128–.255; .2–.127 quedan para nodos simulados.
- Detalles verificados en M0:
  - snmpsim abre sus sockets antes de poder responder (las primeras consultas tardan ~20 s), por eso
    el healthcheck hace un `GET sysObjectID.0` real a cada nodo.
  - Al recrear el contenedor cambia su MAC; el entrypoint envía ARP gratuito por cada IP secundaria
    para que el host no siga usando la MAC vieja (sin esto las primeras consultas se pierden).
  - `make lab-up` siempre recrea el contenedor y el índice de snmpsim se reconstruye en cada arranque,
    para que un cambio en `nodes.conf` o en una grabación no quede oculto por la caché.
  - snmpsim 1.2.2 importa `pysmi` sin declararlo como dependencia; se agregó al grupo `lab`.
- Detalles verificados en M2:
  - pysnmp necesita `cryptography` para AES pero no la declara (error "Ciphering services not available");
    se agregó al grupo `lab`.
  - snmpsim autentica v3 pero descarta peticiones con **contexto vacío** → el nodo v3 usa net-snmp.
  - Las variantes Reeder y Blumenthal de AES-192/256 solo difieren con hash corto (SHA-1, y SHA-224 para
    AES-256): con SHA-256/384/512 la clave ya alcanza y ambas funcionan. Por eso los usuarios de prueba de
    variantes usan SHA-1.
- Contadores que avanzan: usar los módulos de variación de snmpsim (`numeric`) para `ifHCInOctets` etc.
- Fuentes de grabaciones:
  - `lab/recordings/librenms/`: subconjunto de `tests/snmpsim/*.snmprec` de LibreNMS (walks reales).
    Licencia GPL → **solo datos de prueba del laboratorio**, no se empaquetan en el producto.
    Descargar con `lab/scripts/fetch_librenms_recordings.sh` (`make lab-fetch`): commit de LibreNMS
    fijado y sha256 por archivo. Verificado en M0 (commit `b05a925`, 2026-11-11): hay Huawei VRP
    (`vrp_ne8000-m8`, `vrp_ne`, `vrp_ne05e`, …), Cisco IOS/IOS-XE/IOS-XR (`iosxr_asr9001`,
    `iosxr_ncs540`, …), **Raisecom** (`raisecom-ros`, `raisecom`) y **Ericsson** (`ericsson-ipos_ssr8020`,
    `ericsson-tn_tn`, `ericsson-ml`, `ericsson-6600_6600`). Ojo: algunas grabaciones cubren solo
    una parte (p. ej. `vrp_ne8000` trae solo BGP, sin interfaces); revisar antes de usarlas.
  - `lab/recordings/synthetic/`: generados por `lab/generator/` a partir de perfiles YAML de modelo
    (interfaces, CPU, memoria, temperatura, DOM, MPLS/BGP) con valores coherentes.
  - `lab/recordings/real/`: solo en una copia dentro de la red del operador (walks reales, aunque estén anonimizados).
- Objetivo inicial: 30–50 nodos (mezcla de los cuatro vendors + genéricos).

## SNMPv3 en el laboratorio (desde M2)
Nodo `zt-lab-snmpd-v3` (ver "Uso rápido"): `debian:trixie-slim` + net-snmp 5.9.4. Solo inicializa los módulos
del framework SNMP (USM, VACM, engine) y `proxy`; las MIB de datos vienen del nodo snmpsim por proxy en `.1.0`
y `.1.3` (incluye LLDP-MIB). Diferencia esperada con el walk directo: solo el grupo `snmpEngine`, que es el del
agente real. No acepta v1/v2c. Variante de AES que usa **Huawei VRP: sin confirmar** (se verificará con un
equipo real; el perfil de credencial permite elegir la variante).

## Capa 2 — containerlab + FRRouting (red viva)
- Topología `lab/topologies/core.clab.yml`, nombre de lab `zt-lab`, red de gestión propia
  `zt-lab-mgmt` 172.31.0.0/24 (no usar la red por defecto de containerlab).
- Imagen propia `zt-lab/frr-snmp`: FRRouting + net-snmp `snmpd` (AgentX) + `lldpd`.
  FRR exporta por AgentX sus MIBs (BGP4, OSPF, LDP…); `snmpd` aporta IF-MIB/sistema; `lldpd` aporta
  **LLDP-MIB vía AgentX** (`lldpd -x`), así los vecinos LLDP del laboratorio son reales y coherentes.
- Los routers `zt-lab` exponen además una **CLI de prueba por SSH y por Telnet** (usuario de solo lectura)
  para probar el adaptador CLI (M5). Es el único destino SSH/Telnet permitido durante el desarrollo.
  Verificar qué MIBs exporta realmente la versión de FRR elegida y documentarlo aquí.
- Topología base: 8–10 routers (2 P, 4 PE, 2–4 CE/agregación) con OSPF + LDP/MPLS + iBGP con RR.
- Escenarios scriptados (`lab/scenarios/`): bajar un enlace, caer sesión BGP, reiniciar un router,
  saturar una interfaz (iperf3), aislar un sitio.
- Cada router envía traps a la IP del `zt-trapd` del laboratorio (puerto 1162).

## Topología LLDP en el laboratorio (M5)
- **snmpsim:** grabaciones con tablas LLDP coherentes entre vecinos (si A ve a B por el puerto X, B ve a A
  por el puerto correspondiente), generadas por `lab/generator/` a partir de una topología YAML. Incluye
  casos de prueba: vecino desconocido (→ sugerencia de alta) y discrepancia entre fuentes (→ revisión).
- **containerlab + FRR + lldpd:** LLDP real entre contenedores.
- **CLI:** los parsers se prueban con salidas sintéticas con la forma de las del equipo, guardadas como fixtures en
  `tests/fixtures/cli/<familia>/` (las salidas reales no se entregan) (p. ej. `display lldp neighbor` de VRP, `show lldp neighbors detail` de IOS-XE).
- **Traps:** el generador incluye `lldpRemTablesChange` para probar la recolección anticipada.

## Capa 3 — generador de traps
- `lab/traps/trapgen.py` (pysnmp de bajo nivel, M7): `linkDown`, `linkUp`, `coldStart`, informs y **ráfagas** (`burst --count 1000 --seconds 10`).
  Solo envía a `127.0.0.0/8` y a las redes `zt-lab`: rechaza cualquier otro destino.
- Casos negativos: comunidad inválida y origen desconocido (quedan como evento «rechazado», nunca como alerta).
- Los tests de `zt-trapd` envían desde `127.0.0.1` a un socket real y miden la pérdida (≥ 99 % de 1.000 traps en 10 s; sin pausas, 2.000 de 2.000
  en este equipo con `rmem_max` de 25 MB).

## Opcional — imágenes de vendor reales
Cisco Catalyst 8000v / XRd / CML requieren licencia o registro. Fuera del alcance inicial.

## Recursos estimados en `servidor-lab`
| Componente | RAM |
|---|---|
| snmpsim (50 nodos) | < 1 GB |
| containerlab 10 routers FRR | 1,5–2 GB |
| Stack zt-nms (BD + app) | 5–8 GB |

## Reglas
- Todo recurso del laboratorio lleva prefijo `zt-lab`. `make lab-down` borra SOLO esos recursos.
- El laboratorio nunca apunta a redes reales.

## Base de conocimiento (M3) en desarrollo

**Herramientas de la VM** (instaladas con apt para que `make test` cubra lo mismo que la imagen):
`tesseract-ocr`, `tesseract-ocr-eng`, `tesseract-ocr-spa` (OCR) y `p7zip-full` (solo para evaluar `.chm` a
mano; la imagen usa el paquete `7zip` de Debian). Sin Tesseract los tests de OCR se saltan con el motivo.

**MIBs de la referencia LibreNMS** (MIBs de fabricantes/IETF, no código de LibreNMS; CLAUDE.md): cuando existe
`lab/reference/librenms/mibs`, `make up` agrega `docker-compose.mibref.yml`, que la ofrece como carpeta de
importación `librenms-reference/` en *MIBs → Importar MIBs → Desde una carpeta del servidor*. Prioridad para
la instancia de desarrollo: `huawei`, luego estándar, `cisco`, `raisecom`, `ericsson`; `LLDP-MIB` está en la
raíz de la referencia (súbalo como archivo). Nunca van a git ni al bundle. `tests/integration/test_mib_roundtrip.py`
las importa en la BD de pruebas (si existen) y reporta la cobertura por vendor.

**MIBs estándar incluidas:** `mibs/ietf/MODULES` lista los módulos; `scripts/fetch_ietf_mibs.sh` los descarga
del espejo de pysnmp (nunca de LibreNMS) y regenera `SHA256SUMS`. Revise el diff antes de commitear: un módulo
que no compila hace fallar el build de la imagen.

**Manuales de muestra** (`lab/samples-docs/`, fuera de git y del bundle): manuales oficiales Huawei del
usuario, usados solo para evaluar formatos y rendimiento (ADR-028). Los tests versionados generan sus propios
documentos (`tests/docgen.py`: PDF con texto, PDF "escaneado", `.docx`, `.odt`, HTML) y un `.chm` sintético.

## Nodo sintético para discovery y catálogo (M4)
Las grabaciones públicas casi no traen MPLS ni LLDP coherente. `lab/scripts/gen_huawei_atn_sim.py` (solo Python
estándar) genera `lab/recordings/synthetic/huawei-atn-sim.snmprec`: un ATN **inventado** (direcciones 198.18.0.0/15,
sin datos reales) que expone cada categoría del catálogo. `--variant rediscovery` produce el mismo equipo tras un
cambio (una interfaz menos, una nueva y el `Eth-Trunk1` renumerado) para probar el re-discovery sin red. No sirve
para validar la familia ATN (`validated: false` hasta validarla con un walk real dentro de la red del operador).

### zt-lab-cli: LLDP (M5/E6, ADR-033)
Los tres equipos simulados se ven entre sí (si A ve a B, B ve a A) y `zt-atn-sim` tiene además un vecino desconocido:

| Equipo | Interfaz local | Vecino | Interfaz del vecino |
|---|---|---|---|
| zt-atn-sim (VRP, .101) | GE0/0/1 | zt-xr-sim | GigabitEthernet0/0/0/1 |
| zt-atn-sim | GE0/0/2 | zt-xe-sim | GigabitEthernet0/0/1 |
| zt-atn-sim | GE0/0/3 | zt-ext-sim (no está en zt-nms, .250) | Ethernet1/1 |
| zt-xr-sim (IOS XR, .102) | Gi0/0/0/2 | zt-xe-sim | Gi0/0/2 |

Comandos: `display lldp neighbor` (también `… detail` y `… brief`) en VRP; `show lldp neighbors detail` en IOS XR / XE.
Salidas en `lab/cli-sim/outputs/<persona>/`; el contenedor las lee al vuelo (no hace falta reconstruirlo).

## Potencias ópticas sintéticas y validador (M8 / L3–L4)

- **Overlays sintéticos** (`lab/recordings/overlays/<ip>.snmprec`, versionados porque todo en ellos es inventado): el arranque del snmpsim
  los fusiona sobre la grabación del nodo (`lab/snmpsim/merge_overlay.py`, ordena por OID). `.11` (NE8000): potencias Rx/Tx de los 9
  transceptores entre -3,5 y -14,2 dBm, y **un enlace débil a propósito (`GigabitEthernet0/8/7`, Rx -25,5 dBm, por debajo del límite de
  alarma del propio transceptor)**. `.12` (ASR920): 4 sensores `CISCO-ENTITY-SENSOR-MIB` tipo dBm (uno débil, -25,4 dBm); es la primera
  vez que `cisco_sensor_optics` se confirma con una grabación (los sensores salen como `optic.power`, sin dirección Rx/Tx: el validador
  hoy solo evalúa `optic.rx_power`/`optic.tx_power`, es decir, ópticas Huawei).
- **Ericsson:** `.15` (SSR 8020) sí trae DOM de transceptores (ERICSSON-ROUTER-OPTICAL-TRANSCEIVER-MIB) y `.16` (MINI-LINK TN) trae radio (XF-RADIOLINK: potencia Tx/Rx, estado, ES/SES) pero no modulación adaptativa ni capacidad: eso solo está en el nodo ficticio `.23`. (Corrige lo que decía este párrafo hasta M10.)
- **Enlaces con óptica en ambos extremos:** los nodos SNMP no tienen CLI, así que `make lab-seed LINKS=1` inserta filas LLDP de laboratorio
  (`raw.lab_fixture`) entre `.11` y `.22` (ATN sintético); ver `lab/scripts/seed_lab.py`. Verificación en vivo del validador: ambos extremos
  muestran Rx/Tx numéricos y el enlace débil sale DOWN.
- Flujo completo en el stack de desarrollo: `make lab-seed NODES=1 ONLY=172.31.10.22 REDISCOVER=1 LINKS=1`.

## Neo4j de laboratorio con grafo FICTICIO (M12, ADR-045)

`zt-lab-neo4j` es un servidor **Neo4j Community 2026.07** (`neo4j:2026.07-community`, la imagen que coincide con la versión del
grafo real; sin APOC) en la red del lab (`172.31.10.30`) y con los puertos publicados **solo en `127.0.0.1`**: Bolt `7687`, HTTP `7474`.
Usuario `neo4j`, contraseña `zt-lab-neo4j-pw` (la del contenedor del lab: no protege nada real). Volumen `zt-lab-neo4j-data`.
Se levanta con el resto del lab (`make lab-up`) o solo con `docker compose -p zt-lab -f lab/docker-compose.lab.yml up -d zt-lab-neo4j`.

**Todos los datos son ficticios.** El grafo lo escribe `lab/scripts/seed_neo4j.py` (`make lab-seed-neo4j`): 15 lugares (`ZL001`…`ZL015`,
«Lugar ficticio N»), 43 hosts, 40 puertos, 16 radios, 16 `TOPOLOGY_LINK`, 3 `RadioLink` directos, 5 servicios y 4 VLAN, todo inventado.
Reproduce la **estructura** y los **valores observados** del grafo externo (etiquetas, relaciones, `tech`, `tipo_equipo`, `link_types`,
`route_roles`, `port_type`, `lag_class`, nulos y cadenas vacías), no datos de la red real. Cada nodo lleva `ficticio = true`. Las **coordenadas son inventadas pero repartidas** en una geografía plausible del centro de Chile (Santiago, la costa hasta Valparaíso y el sur), con saltos de microondas de ~15–30 km, para que el mapa no muestre una línea recta; no son sitios reales.

| Qué trae | Dónde |
|---|---|
| Cadena de microondas **Huawei** (RTN, `MMOO`): Slot + Port + Radio, unida por `TOPOLOGY_LINK` | `ZL005`–`ZL008` |
| Cadena **Ericsson** (MINI-LINK): Slot + Port + Radio; enlace de **doble banda** `MMOO` + `MMOO_BE` entre los mismos sitios | `ZL009`–`ZL011` (doble banda: `ZL010`↔`ZL011`) |
| Cadena **Aviat**: sin Slot ni `TOPOLOGY_LINK`; `RadioLink` directo entre hosts, `CONNECTED_BY_ALIAS` y `HAS_SERVICE` | `ZL012`–`ZL014` |
| Routers/agregadores FO (`AGG_DEVICE`): `ATN`, `R6K`, `PE-RAN`; `Baseband`, `Radio P`, `RAN P` sin `AGG_DEVICE` | `ZL001`–`ZL004` y los sitios de microondas |
| Enlaces lógicos `SERVICE_VLAN` y `SERVICE_VLAN_L1_TN` además de los físicos (`RADIO`, `FO`) | entre `ZL001`/`ZL004`, `ZL002`/`ZL003`, `ZL005`/`ZL008` |
| 5 servicios (`svc-001`…`svc-005`) con ruta por `CARRIES_SERVICE`, con `logical_path` y `dual_band_extension` | repartidos por las tres cadenas |
| Hosts con marca, modelo o `tech` nulos o vacíos; `lag_class` con mayúsculas mezcladas (`master`, `Master`, `SLAVE`, `MAIN`…) | `ZL015` y los puertos |

**Cruce con zt-nms:** algunos hosts usan IP de nodos del lab de zt-nms (`172.31.10.11`, `.15`, `.16`, `.22`, `.23`, `.17`) y los nemónicos
`ZL001`… sirven para dar de alta POPs de prueba y ver el cruce POP ↔ Lugar y nodo ↔ Host.

**Solo lectura:** el script de siembra es el **único** código del repositorio que escribe en Neo4j, solo acepta destinos del lab
(`127.0.0.1`, `localhost`, `zt-lab-neo4j`, `172.31.10.30`), solo toca nodos con `ficticio = true` (se puede re-ejecutar) y se niega a
correr si la base tiene nodos que no son ficticios. zt-nms lee con sesiones `READ` y `execute_read`, y su cliente rechaza antes de la red
cualquier sentencia que no sea de lectura.


## Servidor de consolas simulado (`zt-lab-console`, ADR-094)

Contenedor `zt-lab-console` (172.31.10.120, misma imagen que `zt-lab-cli`, entrada `fake_console.py`): **un puerto TCP por línea serie**, definidos en
`lab/cli-sim/console-lines.conf`; 7001 (SSH) → `C1-24-XXX` (Huawei), 7002 (Telnet crudo) → `C2-07-YYY` (Cisco XE), 7003 (SSH) cableado al equipo equivocado
(`C2-07-YYY`). Los equipos de `console-devices.conf` **solo existen tras su línea** (nada responde SNMP ni SSH en 172.31.10.104-106), y nacen *sin sesión*:
callan hasta que alguien pulsa Enter y luego piden usuario y contraseña. SSH al servidor: `ztconsole` / `zt-lab-console-pass` (fixture). La clave SSH del servidor
se conserva en el volumen `zt-lab-console-keys`. Su CLI es la de `fake_device` (mismas salidas sintéticas y mismo registro de rechazos en
`/var/log/zt-lab-cli/forbidden.log`; `console.log` anota «wake» y «logout» de cada línea: una línea equivocada muestra «wake» sin «logout»).

Etapa 1 (ADR-095): líneas 2001 (C1-24-XXX), 2002 (C4-11-WWW), 2003 (C5-30-VVV) y 2004 (cableada a C5-30-VVV: línea equivocada). `console.log` anota además `login` (credenciales
recibidas) y `cmd` (cada línea que llega al equipo). `console-mgmt.conf`: el equipo C4-11-WWW responde SSH/Telnet en 172.31.10.121, que **no responde ping** (el contenedor ignora el eco ICMP:
`sysctls: net.ipv4.icmp_echo_ignore_all`) **ni SNMP**: «el ping falla y SSH funciona».

    docker compose -p zt-lab -f lab/docker-compose.lab.yml up -d --build zt-lab-console
    uv run python lab/scripts/seed_lab_console.py      # servidores, 3 nodos y huellas en la base de DESARROLLO
    scripts/test_browser_console.sh                    # Chromium, 1440 y 390 px (ADR-094)
    scripts/test_diagnosis_isolated.sh                 # entorno aislado, solo un worker, ~4 min (ADR-095)
    scripts/test_browser_diagnosis.sh                  # Chromium sobre desarrollo: ficha, alarma y chat (ADR-095)

## Claves SSH del simulador CLI (`zt-lab-cli`)

`zt-lab-cli` genera una clave de host **nueva en cada arranque**. Como zt-nms exige una clave verificada antes de enviar credenciales (ADR-050), los tests registran la clave del
simulador como verificada (`tests/integration/cli_lab.py::trust_lab_key`, vía de confianza del laboratorio: se lee del contenedor recién levantado). Si reinicia el simulador a mano,
la clave anterior queda como «cambiada» y el CLI de esos nodos se bloquea hasta que se apruebe la nueva (o se vuelvan a crear los nodos de prueba).


## Laboratorio interconectado (`zt-lab-topo`, ADR-069)
Ocho nodos **ficticios** que contestan **SNMP v2c**. Los seis con persona CLI contestan además **SSH y Telnet en la misma IP** (172.31.10.110-117, un solo contenedor `zt-lab-topo`, 172.31.10.119):
PE-RAN (Huawei), R6K (Ericsson), ATN y ACSR (Huawei acceso), transporte (Raisecom y un MINI-LINK) y **un nodo aislado**. La topología se define en
`lab/topo/topology.yaml` y `lab/scripts/gen_lab_topology.py` genera todo lo demás (`lab/topo/generated/`, `lab/import/`); la topología esperada, con su diagrama, está en
**`lab/topo/generated/TOPOLOGY.md`**.

- **Familias:** las que tienen la grabación real de un equipo de esa familia (PE-RAN Huawei NE8000 y VRP, Raisecom RAX711) y las que son **simulación genérica o ficticia pendientes de datos reales**
  (R6K con un SSR 8020, ATN sintético, ACSR que reutiliza el ATN, MINI-LINK ficticio): la lista sale marcada en `TOPOLOGY.md` y en `topology.yaml` (`sim: generic|ficticio`).
- **Vecinos LLDP por CLI** (ADR-033): cada equipo con CLI (`huawei_vrp`, `raisecom_ros`) muestra sus vecinos en `display lldp neighbor` / `show lldp remote detail`, **generados desde la topología**
  con el nombre, el identificador de chasis (MAC ficticia), los puertos local y remoto y la IP de gestión del vecino. Un extremo solo ve a su vecino si tiene LLDP y el enlace está arriba: los enlaces
  L1–L4 y L6 son **recíprocos**, L5 (PE → R6K) y L7 (Raisecom → MINI-LINK) solo se ven desde un lado (Ericsson no tiene parser LLDP). Los puertos son interfaces que existen en la grabación del nodo
  (el generador lo comprueba).
- **Caída y recuperación de un enlace:** `uv run python lab/scripts/lab_link.py down L2` (`up L2`, `status`). Cambia **los dos extremos**: el `ifOperStatus` SNMP de ambos puertos (variación `subprocess`
  de snmpsim) y el vecino LLDP de cada lado. zt-nms ve el vecino perdido tras dos recolecciones (se conserva como «perdido») y el estado del enlace cuando el poller lee los puertos (≤ 5 min).
- **Claves SSH:** cada equipo tiene su propia clave ed25519, **persistente** (volumen `zt-lab-topo-keys`), así sus huellas no cambian al reiniciar. `lab/scripts/seed_lab_topo.py` las copia a
  `lab/import/lab-topologia-huellas-ssh.csv` (no se versiona) para importarlas por el procedimiento existente: **CLI › Identidad SSH › Importar** (origen «inventario», con la declaración).
- **Archivos para importar desde la web:** `lab/import/lab-topologia.xlsx` y `lab/import/lab-topologia.csv` (columnas de la plantilla de «Importar nodos»; se reconocen sin asignar a mano).
  **Antes de importar deben existir** las credenciales guardadas SNMP `lab-huawei`, `lab-ericsson`, `lab-raisecom` y la CLI `lab-cli` (`uv run python lab/scripts/seed_lab_topo.py` las crea).
  Comunidades y clave CLI son fixtures del laboratorio (`lab/snmpsim/nodes.conf`, `lab/cli-sim/devices.conf`).
- **Levantarlo:** `make lab-up` (o `docker compose -p zt-lab -f lab/docker-compose.lab.yml up -d --build zt-lab-topo`). Regenerar: `uv run python lab/scripts/gen_lab_topology.py` (`--check` verifica que no haya diferencias).
- **Pruebas:** `tests/unit/test_lab_topology_files.py`, `tests/integration/test_lab_topology.py` y `scripts/test_browser_topo.sh` (Chromium: importar → columnas → confirmar → SNMP → huellas SSH → LLDP → elegir monitoreo → muestras → topología; enlace caído y recuperado).


### Recorrido manual en la instancia persistente

1. En el servidor de desarrollo, ejecute `bash lab/scripts/operator_demo.sh up`
   con `zt-lab-topo` activo. Abra <http://127.0.0.1:8496/>. Desde su equipo,
   use un túnel SSH (`ssh -N -L 8496:127.0.0.1:8496 <servidor-dev>`).
   El usuario inicial es `lab-operador`. La contraseña temporal está en
   `lab/.env.operator-demo-login` en el servidor y se cambia al entrar.
2. En **Inventario → Agregar nodo**, use `172.31.10.110`, sitio `TXL01`,
   nombre `PE-RAN-LAB1`, SNMP `lab-huawei` y SSH `lab-cli`. En acceso CLI
   lea y acepte la identidad del simulador para continuar. Para Telnet,
   se puede usar `172.31.10.113`, sitio `TXL03`, nombre
   `CSG-ATN-LAB-TXL03`, los mismos perfiles y puerto 23.
3. Descargue [Excel](http://127.0.0.1:8496/static/lab/lab-topologia.xlsx)
   o [CSV](http://127.0.0.1:8496/static/lab/lab-topologia.csv). En
   **Inventario → Importar nodos**, revise la vista previa y elija
   **Importar y descubrir**. Las IP incorporadas a mano deberían figurar
   como existentes. Repita con el otro formato para comprobar que no se
   creen nodos duplicados. Para modificar un dato de inventario, use
   **Actualizar nodos existentes** y revise el valor actual y el propuesto.
4. Acepte las identidades pendientes en **CLI → Identidad SSH** y abra
   **Topología → Vecinos LLDP**. Compare los puertos y direcciones con
   el [plan generado](../lab/topo/generated/TOPOLOGY.md). En el grafo
   active **Mostrar aislados** para ver `TXL06`. En el detalle de L2,
   **Buscar otro camino LLDP** debe mostrar el desvío por PE-RAN-LAB2
   con L1 y L3 cuando los tres enlaces están activos.
5. En el lote, abra **Elegir qué monitorear**, seleccione interfaces UP
   y revise exclusiones por descripción. Use **Verificar el resultado**
   para comprobar la primera muestra. Permita hasta un intervalo de sondeo.

La instancia conserva sus datos entre ejecuciones. La corrida M13 dejó
los tres nodos del triángulo L1/L2/L3 en la demo. Los archivos de carga
conservan el plan completo de ocho IP.
Use solo IP de los simuladores de esta guía. La instancia tiene su propio
PostgreSQL y volumen y comparte `zt-lab-sim` con los demás recorridos.
Para ensayar L2, coordine una ventana exclusiva para el simulador y
restaure el enlace al terminar. El lanzador nunca cambia su estado.
No use el puerto 8480 para cargar datos de este ejercicio.

| Escenario | Esperado | Evidencia | Pendiente |
|---|---|---|---|
| M1/M6 · Alta, SNMP y acceso CLI | Alta manual, perfil guardado o nuevo, clave SSH pendiente, rechazo con perfil incorrecto | Chromium anterior, [alta manual](HANDOFF.md#alta-manual-con-acceso-sshtelnet) y [matriz NOC](HANDOFF.md#bloque-visual-noc-y-recorrido-integrado) | Para SNMP silencioso, usar `172.31.10.118` o un perfil v2c con comunidad incorrecta. Para identidad cambiada, usar el escenario aislado `ssh`. |
| M8 · Importación y actualización | Repetir Excel/CSV por IP sin duplicar. Actualizar solo los campos seleccionados y conservar identidad. | Matriz NOC y ADR-073 | Ejecutar el recorrido manual en el nuevo puerto. |
| M3/M10 · Discovery y selección | Completo, parcial, fallido y primera muestra posterior a activación. Reintento sin nuevos ítems. | Recorridos anteriores `diagnostics`, `workflow` y topología | El parcial reproducible usa el límite de 12 PDUs en la base temporal del verificador. |
| M4/M5/M7 · Grafo, alertas y recuperación | 7 enlaces, 5 recíprocos y 2 unilaterales, 1 nodo aislado. L2 DOWN/UP actualiza muestras, alertas y vecinos sin duplicarlos. | Recorrido L2 anterior, con muestras y alertas del simulador | Ensayar solo con el simulador reservado. Registrar aparte un trap UDP de equipo real. |
| M13 · Camino alternativo LLDP | Con L2 disponible, perdido y recuperado, mostrar L1 + L3 y conservar los IDs LLDP. | Chromium en la demo, puerto 8496. Detalle LLDP y SNMP en vivo de ambos extremos. | La continuidad de un servicio requiere pruebas de tráfico y evidencia MPLS y de transporte. |
| M11/M12 · Transporte | Evidencia RF por puerto y camino Neo4j con mapa de esquema | 35 pruebas dirigidas sobre `9aa5ee1`, grafo y casos RF ficticios | Walks RF (examinados solo dentro de la red del operador, no se entregan) y esquema y caminos del grafo real. |

### Demostración operativa aislada

- [Excel](../lab/import/lab-topologia.xlsx) y [CSV](../lab/import/lab-topologia.csv)
  son el mismo plan. La comprobación del generador compara también las filas
  del Excel. [Nodos, puertos y dirección LLDP](../lab/topo/generated/TOPOLOGY.md).
- `bash scripts/test_browser_noc.sh /tmp/zt-noc-evidence` usa el PostgreSQL
  local con una base exclusiva temporal, y API, worker y poller propios.
  Requiere el laboratorio activo, Playwright 1.49 y el puerto 8494 libre.
  Use `ZTNMS_NOC_BASELINE=fbd6513` para capturar las mismas vistas de
  la revisión anterior. `ZTNMS_NOC_SCENARIOS=workflow` ejecuta SNMP,
  Telnet, credenciales y filtros. `diagnostics` ejecuta interrupción
  HTMX, discovery parcial/fallido y OID. `ssh` ejecuta identidad y
  asignación masiva. `sites` ejecuta mapeo, nomenclatura y corrección.
  Cada invocación crea su propia base desechable.
- L2 acopla dos fenómenos: cambia el estado SNMP de ambos puertos y
  retira los anuncios CLI de ambos extremos. La muestra de interfaz y
  la pérdida LLDP se verifican por separado. El script conserva y restaura
  los estados del laboratorio. Ejecutarlo de forma exclusiva respecto de
  otras pruebas que modifiquen esos enlaces. La prueba acorta a 30 s
  el intervalo de los dos ítems de L2 dentro de su propia base para
  observar la apertura y cierre de las alertas a partir de muestras.
- El SNMPv3 usa `zt-lab-snmpd-v3` en `172.31.10.21`, que autentica con
  net-snmp y reenvía consultas al Raisecom simulado. El destino
  `172.31.10.118` permanece sin agente para probar ausencia de respuesta.
  El usuario v3 del ejercicio se define en `lab/snmpd-v3/v3-users.conf`.
- Los puertos del plan tienen alias sintéticos coherentes y su estado depende
  del enlace. El generador limpia alias de puertos ajenos al plan para evitar
  inferencias de sitios de las grabaciones. Los puertos del plan sirven como
  casos de inclusión o exclusión por texto de descripción.
## M17 · Traps de loop L2 en laboratorio

La verificación automática usa PostgreSQL de pruebas y un receptor UDP
vinculado a loopback en un puerto efímero. No necesita un simulador de
tráfico L2, el grafo externo ni equipos.

```bash
.venv/bin/pytest -q tests/unit/test_loop_signals.py tests/unit/test_trap_decode.py
.venv/bin/pytest -q tests/integration/test_trapd.py -k loop
```

Para enviar los mismos fixtures manualmente, prepara un receptor de
laboratorio con una base desechable, módulo `alerting` activo, nodo `127.0.0.1` asociado a un
sitio y credencial SNMP v2c de prueba habilitada para traps. Los ejemplos
suponen receptor en UDP loopback 21162 y community de fixture
`zt-trap-lab`. Configura el receptor al iniciarlo con las variables
siguientes, con la base de laboratorio ya preparada y migrada.

```bash
export ZTNMS_TRAP_BIND=127.0.0.1 ZTNMS_TRAP_PORT=21162 ZTNMS_ROLE=trapd
export ZTNMS_DB_NAME=ztnms_test_m17_manual
export ZTNMS_LOOP_TRAP_PROFILES="$(cat lab/traps/loop_profiles.json)"
.venv/bin/ztnms run
```

En otra consola, con ese receptor de laboratorio en ejecución:

```bash
.venv/bin/python -m lab.traps.loopgen --port 21162 isolated
.venv/bin/python -m lab.traps.loopgen --port 21162 correlated
.venv/bin/python -m lab.traps.loopgen --port 21162 recovery
```

También existen `partial`, `unknown` y `flood`. Para comprobar el
descarte del fixture de flood, inicia el receptor con
`ZTNMS_TRAP_INGRESS_PER_SOURCE_MIN=60`. El emisor solo acepta IPv4
loopback. Los OID de `loop_profiles.json` pertenecen al escenario
sintético. El producto solo interpreta esos OID si se configura ese
mapeo. La vista está en **Alertas → Loops L2**. El detalle enlaza a
los traps originales mientras estén en la retención.

Los límites de entrada incluyen orígenes confiables y se aplican antes
de decodificar. El máximo por datagrama es 16 KiB. El registro conserva
un resumen del descarte por tasa. La
recuperación requiere 120 s de observación tras un trap explícito, o
dos períodos de 120 s para silencio. Si el receptor pierde tráfico o
arranca durante la espera, queda evidencia insuficiente para afirmar
recuperación por silencio. Una recaída respaldada por nuevas señales
en los 300 s siguientes al cierre automático reabre el incidente.
Reconocimiento y cierre manual se auditan con los permisos de Alertas.

Para validar posteriormente en la red, Operación captura un incidente
identificado, su recuperación y un período de broadcast normal, y los
revisa **dentro de su red; las capturas no se entregan**. Allí se
contrasta la MIB y sus unidades, se registra `kind`, `port`,
`other_port`, `vlan` y `mac` por OID exacto cuando apliquen y se compara
la apertura, evidencia y recuperación contra el incidente de referencia.
Fuera solo van el modelo y versión, los OID de definición (no los de instancia) y tipos de varbind de la
notificación y la conclusión; la regresión usa traps sintéticos.
