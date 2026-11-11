# Instalación y actualización — zt-nms

zt-nms se instala desde un **bundle offline** (`zt-nms-<versión>-offline.tar.gz`) que trae todo lo necesario:
imágenes Docker, `docker-compose.yml`, `install.sh` y esta guía. El servidor **no necesita internet**.

## 1. Requisitos del servidor

| Recurso | Mínimo (≤ 500 nodos) | Notas |
|---|---|---|
| SO | Linux x86_64 (Debian 12/13, Ubuntu 22.04/24.04, Rocky/Alma 9) | con systemd |
| CPU / RAM | 4 vCPU / 8 GB | ver dimensionamiento en `ARCHITECTURE.md` §11.3 |
| Disco | 40 GB libres para empezar (imágenes ≈ 6 GB) | el volumen `zt-nms_pgdata` crece con el historial |
| Docker | Docker Engine ≥ 24 con el plugin **docker compose v2** | `docker compose version` debe responder |
| Puertos | `8480/tcp` (web, configurable) · `127.0.0.1:5433` (PostgreSQL, solo local) | más adelante: `162/udp` (traps) |

Docker se instala con los paquetes oficiales de su distribución o de docker.com. En un servidor sin internet,
instálelo desde paquetes `.deb`/`.rpm` descargados previamente (fuera del alcance de zt-nms).

## 2. Instalación nueva

```bash
# 1) copiar el bundle al servidor (scp, USB...) y verificarlo
sha256sum -c zt-nms-0.2.0-offline.tar.gz.sha256
tar xzf zt-nms-0.2.0-offline.tar.gz
cd zt-nms-0.2.0

# 2) instalar (por defecto en /opt/zt-nms)
sudo ./install.sh
```

`install.sh`:
1. comprueba Docker, Compose, la integridad del bundle (`SHA256SUMS`) y que los puertos estén libres;
2. crea `/opt/zt-nms/.env` con una contraseña de BD y una `ZTNMS_SECRET_KEY` **aleatorias** (permisos 600);
3. carga las imágenes (`docker load`), sin descargar nada;
4. levanta `zt-db` → `zt-migrate` (aplica migraciones y termina) → `zt-api`, y espera a que estén sanos;
5. crea el **primer administrador**: pide nombre y contraseña, o genera una contraseña temporal y la muestra
   **una sola vez** (modo `--non-interactive`). En el primer ingreso se exige cambiarla.

Opciones: `--dir /ruta` · `--web-port 8480` · `--admin-user admin` · `--non-interactive`.

Al terminar muestra la URL, por ejemplo `http://10.0.0.20:8480/`.

> **Guarde `/opt/zt-nms/.env`** (contiene `ZTNMS_SECRET_KEY`) junto con los respaldos. Sin esa clave no se
> pueden descifrar las credenciales SNMP/CLI guardadas en la base.

## 3. Primer ingreso
1. Abra `http://<servidor>:8480/` e ingrese con el administrador. Se pedirá cambiar la contraseña.
2. **Usuarios** → cree usuarios con rol `admin`, `operador` o `lectura` (cada uno recibe una contraseña temporal).
3. **Documentos** → suba manuales o runbooks (PDF, texto, Office…; máx. `ZTNMS_DOCS_MAX_MB`).
4. **Credenciales SNMP** (admin) → cree un perfil v2c (comunidad) o v3 (usuario, nivel, SHA/SHA-2, AES) y
   márquelo como **perfil por defecto**. Los secretos se guardan cifrados y no se vuelven a mostrar.
5. **Sitios** → cree sitios; cada sitio puede tener su propio perfil SNMP (para migrar un sitio de v2c a v3
   basta con cambiar su perfil y usar *Re-identificar* en sus nodos).
6. **Agregar nodo** → IP, sitio, rol y (opcional) perfil propio; *Probar credenciales* antes de guardar. El nodo
   se identifica al guardarlo (vendor, familia, modelo, versión). Si no responde se guarda igual con el motivo.
7. **Acerca de** → versión, módulos activos, estado de migraciones e historial de versiones.
8. Salud para monitoreo externo: `GET /health` (vivo) y `GET /health/ready` (BD y migraciones al día).

## 4. Actualización
Copie el bundle nuevo, extráigalo y ejecute **el mismo comando**:
```bash
tar xzf zt-nms-0.2.0-offline.tar.gz && cd zt-nms-0.2.0
sudo ./install.sh
```
En una actualización `install.sh`:
- conserva `.env` y agrega solo las variables nuevas (nunca cambia valores existentes);
- **respalda la base** con `pg_dump` en `/opt/zt-nms/backups/ztnms-<versión-anterior>-<fecha>.dump` antes de migrar
  (si el respaldo falla, no continúa);
