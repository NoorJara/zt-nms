# Instalación y actualización — zt-nms

zt-nms se instala con **Docker Compose**. Hay dos formas de obtener el instalador, con el mismo resultado:

- **Desde la imagen publicada** (servidor con internet): se extrae el instalador de `ghcr.io/noorjara/zt-nms` (sección 2.2).
- **Desde el paquete sin conexión** (`zt-nms-<versión>-offline.tar.gz`, que trae las imágenes Docker, `docker-compose.yml`,
  `install.sh` y esta guía): el servidor **no necesita internet** (sección 2.3).

**Contenido:** 1 Requisitos · 2 Instalación (Docker, imagen o paquete, comprobación, acceso web) · 3 Primer ingreso ·
4 Actualización · 5 Operación · 6 Respaldo y restauración · 7 Desinstalación · 8 Problemas frecuentes.
Para validar una instalación en una VM limpia: [PRUEBA-INSTALACION.md](PRUEBA-INSTALACION.md).
Historial de cambios por versión: [CHANGELOG.md](CHANGELOG.md).

## 1. Requisitos del servidor

| Recurso | Requisito | Notas |
|---|---|---|
| Arquitectura | **x86_64 (amd64) únicamente** | La imagen solo se publica para amd64: **arm64 (Raspberry Pi, servidores ARM, Apple Silicon) no está soportado.** `install.sh` se detiene con un aviso en otra arquitectura. |
| CPU / RAM | **Probar:** 4 vCPU / 4 GB (tamaño verificado, ver nota) · **Producción (≤ 500 nodos):** 4 vCPU / 8 GB · **Hasta 1.000 nodos × 16 ítems a 60 s (ensayo de 1 hora con datos sintéticos):** 4 pollers, ≈ 2,6 núcleos de CPU y ≈ 1,4 GiB de RAM sumados en los pollers, más la base (≥ 4 núcleos y 6 GiB) | La instalación limpia se verificó en una VM de 4 vCPU y 3,57 GB de RAM (todos los servicios sanos). Con poca memoria la base tarda más en iniciar la primera vez; no se midió la carga con nodos reales en ese tamaño. Dimensionamiento: `ARCHITECTURE.md` §11.3 |
| Disco | 40 GB libres para empezar (imágenes ≈ 6 GB) | el volumen `zt-nms_pgdata` crece con el historial y los documentos (medido: ≈ 2,6 GB por día sin comprimir con 1.000 nodos × 16 ítems a 60 s; retención de series 14 días); durante una restauración se necesita además el tamaño de la base, porque la anterior se conserva hasta que usted la borre; reserve espacio para los respaldos (`backups/`) |
| Docker | Docker Engine ≥ 24 con el plugin **docker compose v2** | `docker compose version` debe responder |
| Puertos | `8480/tcp` (web, configurable) · `127.0.0.1:5433` (PostgreSQL, solo local) | más adelante: `162/udp` (traps) |
| Red (método 2.2) | salida a `ghcr.io` (imagen de zt-nms) y a Docker Hub (imagen de la base) | el método 2.3 no necesita internet |
| Privilegios | `sudo` (o `root`) | `install.sh` crea `/opt/zt-nms`, y usa Docker |

**Sistemas operativos**

| Sistema | Estado |
|---|---|
| AlmaLinux 9 | **Probado:** instalación limpia de la versión 0.19.2 en una VM real (todos los servicios sanos y administrador creado); la 0.20.0 se probó en un servidor aislado con instalación limpia y actualización desde 0.19.2 |
| Debian 13 y Ubuntu 24.04 | Procedimiento documentado (secciones 2.1 y 9); no se ha ejecutado una instalación completa en una VM de esas distribuciones |
| Rocky Linux 9, RHEL 9, Debian 12, Ubuntu 22.04 | Compatibles en principio (Docker Engine y compose v2 oficiales); sin probar |
| Otros Linux x86_64 con systemd | Sin probar; el requisito es Docker ≥ 24 con compose v2 |

## 2. Instalación nueva

### 2.1 Preparar el servidor (Docker y puerto)

Salte este paso si Docker ya está instalado (`docker --version` y `docker compose version` responden).

#### AlmaLinux / Rocky / RHEL (dnf)

