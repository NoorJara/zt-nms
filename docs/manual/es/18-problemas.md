# 18 · Resolución de problemas

**Objetivo.** Encontrar rápido la causa de los problemas más comunes.
**Permisos.** Operador para la web; acceso al servidor para los comandos `docker compose`.

Los comandos se ejecutan en `/opt/zt-nms` del servidor.

## Instalación y servicios

| Síntoma | Qué revisar |
|---|---|
| `install.sh` dice que el puerto está en uso | Otro servicio usa 8480: instale con `--web-port 8580` |
| `zt-api` no queda sano | `docker compose -p zt-nms logs zt-migrate zt-api`; `GET /health/ready` muestra qué falla |
| `zt-db` tarda en quedar sano la primera vez | La primera inicialización es lenta: el sistema espera hasta unos 5 minutos antes de darla por fallida |
| «Error de módulos» al iniciar | Un nombre inválido en `ZTNMS_MODULES` del `.env` |
| La web muestra una versión vieja | La instalación no se actualizó: repita la instalación con la versión nueva |
| No veo el selector de idioma | La versión instalada es anterior a 0.20.0 |

## Equipos y datos

| Síntoma | Qué revisar |
|---|---|
| Un equipo no se identifica | Credencial SNMP, alcance de red, SNMP permitido desde la IP del servidor ([06](06-descubrimiento.md)) |
| Sin vecinos LLDP | Se leen por CLI: método, credencial e identidad SSH aceptada ([04](04-credenciales.md)) |
| Marqué ítems y no hay datos | Falta **Revisar selección** y **Activar monitoreo de N ítems** ([07](07-monitoreo.md)) |
| Gráficos vacíos | **Sistema → Salud**: último trabajo útil y próximo sondeo previsto |
| Traps «rechazados» | Comunidad no marcada «para traps» u origen desconocido ([11](11-traps.md)) |
| Una alerta no se cierra | No hay evidencia de recuperación; el silencio no la cierra ([10](10-alertas.md)) |

## Documentos y MIBs

| Síntoma | Qué revisar |
|---|---|
| Un documento queda «extrayendo…» mucho tiempo | Los PDF grandes o escaneados tardan (OCR, segundos por página): `docker compose -p zt-nms logs zt-worker` |
| Un documento queda en «error» | El detalle dice el motivo (PDF protegido, archivo dañado…): **Volver a extraer el texto** |
| Una MIB de vendor «falta dependencia» | Importe el módulo indicado; los que lo esperaban se recompilan solos |

## Respaldo

| Síntoma | Qué revisar |
|---|---|
| **Respaldos** dice que el servicio no responde | `docker compose -p zt-nms ps zt-backup` y `logs zt-backup` |
| El directorio no es escribible | `sudo chown 1000:1000 /opt/zt-nms/backups` |

## Acceso

| Síntoma | Qué revisar |
|---|---|
| Olvidé la contraseña del administrador | Otro administrador la restablece; si no hay ninguno: `docker compose -p zt-nms run --rm --no-deps -T zt-migrate create-admin --username admin2` |
| Mi sesión se cierra | Con proxy HTTPS la cookie es `Secure`: acceda por HTTPS |

## Si nada de esto resuelve

Reúna la versión (pie de página o **Sistema → Acerca de**), el motivo que muestra la ficha del nodo y los registros del servicio
(`docker compose -p zt-nms logs <servicio>`), y abra una incidencia en el repositorio **sin pegar claves, comunidades ni datos de su red**.

## Enlaces

- Anterior: [17 · Respaldos](17-respaldos.md) · Siguiente: [19 · Casos prácticos](19-casos.md) · Detalle de instalación: [INSTALL.md](../../INSTALL.md)
