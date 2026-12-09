# Primer sitio de la POC: preparación del tuning

Preparado el 2026-11-28. **Nada de esto se ha ejecutado en un servidor ni contra equipos reales: la instalación y el acceso a equipos
esperan la autorización del usuario.** La certificación de `v0.18.0` está cerrada (`HANDOFF.md`). Los datos reales (IP, nombres,
communities, capturas, MIB del fabricante) **no entran a git**.

**Todo lo que esta guía pide (nombres, IP, salidas de comandos, consultas, logs, capturas y resultados con valores) se anota y revisa
dentro de la red del operador; no se envía fuera.** Solo puede salir lo que enumera `LAB.md`, «Datos de la red real».

## 1. Qué consta y qué falta

| Dato | En los registros | Qué se necesita |
|---|---|---|
| Servidor de la POC | **No consta ninguno** (ni nombre, ni IP, ni sistema). `CLAUDE.md` fija que esta VM es solo desarrollo y que el producto se instala en otro servidor | Nombre o IP de gestión, y quién lo administra |
| Versión instalada | **No consta** ninguna instalación del producto fuera de esta VM (aquí no existen `/opt/zt-nms` ni `/srv/zt-nms`) | `/opt/zt-nms/VERSION` y `/health/ready`, o «no hay nada instalado» |
| Esquema de base de datos | **No consta** | Las filas de `alembic_version` |
| Recursos y Docker | No constan | SO, arquitectura, CPU, RAM, disco libre, Docker y Compose |
| Acceso web | No consta | Interfaz de gestión (`--web-bind`) o proxy HTTPS (`--https-proxy`) |
| Equipo de validación | No consta | Fabricante, modelo, versión de software, IP de gestión, acceso de lectura |
| Emisor de traps | No consta | Que envíe v2c y desde qué IP de origen |

La demo de esta VM (`:8496`) **no es el servidor de la POC**: ejecuta una imagen de desarrollo (`zt-nms:ronda4-472e247`, informa
`dev (0.15.4)`, esquema `0038,about_0001,mibdb_0001`). La aceptación de `v0.15.4` «para la POC» no registra que se instalara en otro
servidor.

### Comandos de identificación (solo lectura, los ejecuta quien administre el servidor)

No muestran claves, pero sí nombres, direcciones y puertos: **la salida no se envía fuera de la red**.

```bash
hostname; uname -m; . /etc/os-release; echo "$PRETTY_NAME"; nproc; free -g | head -2
docker version --format '{{.Server.Version}}'; docker compose version --short
df -h /var/lib/docker /opt; timedatectl | grep -E 'synchronized|Time zone'
ls -d /opt/zt-nms /srv/zt-nms 2>/dev/null; docker volume ls --format '{{.Name}}' | grep -i zt
docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}' | grep -i zt
sudo ss -lunp | grep -E ':(162|1162) '; sudo ss -ltnp | grep -E ':(8480|8443|443) '
# solo si hay una instalación:
cat /opt/zt-nms/VERSION
docker exec zt-api python -c 'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8480/health/ready").read().decode())'
docker inspect -f '{{.Image}} {{index .Config.Labels "org.opencontainers.image.revision"}}' zt-api
docker exec zt-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select version_num from alembic_version order by 1"'
sudo grep -E '^ZTNMS_(MODULES|WEB_BIND|WEB_HTTPS|TRAP_HOST_PORT|AI_ENABLED|AI_BACKEND|AI_MODEL|AI_BRIEFING_ON_LOGIN)=' /opt/zt-nms/.env
sudo ls -l /opt/zt-nms/backups | tail -5
```

## 2. Qué camino corresponde

| Lo que muestre el servidor | Camino |
|---|---|
| Sin `/opt/zt-nms`, sin volumen `zt-nms_pgdata`, sin contenedores `zt-*` | **Instalación limpia** de `v0.18.0` (certificada) |
| `0.17.0`, esquema `0038`, revisión `c302507…` | **Actualización certificada** a `v0.18.0` |
| `0.16.0` (`ba8f3ca…`, 0038) o `0.15.4` (`240dcf5…`, 0037) | **Ensayo previo**: esos saltos a `0.18.0` no están probados (0.15.4 → 0.17.0 sí) |
| Cualquier otra versión, una imagen `dev`/`ronda*` o una revisión que no coincida | **Ensayo previo** y detenerse |
| Hay volumen o contenedores `zt-*` sin `/opt/zt-nms` | **Detenerse**: puede haber datos de una instalación anterior |