Según la [guía oficial de Docker para AlmaLinux](https://docs.docker.com/engine/install/almalinux/) (en Rocky o RHEL, use
`https://download.docker.com/linux/rhel/docker-ce.repo` como repositorio):

```bash
sudo dnf install -y dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/alma/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker          # en esta familia el servicio no arranca solo
docker --version && docker compose version  # debe responder (use sudo si su usuario no está en el grupo docker)
```

Si el sistema trae paquetes de `podman` o `runc` que choquen con Docker, la guía oficial indica quitarlos antes.

Abra el puerto de la web en el firewall del servidor (zt-nms no toca el firewall; ver la sección 2.6):

```bash
sudo firewall-cmd --permanent --add-port=8480/tcp
sudo firewall-cmd --reload
```

#### Debian / Ubuntu (apt)

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2   # Debian 13 / Ubuntu 24.04
sudo systemctl enable --now docker
docker compose version
sudo ufw allow 8480/tcp        # solo si usa ufw
```

En versiones cuyos paquetes `docker.io` sean anteriores a Docker 24, use el repositorio oficial de docker.com
(`docker-ce` y `docker-compose-plugin`, como en la rama anterior).

> **Acceso desde la red:** con estas reglas la web (HTTP sin cifrar) queda abierta a todo lo que llegue al puerto 8480.
> Antes de cargar datos reales lea «Acceso web: red de gestión o proxy HTTPS» (sección 2.6).

### 2.2 Desde la imagen publicada (servidor con internet)

```bash
VERSION=0.21.4        # la versión que quiera instalar (ver las etiquetas publicadas)
sudo docker run --rm --pull always --entrypoint cat ghcr.io/noorjara/zt-nms:$VERSION /opt/ztnms/kit.tar | tar x
cd zt-nms-$VERSION
sudo ./install.sh --non-interactive --web-port 8480 --admin-user admin
```

`--non-interactive` no pregunta nada: crea el administrador `admin` con una **contraseña temporal que se muestra una sola
vez** en pantalla (anótela; se exige cambiarla en el primer ingreso). Sin esa opción el instalador pide el nombre y la
contraseña.

El servidor descarga la imagen de la aplicación de `ghcr.io` y la de la base de Docker Hub. La imagen es pública: no hace
falta cuenta, token ni `docker login`.

> **Solo si la imagen vuelve a ser privada** (o usa un espejo propio privado): si `docker run` responde `denied` o
> `unauthorized`, inicie sesión con `sudo docker login ghcr.io -u <usuario>` usando un token clásico con el único permiso
> `read:packages`, y repita el comando.

**Actualizar** es repetir los mismos comandos con la versión nueva (respalda la base y conserva datos y `.env`). Para volver
a una versión anterior, repita con ella solo si no agregó migraciones.

### 2.3 Desde el paquete sin conexión

```bash
# 1) copiar el bundle al servidor (scp, USB...) y verificarlo
sha256sum -c zt-nms-X.Y.Z-offline.tar.gz.sha256
tar xzf zt-nms-X.Y.Z-offline.tar.gz
cd zt-nms-X.Y.Z

# 2) instalar (por defecto en /opt/zt-nms)
sudo ./install.sh
```

### 2.4 Qué hace `install.sh` (ambos métodos)
1. comprueba la arquitectura (x86_64), Docker, Compose, la integridad del instalador (`SHA256SUMS`) y que los puertos estén libres;
2. crea `/opt/zt-nms/.env` con una contraseña de BD y una `ZTNMS_SECRET_KEY` **aleatorias** (permisos 600),
   y los directorios `backups/` (escribible por el uid 1000 del servicio de respaldos) y `mibs-import/`;
3. carga las imágenes (`docker load`; con el paquete sin conexión no descarga nada);
4. levanta `zt-db` → `zt-migrate` (aplica migraciones, carga las MIBs estándar incluidas y termina) →
   `zt-api` (web), `zt-worker` (extracción de texto/OCR de documentos, compilación de MIBs, tareas
   periódicas) y `zt-backup` (respaldos programados), y espera a que estén sanos;
5. crea el **primer administrador**: pide nombre y contraseña, o genera una contraseña temporal y la muestra
   **una sola vez** (modo `--non-interactive`). En el primer ingreso se exige cambiarla.

**La primera vez puede tardar varios minutos:** la base inicializa su almacenamiento y en una VM pequeña `zt-db` tardó
unos 3 minutos (192 s) en quedar sana. El instalador espera; no lo interrumpa.

Opciones: `--dir /ruta` · `--web-port 8480` · `--web-bind <IP>` · `--https-proxy` · `--admin-user admin` · `--non-interactive`.

### 2.5 Comprobar la instalación

```bash
curl -fsS http://localhost:8480/health/ready          # debe responder {"status":"ok",...}
cd /opt/zt-nms && sudo docker compose -p zt-nms ps    # los servicios «healthy»; zt-migrate termina (Exited 0)
```

Al terminar, el instalador muestra la URL, por ejemplo `http://10.0.0.20:8480/`.

