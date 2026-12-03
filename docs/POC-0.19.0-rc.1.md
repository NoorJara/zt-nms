# Candidata de PoC 0.19.0-rc.1 (2026-12-03)

## Dictámenes

| Revisor | VM piloto sin equipos reales | Equipos reales |
|---|---|---|
| Codex (funcional) | **Con observaciones** | **No aprobada** |
| Antigravity (seguridad y riesgo operacional) | **Aprobada con observaciones** | **No aprobada** |

Motivo común para equipos reales: con un nodo en contexto, el chat diagnostica **ese** nodo aunque la pregunta nombre otro, y
abre sesión en su línea de consola. Además, la credencial SAFE llega al login antes de verificar el equipo.
Informes completos: `dist/proofs/poc-rc1/revision/{codex,agy}-informe.md` (fuera de Git).

## Instalable

- Ruta: `/home/macjara/zt-nms/dist/zt-nms-0.19.0-rc.1-offline.tar.gz` (más su `.sha256`) · 1.102.581.822 bytes.
- SHA-256: `0678fd80964d1c3e0757a7aeb57bb73a5a215268059668eefb50ba0156844b9f`
- Commit `4d48c64` (código igual a `d1f97d7`). Sin tag; el árbol sigue en 0.18.0 y la versión del paquete la fija
  `make bundle VERSION=0.19.0-rc.1`. El paquete certificado `v0.18.0` se conserva sin cambios.

### Instalar en la VM piloto (Docker y Compose; sin internet; sin GPU)

```bash
# copiar el .tar.gz y su .sha256 a la misma carpeta
echo "0678fd80964d1c3e0757a7aeb57bb73a5a215268059668eefb50ba0156844b9f  zt-nms-0.19.0-rc.1-offline.tar.gz" | sha256sum -c
tar -xzf zt-nms-0.19.0-rc.1-offline.tar.gz && cd zt-nms-0.19.0-rc.1
sudo ./install.sh --web-bind <IP de gestión de la VM>     # o --https-proxy (INSTALL.md, «Acceso web»)
curl http://<IP>:8480/health/ready                        # "version":"0.19.0-rc.1"
```
El instalador imprime una contraseña temporal de `admin`. El modelo de IA queda desactivado. Detalle: `INSTALL.md` del paquete.

## Entorno ensayado desde el paquete

Servidor aislado `zt-test-poc-dind` (Docker en Docker, sin internet) con simuladores. Los equipos son sintéticos.
**HTTP sin cifrar** en la red local mediante `zt-test-poc-web` (reenvío en un solo sentido). Para retirarlo:
`docker rm -f zt-test-poc-web`.

**Primer enlace:** <http://192.168.0.222:8499/m/discovery/nodes/new>

Usuarios `operador`, `admin` y `lector`; contraseñas en `dist/proofs/poc-rc1/env/accesos.json` (modo 600).

### Primer recorrido

1. **Alta por IP** (operador), enlace anterior: IP `172.31.10.18`, sitio `ZPOC01`, SNMP `lab-huawei`, «Probar credenciales».
   Con `lab-mala` el mensaje es «Sin respuesta». Repetir la IP `172.31.10.11` da «Ya existe un nodo».
