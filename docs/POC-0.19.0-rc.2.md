# Candidata de PoC 0.19.0-rc.2 (2026-12-04)

Para **revisión web en una VM aislada con simuladores**. Autorizada por el usuario aceptando las limitaciones conocidas de las
consultas históricas. **No aprobada para equipos reales.** Sin tag, push ni despliegue en `:8480`.

## Instalable

- Ruta: `/home/macjara/zt-nms/dist/zt-nms-0.19.0-rc.2-offline.tar.gz` (más su `.sha256`) · 1.102.612.446 bytes.
- SHA-256: `e7b97ef7f32d0d30fc3869f806cfc281da9d2db72ee590a373038d9093c96161`
- Código: commit `3c7e426` (el `MANIFEST.json` lo declara). La rc.1 se conserva sin cambios.
- Pruebas: suite sobre `3c7e426` en base limpia, **1710 pasadas, 0 fallidas, 7 omitidas**. Del paquete: **instalación limpia
  PASS** (con respaldo y restauración) y **actualización desde 0.18.0 PASS** (datos y credenciales conservados). Registros en
  `dist/proofs/poc-rc2/paquete/`. **No ensayado:** retorno a 0.18.0, reinicio de la VM, `--https-proxy`.

```bash
echo "e7b97ef7f32d0d30fc3869f806cfc281da9d2db72ee590a373038d9093c96161  zt-nms-0.19.0-rc.2-offline.tar.gz" | sha256sum -c
tar -xzf zt-nms-0.19.0-rc.2-offline.tar.gz && cd zt-nms-0.19.0-rc.2
sudo ./install.sh --web-bind <IP de gestión de la VM>     # o --https-proxy (INSTALL.md, «Acceso web»)
curl http://<IP>:8480/health/ready                        # "version":"0.19.0-rc.2"
```

## Dictámenes sobre `3c7e426`

| Revisor | Defecto de selección de destino | Candidata en laboratorio | Equipos reales |
|---|---|---|---|
| Codex (funcional) | **No cerrado** | **No aprobada** | No aprobada |
| Antigravity (seguridad y riesgo) | Cerrado | Aprobada con observaciones | No aprobada |

Ninguno encontró una sesión abierta sin confirmación. El «no cerrado» de Codex es por las consultas históricas de abajo.
Informes: `dist/proofs/poc-rc2/3c7e426/revision/`. El paquete en sí no tuvo una revisión aparte.

## Limitaciones conocidas de las consultas históricas (solo lectura, aceptadas para esta PoC)

**Antes de dar por buena una respuesta histórica, lea dos líneas: «Alcance:» (nodo) y «Episodio consultado: alarma #N» (alarma
y hora).** Si no son los que preguntó, la respuesta no es sobre su pregunta.

**Ejemplo «el SW».** Hay un equipo llamado `SW` y usted está en la ficha de `C1-24-XXX`. Pregunta: «¿Se intentó por consola en
el SW antes?». El chat **no reconoce `SW`** (artículo + nombre de una o dos letras) y responde por `C1-24-XXX`: verá
«Alcance: Equipo C1-24-XXX». Pregunte entonces «¿Se intentó por consola en SW?» (sin «el») o abra la alarma de `SW`.
(Reproducido en el intérprete; el equipo `SW` no está cargado en el entorno de revisión.)

Otras: con un equipo y sin alarma seleccionada, «ese episodio» toma su último episodio; «alarma #antigua de A o en A» responde
solo la antigua; si una parte de la pregunta se contradice no se responde ninguna; «ni SW» y «en este caso» piden precisión de
más. El selector explícito de episodio queda en el roadmap.

## Entorno de revisión

Servidor aislado `zt-test-poc2-dind` (Docker en Docker, sin internet), instalado **solo desde el paquete** con `--web-bind`, y
simuladores dentro. Equipos sintéticos. **HTTP sin cifrar** en la red local por `zt-test-poc2-web` (reenvío en un solo
sentido). Comprobado desde esta VM; falta que usted lo abra desde otra máquina. Retirar: `docker rm -f zt-test-poc2-web`.
`/health/ready` responde `"version":"0.19.0-rc.2"`.