> **Guarde `/opt/zt-nms/.env`** (contiene `ZTNMS_SECRET_KEY`) junto con los respaldos. Sin esa clave no se
> pueden descifrar las credenciales SNMP/CLI guardadas en la base.

### 2.6 Acceso web: red de gestión o proxy HTTPS

La web de zt-nms habla **HTTP sin cifrar** (usuarios, contraseñas y la sesión viajan en claro). Por eso, en una instalación nueva, se elige **cómo se accede** (los equipos de red nunca necesitan entrar a la web):

| Opción | Cómo | Qué queda en el `.env` |
|---|---|---|
| **Solo la interfaz de gestión** | `sudo ./install.sh --web-bind 10.20.0.5` (la IP de esa interfaz) | `ZTNMS_WEB_BIND=10.20.0.5` · `ZTNMS_WEB_HTTPS=false` |
| **Detrás de un proxy HTTPS** (recomendado) | `sudo ./install.sh --https-proxy` (proxy en el mismo servidor) o `--https-proxy --web-bind <IP>` (proxy en otro host de la red de gestión) | `ZTNMS_WEB_BIND=127.0.0.1` (o la IP dada) · `ZTNMS_WEB_HTTPS=true` |
| Sin opciones | `sudo ./install.sh` | `0.0.0.0` y `false`: la web escucha **en todas las interfaces y sin cifrar**; el instalador lo advierte al final |

**Con `ZTNMS_WEB_HTTPS=true` la cookie de sesión se marca `Secure`**: el navegador solo la devuelve por HTTPS. Por eso, con esa variable, entrar por `http://` **no funciona** (el login vuelve a pedirse): se entra siempre por la dirección HTTPS del proxy. Si activa la variable y no ve entrar a nadie, revise primero eso.

El proxy solo reenvía a `127.0.0.1:8480` (o a la IP/puerto de arriba). Ejemplo con Caddy (certificado propio o interno de su organización):

```
zt-nms.ejemplo.interno {
    tls /etc/ssl/zt-nms.crt /etc/ssl/zt-nms.key
    reverse_proxy 127.0.0.1:8480
}
```

y con nginx:

```
server {
    listen 443 ssl;
    server_name zt-nms.ejemplo.interno;
    ssl_certificate     /etc/ssl/zt-nms.crt;
    ssl_certificate_key /etc/ssl/zt-nms.key;
    location / {
        proxy_pass http://127.0.0.1:8480;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
    }
}
```

Cierre el puerto 8480 del servidor al resto de la red (si el proxy está en el mismo servidor, el enlace a `127.0.0.1` ya lo hace). zt-nms **no abre ni cierra reglas de firewall**: eso lo hace su administrador de red.

**Una instalación existente no cambia:** al actualizar, `install.sh` conserva su `.env` tal cual (`ZTNMS_WEB_BIND` y `ZTNMS_WEB_HTTPS` incluidos) y solo imprime un aviso si la web sigue sin cifrar. Para pasar una instalación existente a este esquema, edite a mano `ZTNMS_WEB_BIND` y `ZTNMS_WEB_HTTPS` en `.env` y ejecute `docker compose -p zt-nms up -d`. **Telnet** hacia los equipos no tiene identidad ni cifrado: mantenga esa red de gestión segmentada.

## 3. Primer ingreso
Los nombres de abajo son los del menú lateral. *Credenciales*, *Usuarios*, *Auditoría* y *Respaldos* solo los ve un
`admin`; agregar e importar nodos pide al menos `operador`.