2. **CLI**: SSH, Telnet y «Sin CLI» en el mismo formulario. Ya cargados: [Telnet con clave rechazada](http://192.168.0.222:8499/inventory/nodes/8),
   [puerto CLI cerrado](http://192.168.0.222:8499/inventory/nodes/2), [SSH con identidad aceptada](http://192.168.0.222:8499/inventory/nodes/3).
3. **Consola SAFE**: [correcta, Telnet 2001](http://192.168.0.222:8499/inventory/nodes/10#consola),
   [credencial pendiente](http://192.168.0.222:8499/inventory/nodes/11#consola),
   [responde otro equipo](http://192.168.0.222:8499/inventory/nodes/12#consola). Crear un servidor escribiendo su dirección exige `admin`.
4. **Ingreso masivo**: [nuevos](http://192.168.0.222:8499/m/discovery/bulk) y
   [actualizar](http://192.168.0.222:8499/m/discovery/bulk?mode=update). Planillas usadas: `dist/proofs/poc-rc1/web/planillas/`.
5. **Monitoreo**: [muestra de CPU](http://192.168.0.222:8499/inventory/nodes/10/data/instance?category=base&instance=CXP%202&range=24h),
   [alarma 86 y su diagnóstico](http://192.168.0.222:8499/m/alerting/alert/86) (ya resuelta: la gestión volvió al reiniciar), [asistente sobre la alarma 78, abierta](http://192.168.0.222:8499/m/ai/assistant?alerta=78),
   [salud](http://192.168.0.222:8499/m/selfhealth/) (admin).

Para ver otra vez una alarma de nodo sin respuesta, quitar la IP del simulador (vuelve al reiniciarlo):
`docker exec zt-test-poc-dind docker exec zt-lab-snmpsim ip addr del 172.31.10.104/24 dev eth0`.

Líneas del simulador: 2001 → `C1-24-XXX`, 2002 → `C4-11-WWW`, 2004 → `C5-30-VVV`; servidor `SAFE-LAB`.

**Primera muestra nueva:** nodo `C1-24-XXX` (172.31.10.104), ítem `cpu.usage` «CXP 2», **23 %**,
**2026-12-03 06:23:42 UTC** (35 s después de activar, 06:23:07). La política automática había activado antes el ítem
(06:21:57) sin llegar a tomar muestra; el operador lo desactivó y lo volvió a activar.

## Modelo en CPU (opcional)

- Pesos: `farbodtavakkoli/OTel-LLM-1.7B-IT`, revisión `ed962dbe0fe7324a05f5e8ffca9d0a776a301570` (apache-2.0; base declarada
  `Qwen/Qwen3-1.7B`). El SHA-256 de ambos `.bin` coincide con el publicado y difiere del Qwen3 base.
- Convertido sin red a GGUF Q4_K_M (SHA-256 `7e65fbb2be04f87ea6ea18b6bf83aaaa13f8e74a9754f3b3ed32f84a857d04f8`), Ollama
  0.40.13, solo CPU, en `zt-llm-poc` (detenido). No viaja en el paquete.

Pregunta: **«¿Qué reviso primero para esta sesión BGP caída?»** (alarma sintética 78). Pasaje (guía sintética A, ATN 910C-B):

> 1. Revise el estado del vecino BGP con "display bgp peer", porque el estado actual indica en qué fase quedó la sesión.
> 2. Verifique que la dirección del vecino sea alcanzable desde la interfaz de origen con un ping…
> 3. Compare el número de sistema autónomo configurado en ambos extremos…
> 4. Revise si un filtro de acceso bloquea el puerto TCP 179…

| Vía | Qué hizo | Tiempo | RAM del modelo (máx. muestreada) | ¿Se sostiene con la guía? |
|---|---|---|---|---|
| Reglas | Paso 1 como «revisa primero», los otros 3 a la vista, cita guía y sección | 0,04 s (petición) | no aplica; la de ZT-NMS no se midió | Sí |
| Modelo dentro de ZT-NMS | El modelo solo podía priorizar; mantuvo el orden de la guía; el texto visible es el mismo | 80 s (70 s la llamada) | 1,87 GiB | Sí (no redactó nada) |
| «Analizar con IA» | Una frase del modelo, descartada por ZT-NMS por no estar respaldada | 82 s | 1,87 GiB | No quedó texto del modelo |
| Redacción directa | Repitió el paso 1 literal, **sin cita** | 28,5 s (hilos automáticos); 6,5 s (8 hilos, con carga) | 1,81 / 1,79 GiB | Sí, ese paso |

La redacción directa usa otro prompt: los tiempos no comparan motores. Con la pregunta **«¿Cuál fue la causa?»** la redacción
directa **inventó una causa con las tres guías** (correcta, de otro modelo e insuficiente), no citó en ninguna respuesta y con la
guía de Cisco propuso su comando para un Huawei. ZT-NMS descartó la guía de Cisco y declaró la falta de documentación.

**Sin medir:** pico real de RAM (solo muestreo de `docker stats`), RAM en modo Reglas, calidad de OTel-Embedding-34M (no
probado), tiempos en la VM piloto. Los tiempos del modelo varían mucho con los hilos y la carga de esta máquina.
**Recomendación:** mantener «Sin modelo» en la PoC.

## Verificado, pendiente en la VM piloto y pendiente con hardware

| Comprobado en laboratorio desde el paquete | Pendiente en la VM piloto | Requiere equipos reales |
|---|---|---|
| Instalación limpia, respaldo y restauración; actualización desde 0.18.0 | Instalación en la VM, con `--web-bind` o `--https-proxy` (no ensayados en esta candidata) | SNMP, SSH y Telnet de cada fabricante |
| Revisión en ejecución, `/health/ready`, recolector, dos reinicios completos con datos conservados | Reinicio de la VM, recursos y disco, zona horaria | Servidor de consolas: líneas, cierre de sesión, SSH con huella |
| Alta, CLI, consola por Telnet, CSV/Excel, muestra, alarma, diagnóstico, salud | Revisión visual del usuario, escritorio y móvil | Traps reales (`zt-trapd` solo se vio sano) |
| Guardar e importar sin sesiones en las líneas que escuchan (2001–2004, 7001–7002) | Retorno de la candidata a 0.18.0 (no ensayado) | Alias DNS e IP del servidor de consolas |

Las redes de los simuladores se conectaron a mano a los servicios: es solo del ensayo. En las líneas 21xx/71xx el simulador no
escucha, así que ahí no se puede demostrar que no hubo intento. La evidencia entregada a los revisores no incluía el registro de
sesiones; se conservó después en `dist/proofs/poc-rc1/env/consola-simulada.log`.

## Pendientes (sin corregir)

**Funcional pendiente: alta por hostname/FQDN.** Hoy solo se admite IP («Dirección IP inválida»).

| Gravedad | Pantalla | Acción | Efecto observado |
|---|---|---|---|
| Alta | Asistente con nodo en contexto | «Diagnostica OTRO ahora» | Diagnostica el nodo del contexto y abre su consola |
| Media | Asistente | Diagnosticar un nodo nunca identificado | «no autorizado por el perfil», sin decir qué hacer |
| Media | Asistente | Credencial SAFE pendiente | «consola SAFE: no configurado» |
| Media | Móvil 390 px | Ficha del nodo / alarma | Desborde de 236 px / 27 px |
| Media | Importar | Repetir el archivo | Duplicados muestran «sin consola» aunque la tengan |
| Baja | Alta y credenciales | Rol operador | No crea credenciales ni servidor de consola, ni acepta clave SSH |
| Baja | Alta / ficha | SNMP sin respuesta | Comunidad errónea e inaccesible, mismo mensaje; CLI muestra `[Errno 111]` |
| Baja | Alarma | Abrir | Texto crudo `snmp_silent`, `CRITICAL` |
| Baja | Excel | Encabezados de consola propios | No se asignan solos («Más columnas») |
| Baja | Importar / actualizar | Resultado | «en 1 nodos», «3 se actualizará» |
| Baja | Asistente | Paso de comparar el AS | Marcado «implica intervenir» |

Seguridad (Antigravity): web en `0.0.0.0` sin cifrar si no se indica opción; un operador puede cambiar el nombre que autoriza
una línea; consola por SSH sin ensayar y sin pre-observación de huella; línea retenida 600 s si no se confirma el cierre; títulos
de documentos y alarmas y nombres de nodo, sitio e interfaz llegan al modelo sin filtrar; detección de instrucciones por patrones.