El esquema no distingue `0.16.0`, `0.17.0` y `0.18.0` (los tres `0038`): mandan la versión y la revisión de la imagen.
Esquemas: 0.9.0 → 0018; 0.12.0 → 0022; 0.14.0 → 0035; 0.15.x → 0037; 0.16.0 en adelante → 0038 (más `about_0001`, `mibdb_0001`).

| Versión | Revisión | SHA-256 del bundle |
|---|---|---|
| 0.15.4 | `240dcf559fb9` | `86939e58c8d5f3b013a8f439b5e13bdd65edb1530d0ab49901167bcf30652947` |
| 0.16.0 | `ba8f3ca2f054` | `b125385dea524e9c2787b03139f75f4c406b7bee095380174b4e98a7b7a847c9` |
| 0.17.0 | `c302507b4fd4` | `765280f7146ae1ece88557cb290a1001119b652ef345c05cac87155e14d61c0a` |
| **0.18.0** | `4549364293b6` | `b97e8a66d2d31a224cafe4a12534a5ab9e0ae4c090717a407a313631b6adfe76` |

**Ensayo previo de otro salto** (en desarrollo, sin datos de empresa): `scripts/test_upgrade.sh dist/zt-nms-<origen>-offline.tar.gz
dist/zt-nms-0.18.0-offline.tar.gz --keep` y el retorno sobre ese servidor aislado. Para versiones anteriores a 0.15.4 la carga de datos
de prueba puede no funcionar sin adaptarla. Ensayar con una copia de la base real exige que sea en infraestructura de la POC (los datos
reales no vienen a esta VM).

## 3. Instalación (tras la autorización)

Requisitos (`INSTALL.md` §1): Linux x86_64, 4 vCPU, 8 GB, 40 GB libres, Docker ≥ 24 con Compose v2. Probado solo con Docker 29.9.2 en
un servidor aislado. Hora sincronizada.

1. **Punto de retorno P0:** instantánea de la VM o del servidor. Sin ella, anotarlo y decidir antes de seguir.
2. Copiar el bundle y verificarlo. **El `.sha256` del bundle nombra `dist/…`, así que `sha256sum -c` falla fuera de esa carpeta**;
   verificar así:
   ```bash
   echo 'b97e8a66d2d31a224cafe4a12534a5ab9e0ae4c090717a407a313631b6adfe76  zt-nms-0.18.0-offline.tar.gz' | sha256sum -c
   tar xzf zt-nms-0.18.0-offline.tar.gz && cd zt-nms-0.18.0 && grep -o '"commit":"[0-9a-f]*"' MANIFEST.json
   ```
3. Instalar eligiendo **una** forma de acceso:
   ```bash
   sudo ./install.sh --web-bind <IP de gestión>      # o bien: sudo ./install.sh --https-proxy
   ```
   En una actualización desde 0.17.0 es solo `sudo ./install.sh` (conserva `.env` y respalda la base antes de migrar). Antes de
   actualizar, comprobar al menos 10 GB libres.
4. Traps (instalación nueva): publicar el 162 y recrear:
   ```bash
   cd /opt/zt-nms && sudo sed -i 's|^ZTNMS_TRAP_HOST_PORT=.*|ZTNMS_TRAP_HOST_PORT=162|' .env && docker compose -p zt-nms up -d
   ```
   El firewall (administrador de red): UDP 161 del servidor hacia el equipo; UDP 162 del equipo hacia el servidor.
5. Comprobar: `/health/ready` con versión `0.18.0` y migraciones `ok`; la revisión de `zt-api` es `4549364…`;
   `docker compose -p zt-nms ps` todo sano; `docker exec zt-worker ztnms check-secrets` sale 0.