**Antes de ingresar y de cargar datos reales:**

- La web de fábrica habla **HTTP sin cifrar** y escucha en todas las interfaces: la contraseña viaja en claro.
  Configure antes el acceso (sección 2.6): un proxy HTTPS cifra la conexión del navegador; atarla a la
  interfaz de gestión solo limita dónde escucha, sin cifrar.
- El mapa de fábrica pide las imágenes a OpenStreetMap, que ve qué zona mira el operador. En `.env`, deje
  `ZTNMS_MAP_TILE_URL=` vacío (o apunte a un servidor propio) y aplique con `docker compose -p zt-nms up -d`.

1. Abra `http://<IP elegida>:<puerto>/` (8480 de fábrica) o, con proxy, la dirección HTTPS del proxy, e ingrese con el
   administrador. Se pedirá cambiar la contraseña. La dirección que imprime el instalador puede no servir: con varias
   interfaces muestra la primera, y con proxy muestra el destino interno.
2. **Sistema → Usuarios** → cree usuarios con rol `admin`, `operador` o `lectura`. La contraseña temporal se muestra
   **una sola vez**: entréguela por un canal seguro; el usuario la cambia al ingresar.
3. **Inventario → Credenciales → SNMP** → cree un perfil v2c (comunidad) o v3 y elíjalo en *Perfil por defecto*. Los
   secretos se guardan cifrados y no se vuelven a mostrar. *Probar credenciales* comprueba el perfil contra una IP.
4. **Inventario → Agregar nodo** → IP de gestión, **sitio** y, si hace falta, rol, tipo de nodo y credencial propia.
   - El sitio se escribe por su nemónico: si no existe, se crea con el nodo. No hay un alta de sitios aparte.
   - En *Qué monitorear* deje **Descubrir y elegir después** para los primeros equipos: no se recolectan métricas hasta
     que usted las confirme. **Eso no deja al equipo sin consultas:**
     - si tiene un perfil SNMP aplicable y el recolector todavía no lo cubre, se comprueba que responda cada 5 minutos
       (`ZTNMS_STATUS_CHECK_S`);
     - se **redescubre** completo cada 24 horas de fábrica (`ZTNMS_REDISCOVERY_INTERVAL_S`). Una política que fije un
       intervalo prevalece, también si esa variable es `0`; la política puede fijar además la ventana horaria. Si el
       primer descubrimiento no llegó a registrarse no hay reintento automático: use *↻ Re-descubrir* en la ficha;
     - con acceso CLI y si la política lo permite, se vuelven a leer los vecinos LLDP (cada 12 horas de fábrica).
   - *Agregar e incorporar* identifica el equipo (vendor, familia, modelo, versión). Si no responde se guarda igual,
     con el motivo.
5. **Ficha del nodo** (*Inventario → Nodos* → el nodo; si al agregarlo quedó el descubrimiento en cola, se abre
   directamente el catálogo) → espere a que termine y compruebe la identificación. Si una etapa falla, la ficha muestra
   el motivo; *↻ Re-descubrir* (disponible cuando el nodo no está ocupado y su rol permite editar) repite **todo** el
   descubrimiento. En el catálogo (desde la ficha, *Abrir catálogo*, cuando ya hay ítems) marque lo que quiere
   monitorear, pulse *Revisar selección* y luego *Activar monitoreo de N ítems*. *Ver datos recolectados* queda sin
   muestras hasta que se recolecten.
6. **Varios nodos:** *Inventario → Importar* (CSV o Excel; la pantalla describe las columnas y ofrece la plantilla),
   con vista previa antes de crear nada. En la vista previa elija **Importar y descubrir**: cuando el lote tiene nodos
   por descubrir, la pantalla del avance enlaza a *Elegir qué monitorear* (el enlace puede aparecer antes de terminar;
   espere a que el lote termine). *Solo crear los nodos* no descubre ni ofrece esa pantalla.