Usuarios `operador`, `admin`, `lector`; contraseñas en `dist/proofs/poc-rc2/env/accesos.json` (modo 600).

### Primer recorrido (rol `operador`)

**Primer enlace:** <http://192.168.0.222:8498/m/discovery/nodes/new>

1. IP `172.31.10.18` · sitio `ZPOC01` · perfil SNMP `lab-huawei` · método CLI «sin CLI» · «Agregar e incorporar».
2. Esperar cerca de un minuto y recargar la ficha (descubrimiento).
3. Catálogo del nodo → «Base»: la política automática ya activa los recomendados. Para elegir usted: «Desactivar la categoría»,
   marcar `cpu.usage` en una instancia, «Guardar selección».
4. Datos del nodo → la instancia elegida → primera muestra.

### Muestra registrada en el ensayo

Nodo `172.31.10.11` (NetEngine 8000 M8; sysName sintético `<private>`), ítem `cpu.usage` «NetEngine 8000 M8 frame»:
**58 % el 2026-12-05 02:26:39 UTC**, 19 s después de guardar la selección (02:26:20). Antes había una muestra de la política
automática (02:25:35). Horas según el reloj de esta VM.

### Enlaces para revisar

| Qué | Enlace | Rol |
|---|---|---|
| SSH: identidad pendiente («Acceso CLI y consola de solo lectura» → confiar) | <http://192.168.0.222:8498/inventory/nodes/3> | `admin` para aceptar |
| Telnet | <http://192.168.0.222:8498/inventory/nodes/4> | `operador` |
| Consola SAFE (servidor `SAFE-LAB`, línea 2001, `C1-24-XXX`) | <http://192.168.0.222:8498/inventory/nodes/5#consola> | `operador`; crear un servidor exige `admin` |
| Alarma 71 y diagnóstico automático por consola | <http://192.168.0.222:8498/m/alerting/alert/71> | `operador` |
| Chat: escribir «Diagnostica ahora» y confirmar el botón | <http://192.168.0.222:8498/m/ai/assistant?nodo=5> | `operador` |
| Chat histórico: «¿Se intentó por consola?» | <http://192.168.0.222:8498/m/ai/assistant?alerta=71> | `operador` |
| Importación masiva, nodos nuevos | <http://192.168.0.222:8498/m/discovery/bulk> | `operador` |
| Importación masiva, actualizar | <http://192.168.0.222:8498/m/discovery/bulk?mode=update> | `operador` |

Planilla sintética para «nodos nuevos» (`dist/proofs/poc-rc2/web/planillas/nuevos.csv`; la vista previa dio 3 por agregar):

```csv
ip_gestion,sitio,nodo,servidor_consola,puerto_linea,protocolo_consola,credencial_safe
198.18.20.1,ZPOC02,CSV-CON-CONSOLA,SAFE-LAB,2101,telnet,lab-cli
198.18.20.2,ZPOC02,CSV-PENDIENTE,SAFE-LAB,2102,telnet,
198.18.20.3,ZPOC02,CSV-SIN-CONSOLA,,,,
```

Use «Solo crear los nodos (sin discovery)»: esas IP no existen. Las líneas 21xx no escuchan en el simulador.

La gestión de `C1-24-XXX` quedó **cortada a propósito** (alarma 71 abierta). Se restablece reiniciando el simulador:
`docker exec zt-test-poc2-dind docker restart zt-lab-snmpsim`.

### Comprobado en el chat de la rc.2

Escribir y preguntar por la historia: el registro de la consola simulada no cambió (7 líneas antes y después). Confirmar con
doble clic: una sesión en la línea 2001.

## Pendientes

Funcional: alta por hostname/FQDN; selector explícito de episodio; salto anterior por LLDP o descripción. Un nodo nunca
identificado responde «consola SAFE: no autorizado por el perfil» (observado otra vez). Los demás pendientes de la
[rc.1](POC-0.19.0-rc.1.md#pendientes-sin-corregir) que no sean la selección de destino del chat y las observaciones de los
revisores (permisos y auditoría de herramientas MCP, texto externo, credencial SAFE enviada antes de verificar el equipo, Telnet
en claro) siguen sin corregir. Nada se probó con equipos ni servidores de consola reales.