6. Web: cambiar la contraseña inicial, crear usuarios. **Respaldos → Respaldar ahora**; copiar ese respaldo y el `.env` **fuera del
   servidor, dentro de la red del operador** (**P1**; sin `ZTNMS_SECRET_KEY` no se descifran las credenciales).
7. Opcional: Ollama (no viene en el bundle; sin modelo el asistente responde con reglas) y guías en IA / ML → Documentos.

## 4. Validación con un equipo conocido

**Antes:** autorización con equipo, ventana y responsable. Credencial SNMP **v2c de solo lectura**, que el operador escribe en la web.
Desde otro punto, una forma independiente de leer el equipo (`snmpget` de net-snmp, que el producto no incluye, o la CLI del equipo).
El discovery lee tablas del equipo por SNMP; después hay un chequeo de estado cada 300 s y un re-discovery diario
(`ZTNMS_REDISCOVERY_INTERVAL_S`, 0 lo deja solo bajo demanda).

1. Inventario → Credenciales: crear la credencial. Para traps, marcarla «para traps» (puede ser una distinta).
2. Inventario → Nodos → **Importar nodos** (no «Agregar nodo», que activa solo los ítems recomendados). CSV de una fila:
   `ip_gestion,sitio,nodo,credencial_snmp_primaria,protocolo` con `protocolo` = `ninguno` (sin SSH ni Telnet; no habrá LLDP).
3. Revisar la vista previa → «Importar y descubrir» → esperar «Terminada». Verificar: 0 ítems activos y fabricante, familia y modelo
   iguales a los que declara el equipo. Un «parcial» o «falló» se anota con su motivo y se detiene la validación.
4. «Elegir qué monitorear» → **solo `sys.uptime`** → «Ver qué se activaría» debe decir 1 ítem en 1 nodo → confirmar.
5. Esperar la primera muestra (hasta 2 intervalos de 300 s) en «Verificar el resultado» y leer valor y hora:
   ```bash
   docker exec zt-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select c.metric_key, c.oid, m.last_value, c.unit, m.last_at from monitored_item m join catalog_item c on c.id=m.catalog_item_id join node n on n.id=c.node_id where m.enabled and n.mgmt_ip=\$\$<IP>\$\$"'
   ```
6. Lectura independiente, lo antes posible (la community queda visible en la lista de procesos de esa máquina):
   ```bash
   read -rsp 'community: ' C; echo; date -u '+%F %T'; snmpget -v2c -c "$C" -On -Ot <IP> 1.3.6.1.2.1.1.3.0; unset C
   ```
7. **Criterio:** `sys.uptime` se guarda en segundos (TimeTicks / 100). Debe cumplirse
   `| ticks_leídos/100 − (valor_zt + segundos entre last_at y la lectura) | ≤ 5`. La «uptime» de la CLI es la del sistema y puede no
   coincidir con la del agente SNMP: solo orienta.
8. Segundo contraste, de estado: activar `if.oper_status` de **una** interfaz conocida y compararlo con `snmpget … 1.3.6.1.2.1.2.2.1.8.<ifIndex>`
   (el OID sale en la consulta anterior) y con la CLI (`display interface brief` o equivalente).
9. Revisar `docker compose -p zt-nms logs --since 1h` sin errores. Registrar resultado, horas y diferencias.

**Retorno de esta validación:** desactivar los ítems o borrar el nodo desde la web (Inventario → Nodos); la credencial se borra aparte.
El equipo no se modifica: solo se le hacen lecturas.

## 5. Prueba de traps: qué pedir

**Condiciones:** traps **v2c** (v1 y v3 no se aceptan); la **IP de origen debe ser la IP de gestión del nodo** (si no, queda «rechazado:
origen desconocido»); community de un perfil «para traps». Configurar el destino en el equipo es un cambio en el equipo: lo hace su
administrador, en ventana. zt-nms no lo hace. No provocar un bucle ni un evento en producción para probar.

### MIB
Pedir al fabricante, **para el modelo y la versión exactos**, el paquete de MIB oficial con: el módulo que define la notificación a
ajustar, **todas sus dependencias** y la referencia de alarmas que explique cuándo se emite, cuándo se recupera y qué significa cada
variable. Se importa en MIBs → Importar (queda en esa instalación; nunca en git ni en el bundle).