7. **SSH/Telnet** (necesario para la topología LLDP; la CLI es de solo lectura):
   - Credenciales en *Inventario → Credenciales → SSH/Telnet*. El método y el puerto se configuran por sitio o nodo (ficha →
     *Acceso CLI y consola de solo lectura*) o para muchos a la vez en *Credenciales → Asignar a nodos*.
   - **SSH:** no se envían credenciales hasta que la clave del equipo está registrada como confiable por un
     **administrador**: en la página CLI del nodo, *Leer la clave del equipo ahora* → *Confiar y continuar*; en lote,
     *Operación → CLI → Identidad SSH de los equipos*, donde también se pueden importar huellas ya verificadas
     (*Avanzado*). **Antes de aceptar o importar, compare la huella SHA256 con una fuente independiente** (por ejemplo,
     la consola del propio equipo o su inventario).
   - **Telnet** no cifra ni permite verificar al equipo: úselo solo en una red de gestión aislada. Cada nodo requiere la
     autorización de un administrador (*Autorizar Telnet en este nodo*, o en lote en la misma pantalla de identidad).
8. **MIBs de los fabricantes** → sección 3.1. Las estándar vienen incluidas; en **Operación → MIBs** se busca un OID o un
   nombre (`1.3.6.1.2.1.2.2.1.8.3`, `IF-MIB::ifOperStatus.3`).
9. **Documentos** (*IA / ML → Documentos (RAG)*; sin el módulo `ai`, *Operación → Documentos*) → suba manuales o
   runbooks (PDF, Word `.docx`, OpenDocument `.odt`, HTML, texto y ayuda compilada `.chm`; máx. `ZTNMS_DOCS_MAX_MB`,
   200 MB por defecto) indicando a qué equipo aplican y su tipo. El texto se extrae en segundo plano; los PDF
   escaneados pasan por **OCR**, sin internet. Desde la ficha de un nodo, *Manuales para este equipo* abre la búsqueda
   ya filtrada (el enlace aparece cuando el nodo tiene fabricante, identificado o indicado a mano).
10. **Sistema → Respaldos** (estado del respaldo diario y *Respaldar ahora*, sección 6), **Sistema → Auditoría** (quién
    hizo qué, sin secretos; se conserva `ZTNMS_AUDIT_RETENTION_DAYS` días, 365), **Sistema → Salud** y **Sistema →
    Acerca de** (versión, módulos activos y estado de migraciones).
11. Salud para monitoreo externo: `GET /health` (vivo) y `GET /health/ready` (BD y migraciones al día).

### 3.1 Cargar las MIBs de los fabricantes (una vez por instalación)
zt-nms trae compiladas las MIBs estándar (IETF/IANA: SNMPv2, IF-MIB, ENTITY, ENTITY-SENSOR, IP, BGP4, OSPF,
MPLS-*-STD, PW-STD, BRIDGE…). Las de cada fabricante (Huawei, Cisco, Raisecom, Ericsson…) y LLDP-MIB (IEEE)
**no se distribuyen** con el producto (licencia): se importan en cada servidor.

1. Consiga los paquetes de MIBs del fabricante (portal de soporte; suelen venir en un ZIP).
2. Opción A — **subir en la web**: *Operación → MIBs* → *Importar MIBs* → elija el ZIP o varios archivos (máx.
   `ZTNMS_MIBDB_MAX_UPLOAD_MB`, 200 MB).
   Opción B — **carpeta del servidor** (paquetes grandes): copie las MIBs en `/opt/zt-nms/mibs-import/<carpeta>/`
   (se ve como `/import` dentro de los contenedores, solo lectura; otra ruta con `ZTNMS_MIBS_IMPORT_DIR`) y
   elíjala en *Importar MIBs* → *Desde una carpeta del servidor*.
3. La compilación corre en segundo plano: el detalle de la importación muestra cuántos módulos compilaron, cuáles
   fallaron y por qué (sintaxis, «falta el módulo X»). Los nombres de archivo no importan: las dependencias
   se resuelven por el nombre del módulo. Si faltaba una dependencia, importe el módulo que falta: los que lo
   esperaban se recompilan solos. Reimportar lo mismo no cambia nada («sin cambios»).
4. Recomendado para redes Huawei: el paquete completo de MIBs del producto (incluye `HUAWEI-MIB`,
   `HUAWEI-ENTITY-EXTENT-MIB`…) y `LLDP-MIB`.