- carga las imágenes nuevas y reinicia; `zt-migrate` aplica las migraciones; usuarios, documentos e historial se conservan.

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
Módulos activos: `ZTNMS_MODULES` (en 0.2.0: `about,snmp,discovery`; `discovery` requiere `snmp`). Al actualizar,
si el valor seguía siendo el de fábrica de la versión anterior, el instalador lo actualiza solo; si lo
personalizó, se respeta y se informa qué módulos nuevos hay.
Perfiles de vendor: `/opt/ztnms/profiles` dentro de la imagen (`ZTNMS_PROFILES_DIR`); la API
`GET /api/v1/discovery/profiles` lista los cargados.

## 6. Respaldo y restauración
Respaldo manual (además del automático de cada actualización):
```bash
cd /opt/zt-nms
docker compose -p zt-nms exec -T zt-db pg_dump -U ztnms -d ztnms -Fc > backups/manual-$(date +%F).dump
```
Restauración (sobre una instalación de la **misma versión**):
```bash
docker compose -p zt-nms stop zt-api
docker compose -p zt-nms exec -T zt-db pg_restore -U ztnms -d ztnms --clean --if-exists < backups/<archivo>.dump
docker compose -p zt-nms start zt-api
```
Respalde también `/opt/zt-nms/.env`.

## 7. Desinstalación
- Detener y quitar contenedores **conservando los datos**: `docker compose -p zt-nms down`.
- Borrar también los datos (irreversible): `docker compose -p zt-nms down -v` y luego `rm -rf /opt/zt-nms`.

## 8. Problemas frecuentes
| Síntoma | Qué revisar |
|---|---|
| `install.sh` dice que el puerto está en uso | otro servicio usa 8480 → `--web-port 8580` |
| `zt-api` no queda sano | `docker compose -p zt-nms logs zt-migrate zt-api`; `GET /health/ready` muestra qué falla |
| `Error de módulos` al iniciar | un nombre inválido en `ZTNMS_MODULES` |
| Olvidé la contraseña del admin | otro admin usa *Restablecer contraseña*; si no hay ninguno: `docker compose -p zt-nms run --rm --no-deps -T zt-migrate create-admin --username admin2` |

## 9. Prueba de instalación en una VM limpia de Proxmox
Procedimiento para validar un bundle en un entorno real **sin internet**:

1. **Crear la VM** (Proxmox → *Create VM*): Debian 13 o Ubuntu 24.04 netinst/cloud image, 4 vCPU, 8 GB RAM,
   disco de 40 GB, red en un bridge de su red de gestión (ej. `vmbr0`).
2. **Instalar el SO y Docker mientras la VM tiene internet** (solo para preparar la VM; zt-nms no lo necesita):
   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2   # Debian 13 / Ubuntu 24.04
   sudo systemctl enable --now docker
   docker compose version
   ```
3. **Tomar un snapshot** de la VM (Proxmox → *Snapshots* → `limpia-con-docker`): permite repetir la prueba desde cero.
4. **Cortar internet** de la VM: en Proxmox → *Firewall* de la VM, activar con política de salida `DROP` y permitir
   solo su subred de gestión; o quitar la puerta de enlace (`sudo ip route del default`). Verifique:
   `curl -m 5 https://example.com` debe fallar.
5. **Copiar el bundle** desde su equipo: `scp dist/zt-nms-0.2.0-offline.tar.gz* usuario@<ip-vm>:~`.
6. **Instalar**: pasos de la sección 2. Anote la contraseña temporal si usó `--non-interactive`.
7. **Verificar** desde su navegador: `http://<ip-vm>:8480/` → ingreso y cambio de contraseña; crear un usuario
   de cada rol y entrar con cada uno (lectura no ve *Usuarios* ni puede subir documentos); subir y descargar un
   documento; *Acerca de* muestra la versión y "migraciones al día"; `curl http://<ip-vm>:8480/health/ready`.
8. **Probar la actualización**: copie un bundle más nuevo, ejecute `sudo ./install.sh` desde él y confirme que
   usuarios y documentos siguen ahí, que *Acerca de* muestra ambas versiones en el historial y que existe el
   respaldo en `/opt/zt-nms/backups/`.
9. Para repetir desde cero: *Rollback* al snapshot `limpia-con-docker`.
