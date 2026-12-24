# 17 · Respaldos y restauración

**Objetivo.** Poder recuperar zt-nms si el servidor se pierde o una actualización sale mal.
**Permisos.** Administrador (pantalla **Respaldos**); acceso de superusuario al servidor para restaurar.
**Requisitos.** Un destino **dentro de su red** para copiar los respaldos, y guardar el `.env` junto con ellos.

> Un respaldo guarda los datos y el `.env` guarda **la clave que los descifra** (`ZTNMS_SECRET_KEY`). Sin esa clave las credenciales
> de un respaldo no se pueden leer. Guárdelos juntos y fuera del servidor.

## Respaldos programados

El servicio `zt-backup` hace un `pg_dump` diario de **toda la base** (usuarios, inventario, credenciales cifradas, documentos, MIBs
importadas, auditoría) en `/opt/zt-nms/backups/` y conserva los últimos N correctos. **Sistema → Respaldos** muestra el estado y
permite **Respaldar ahora**.

| Variable | Por defecto | Qué hace |
|---|---|---|
| `ZTNMS_BACKUP_TIME` | `02:30` | Hora del respaldo diario (HH:MM) |
| `ZTNMS_TZ` | `UTC` | Zona horaria de esa hora (por ejemplo `America/Santiago`) |
| `ZTNMS_BACKUP_KEEP` | `7` | Respaldos correctos que se conservan |
| `ZTNMS_BACKUP_DIR` | `./backups` | Directorio del servidor (escribible por el uid 1000) |

Aplique los cambios con `docker compose -p zt-nms up -d`. Los respaldos que hace `install.sh` antes de cada actualización
(`ztnms-<versión>-<fecha>.dump`) nunca se borran solos.

![Sistema → Respaldos](../../capturas/demo-presentacion/respaldos-es.png)
*Figura 1. Sistema → Respaldos: horario, último respaldo correcto, **Respaldar ahora** y las últimas ejecuciones con su estado
(«correcto» o eliminado por retención).*

## Restaurar

Reemplaza la base actual por la del respaldo; pide escribir `RESTAURAR`:

```bash
cd /opt/zt-nms
sudo ./packaging/zt-restore.sh backups/zt-backup-20261111-023000-12-scheduled.dump
```

Detiene la aplicación, recrea la base, restaura y vuelve a iniciar. Si el respaldo es de una versión anterior, las migraciones lo
actualizan solas. Requiere la **misma** `ZTNMS_SECRET_KEY` con la que se hizo el respaldo.

## Recuperar en un servidor nuevo

```bash
sudo mkdir -p /opt/zt-nms && sudo cp .env /opt/zt-nms/.env        # el .env del servidor original
tar xzf zt-nms-X.Y.Z-offline.tar.gz && cd zt-nms-X.Y.Z && sudo ./install.sh   # conserva ese .env
cd /opt/zt-nms && sudo ./packaging/zt-restore.sh /ruta/al/respaldo.dump
```

## Resultado esperado

Tras restaurar, los usuarios, nodos, credenciales y el historial son los del respaldo, y los servicios quedan sanos.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| **Respaldos** dice que el servicio no responde | `docker compose -p zt-nms ps zt-backup` y `logs zt-backup` |
| **Respaldos** dice que el directorio no es escribible | `sudo chown 1000:1000 /opt/zt-nms/backups` (o el de `ZTNMS_BACKUP_DIR`) |
| Las credenciales no se leen tras restaurar | La `ZTNMS_SECRET_KEY` del `.env` no es la del respaldo |
| El respaldo solo está en el mismo disco | No protege ante la pérdida del servidor: cópielo a otro destino |

## Enlaces

- Anterior: [16 · Salud](16-salud.md) · Siguiente: [18 · Resolución de problemas](18-problemas.md) · Detalle completo: [INSTALL.md](../../INSTALL.md), sección 6