## 4. Actualización
Se actualiza igual que se instala, con la versión nueva: desde la imagen repita los comandos de la sección 2.2 con el nuevo
`VERSION`; desde el paquete sin conexión extráigalo y ejecute `sudo ./install.sh` (sección 2.3).

En una actualización `install.sh` primero corre el **chequeo previo** ([PREFLIGHT.md](PREFLIGHT.md), [en inglés](PREFLIGHT.en.md)): si hay pérdidas de acceso se detiene (código 20) antes de modificar nada hasta que se acepte el informe exacto con `--ack-impact`. Después:
- conserva `.env` y agrega solo las variables nuevas (nunca cambia valores existentes). Si `ZTNMS_MODULES` seguía en el valor
  de fábrica de la versión anterior lo actualiza; si lo personalizó, lo respeta e informa qué módulos nuevos hay;
- **respalda la base** con `pg_dump` en `/opt/zt-nms/backups/ztnms-<versión-anterior>-<fecha>.dump` (permisos 600) antes de
  migrar; si el respaldo falla, no continúa;
- carga las imágenes nuevas y reinicia; `zt-migrate` aplica las migraciones solo, y usuarios, credenciales, documentos e
  historial se conservan.

**Volver a una versión anterior:** si la actualización no agregó migraciones, basta instalar la versión anterior encima. Si las
agregó, restaure el respaldo hecho antes de actualizar (sección 6) y luego instale la versión anterior.

**Notas por versión:** [CHANGELOG.md](CHANGELOG.md) detalla, versión por versión, migraciones, módulos y variables nuevas y
cambios de comportamiento. Los dos que más se notan al actualizar desde versiones antiguas:
- el acceso CLI (SSH) **no envía credenciales a un equipo cuya clave SSH no haya aceptado un administrador**, y Telnet y las líneas
  de consola SAFE también piden autorización: tras actualizar, esos nodos quedan «CLI pendiente de verificar» hasta aceptarlos en
  **Operación → CLI → Identidad SSH de los equipos**;
- los traps de un nodo registrado solo se aceptan con la community del perfil SNMP que le aplica, marcado «para traps».

### Idioma de la interfaz (desde 0.20.0)
La interfaz viene en español e inglés. Cada usuario elige su idioma en **Cuenta → Cambiar contraseña → Idioma de la interfaz**
(se guarda en su usuario y vale en cualquier navegador) o con el selector del pie de página; sin una elección guardada se usa el
idioma del navegador y, si no hay, español. Un idioma nuevo es solo un archivo `src/ztnms/locale/<código>/LC_MESSAGES/messages.po`
(ver «Idiomas» en el README). La actualización desde una versión anterior aplica la migración **0051** (columna del idioma por
usuario) sola; no hay variables ni módulos nuevos. El texto guardado en la base de datos (alertas ya abiertas, eventos, auditoría)
queda en el idioma en que se escribió. Manual en inglés: [MANUAL-USUARIO-WEB.en.md](../MANUAL-USUARIO-WEB.en.md).

## 5. Operación
```bash
cd /opt/zt-nms
docker compose -p zt-nms ps          # estado
docker compose -p zt-nms logs -f     # logs (JSON)
docker compose -p zt-nms restart zt-api
docker compose -p zt-nms down        # detener (los datos quedan en el volumen)
docker compose -p zt-nms up -d       # volver a iniciar
```
Configuración: edite `/opt/zt-nms/.env` y ejecute `docker compose -p zt-nms up -d`.
Módulos activos: `ZTNMS_MODULES` (la lista de fábrica está en `.env.example`; `discovery` requiere `snmp`, `topology` requiere `discovery` y `cli`, `validators` requiere `topology`).
Perfiles de vendor: `/opt/ztnms/profiles` dentro de la imagen (`ZTNMS_PROFILES_DIR`); la API
`GET /api/v1/discovery/profiles` lista los cargados.

### Secretos por servicio

> **Antes de cargar datos reales** (`LAB.md`, «Datos de la red real»): el valor de fábrica de `ZTNMS_MAP_TILE_URL` usa el mapa
> público de OpenStreetMap, que ve qué zona mira el operador. En `.env`, déjela **vacía** (`ZTNMS_MAP_TILE_URL=`, solo puntos) o
> apúntela a teselas propias y aplique con `docker compose -p zt-nms up -d`. Para ntfy, use solo un servidor dentro de su red.