Si el equipo es **Huawei VRP** y el caso es MAC flapping, los candidatos son estos. Salen de la copia de referencia de desarrollo, **sin
verificar contra su equipo**:
- `HUAWEI-L2MAM-MIB::hwMacFlappingAlarm` (`1.3.6.1.4.1.2011.5.25.42.2.1.7.12`). Dependencias que no trae zt-nms: `HUAWEI-MIB`,
  `HUAWEI-BASE-TRAP-MIB`, `HUAWEI-L2IF-MIB`, `HUAWEI-MSTP-MIB`, `HUAWEI-VPLS-EXT-MIB`, `NQA-MIB`. Compiló en memoria con la copia de
  referencia.
- `HUAWEI-MFLP-MIB` (`hwMflpIfBlock`, `hwMflpIfResume` y otras): detección de bucles por MAC flapping, si el equipo usa esa función.
- A confirmar con la captura: `hwMacflappingMac` está declarada como `OCTET STRING` sin formato (para agrupar como MAC tienen que
  llegar 6 bytes; si llega como texto, se agrupa como texto); la notificación declara **dos** `hwL2IfPortName`, y una regla que
  agrupara por puerto tomaría solo el primero; que el OID recibido sea ese.

Para otro fabricante no se adelantan nombres: se pide el módulo que defina la notificación.

### Captura autorizada (se queda en la red del operador)
Una captura UDP en el servidor de zt-nms de la red del operador (o la que entregue el fabricante para ese modelo y versión) con: (a) el evento, (b) sus
repeticiones, (c) la recuperación si existe, (d) un período normal de control. Con modelo, versión, configuración de envío de traps
(sin claves), hora y qué ocurrió en la red.
```bash
sudo tcpdump -ni <interfaz> -s0 -w traps-sitio1.pcap 'udp port 162 and src host <IP del equipo>'
```
**La captura contiene la community en claro** y datos de la red: se guarda fuera de git, con permisos restringidos, y **no se entrega,
tampoco anonimizada**; se revisa dentro de la red (`LAB.md`, «Datos de la red real»). Si el trap ya llega a zt-nms, su detalle muestra OID, tipos y valores recibidos y sirve para definir la regla; la captura
sigue siendo la prueba de lo que salió del equipo.

**Verificación:** el trap aparece en Monitoreo → Alertas → «Eventos y reglas de traps» con el equipo correcto → importar la MIB → el mismo
trap muestra su símbolo y valores → crear la regla desde él, con el umbral acordado (nace inactiva) → vista previa → activar solo con
aprobación. **Retorno:** desactivar la regla; su administrador quita el destino de traps del equipo.

## 6. Puntos de retorno

| Punto | Estado al que se vuelve | Cómo | Probado |
|---|---|---|---|
| P0 | Servidor antes de instalar | Instantánea. Sin ella: `docker compose -p zt-nms down` detiene **conservando** datos; borrarlos (`down -v`) es irreversible y exige confirmación expresa | No (depende del servidor) |
| P1 | Instalación limpia sin equipos | Restaurar el respaldo manual: `cd /opt/zt-nms && sudo ./packaging/zt-restore.sh backups/<respaldo>.dump` (pierde lo posterior) | Restauración: sí, en servidor aislado |
| P2 (solo actualización) | 0.17.0 conservando los datos | `cd /ruta/a/zt-nms-0.17.0 && sudo ./install.sh` (sin migración que bajar) | Sí, en servidor aislado |
| P2 bis | 0.17.0 como antes de actualizar | Instalar 0.17.0 y restaurar el `ztnms-0.17.0-<fecha>.dump` previo (pierde lo posterior) | No ensayado como secuencia |

Antes de actualizar, tener en el servidor el bundle de 0.17.0 y una copia del respaldo y del `.env` fuera del servidor, en un destino dentro de la red del operador.

## 7. Qué hace falta autorizar
1. Ejecutar los comandos de identificación (§1) en el servidor.
2. Instalar o actualizar (§3), con su punto de retorno.
3. Acceso de lectura SNMP al equipo conocido (§4).
4. Configurar el destino de traps en el equipo y tomar la captura (§5).