`.env` guarda los secretos, pero cada servicio solo recibe los que necesita: la clave `ZTNMS_SECRET_KEY` (descifra las credenciales SNMP y CLI) llega a `zt-api`, `zt-worker`, `zt-poller` y `zt-trapd`, **no** a `zt-migrate`; `ZTNMS_NTFY_TOKEN` solo a `zt-worker`; la contraseña de la base a los servicios de aplicación y al respaldo. No hay que cambiar nada: la clave existente se conserva. Para comprobar que un servicio descifra lo guardado (tras actualizar o restaurar): `docker exec zt-worker ztnms check-secrets` (imprime solo conteos; sale 0 si todo se descifra).

## 6. Respaldo y restauración
**Respaldos programados.** El servicio `zt-backup` hace un `pg_dump` diario de toda la base (usuarios,
inventario, credenciales cifradas, documentos, MIBs importadas, auditoría) en `/opt/zt-nms/backups/`
(`zt-backup-<fecha>-<n>-scheduled.dump`, permisos 600) y conserva los últimos N correctos. En la web,
*Respaldos* muestra el estado y permite *Respaldar ahora* (`…-manual.dump`). Configuración en `.env`:

| Variable | Por defecto | Qué hace |
|---|---|---|
| `ZTNMS_BACKUP_TIME` | `02:30` | hora del respaldo diario (HH:MM) |
| `ZTNMS_TZ` | `UTC` | zona horaria de esa hora (ej. `America/Santiago`) |
| `ZTNMS_BACKUP_KEEP` | `7` | respaldos correctos que se conservan (los más viejos se borran) |
| `ZTNMS_BACKUP_DIR` | `./backups` | directorio del servidor (escribible por uid 1000) |

Aplique cambios con `docker compose -p zt-nms up -d`. **Copie los respaldos fuera del servidor** (y `.env`), **a un destino dentro de su red** (juntos llevan los datos y su clave):
un respaldo que vive solo en el mismo disco no sirve ante la pérdida del servidor. Los respaldos que hace
`install.sh` antes de cada actualización (`ztnms-<versión>-<fecha>.dump`) nunca se borran solos.

**Restaurar** (reemplaza la base actual por la del respaldo; pide escribir RESTAURAR):
```bash
cd /opt/zt-nms
sudo ./packaging/zt-restore.sh backups/zt-backup-20261111-023000-12-scheduled.dump
```
Primero lee el respaldo completo y lo restaura en una **base nueva** junto a la actual (procedimiento de
TimescaleDB), sin detener la aplicación; si el archivo está vacío, incompleto, es de otro formato o la carga falla,
**no se toca nada** y la instalación sigue como estaba. Solo con la carga completa pide confirmar, detiene la
aplicación, intercambia las bases por renombre y la vuelve a iniciar. La base anterior queda guardada como
`<base>_prev_<fecha>` (bórrela con `DROP DATABASE` cuando confirme que todo está bien; mientras tanto ocupa disco).
**Se cierran todas las sesiones web** y usuarios y roles vuelven al estado del respaldo. Si el respaldo es de una
versión anterior, las migraciones lo actualizan solas.

Si la restauración se **interrumpe** antes del intercambio no cambia nada (la base de preparación `<base>_rn_…` se descarta sola; si
quedara una, bórrela con `DROP DATABASE`). Si un corte brusco la deja a medias durante el intercambio, **vuelva a ejecutar el mismo
comando**: el script devuelve la copia original a su nombre antes de empezar. No funciona si `ZTNMS_DB_NAME` es `postgres`. Requiere la misma
`ZTNMS_SECRET_KEY` que cuando se hizo el respaldo (las credenciales están cifradas con ella).

**Recuperar en un servidor nuevo** (servidor perdido): instale Docker, copie el respaldo y el `.env` guardados,
y:
```bash
sudo mkdir -p /opt/zt-nms && sudo cp .env /opt/zt-nms/.env      # el .env del servidor original
tar xzf zt-nms-X.Y.Z-offline.tar.gz && cd zt-nms-X.Y.Z && sudo ./install.sh   # conserva ese .env
cd /opt/zt-nms && sudo ./packaging/zt-restore.sh /ruta/al/respaldo.dump
```

### Rol de la base para los servicios

Los servicios `api`, `worker`, `poller` y `trapd` se conectan con un rol **sin superusuario** (`ZTNMS_DB_APP_USER`,
`ZTNMS_DB_APP_PASSWORD`); `zt-migrate` lo crea y le da permisos en cada arranque, y aplica la retención (cambiarla exige
`docker compose up -d`). `install.sh` completa las dos variables solo, también al actualizar. Sin ellas los servicios siguen
usando el dueño de la base, como antes. Ese rol no puede cambiar el esquema, ni borrar o editar la auditoría (la purga
conserva siempre 30 días), ni tocar el registro de respaldos. Volver a una versión anterior no exige nada: el rol queda sin usarse.

### Cambiar `ZTNMS_SECRET_KEY`

```bash
cd /opt/zt-nms
docker compose -p zt-nms stop zt-api zt-worker zt-poller zt-trapd     # obligatorio
NEW=$(docker compose -p zt-nms run --rm --no-deps --entrypoint python zt-migrate -c \
  'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')
OLD=$(sed -n 's/^ZTNMS_SECRET_KEY=//p' .env)
docker compose -p zt-nms run --rm --no-deps -e ZTNMS_SECRET_KEY="$OLD" -e ZTNMS_NEW_SECRET_KEY="$NEW" zt-migrate rotate-key
sed -i "s|^ZTNMS_SECRET_KEY=.*|ZTNMS_SECRET_KEY=$NEW|" .env         # solo si el comando terminó bien
docker compose -p zt-nms up -d
```

Cambia todos los secretos o ninguno. No arranque ningún servicio entre el cambio y la edición de `.env`. **Guarde la clave
anterior**: los respaldos hechos antes solo se leen con ella.

### Límites y avisos del servidor

Los registros de los contenedores rotan (`ZTNMS_LOG_MAX_SIZE`, `ZTNMS_LOG_MAX_FILES`) y la aplicación tiene tope de memoria
(`ZTNMS_API_MEM`, `ZTNMS_WORKER_MEM`, `ZTNMS_POLLER_MEM`, `ZTNMS_TRAPD_MEM`; la base no). «Salud» avisa con menos de 10 %
de disco libre y si el respaldo falla, no responde o tiene más de 26 h. Se mide el disco de Docker y el de la carpeta de
respaldos; un volumen de la base en otro disco no se mide. Detrás del proxy HTTPS, el freno de accesos usa la última
dirección de `X-Forwarded-For`: el proxy debe añadirla y el puerto de la web no debe quedar expuesto sin el proxy.

## 7. Desinstalación
- Detener y quitar contenedores **conservando los datos**: `docker compose -p zt-nms down`.
- Borrar también los datos (irreversible): `docker compose -p zt-nms down -v` y luego `rm -rf /opt/zt-nms`.

## 8. Problemas frecuentes
| Síntoma | Qué revisar |
|---|---|
| `install.sh` dice que el puerto está en uso | otro servicio usa 8480 → `--web-port 8580` |
| `zt-api` no queda sano | `docker compose -p zt-nms logs zt-migrate zt-api`; `GET /health/ready` muestra qué falla |
| `Error de módulos` al iniciar | un nombre inválido en `ZTNMS_MODULES` |
| *Respaldos* dice que el servicio no responde | `docker compose -p zt-nms ps zt-backup` y `logs zt-backup` |
| *Respaldos* dice que el directorio no es escribible | `sudo chown 1000:1000 /opt/zt-nms/backups` (o el de `ZTNMS_BACKUP_DIR`) |
| Un documento queda «extrayendo…» mucho tiempo | PDF muy grandes o escaneados tardan (OCR ≈ segundos por página); `logs zt-worker` |
| Un documento queda en «error» | el detalle del documento dice el motivo (PDF protegido, archivo dañado…); *Volver a extraer el texto* |
| Una MIB de vendor «falta dependencia» | importe el módulo indicado; los que lo esperaban se recompilan solos |
| Olvidé la contraseña del admin | otro admin usa *Restablecer contraseña*; si no hay ninguno: `docker compose -p zt-nms run --rm --no-deps -T zt-migrate create-admin --username admin2` |
