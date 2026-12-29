# Notas de actualización por versión

Historial de lo que cambió para quien **actualiza** desde cada versión (migraciones, módulos y variables nuevas, cambios de
comportamiento y cómo volver atrás). Es referencia para depurar un caso raro: la guía vigente es [INSTALL.md](INSTALL.md).
Las menciones a ADR remiten a [DECISIONS.md](DECISIONS.md); `make ...` son comandos del entorno de desarrollo.

- desde 0.3.0: los documentos subidos antes se procesan solos (texto, OCR) y quedan buscables; si
  `ZTNMS_DOCS_MAX_MB` seguía en 50 (valor anterior de fábrica) pasa a 200; se agregan los servicios
  `zt-worker` y `zt-backup`.
- desde 0.4.0: migración 0009 (políticas, inventario descubierto, catálogo, candidatos, etapas); no hay módulos nuevos
  (`ZTNMS_MODULES` sigue igual) y las políticas por defecto se crean solas.

- desde 0.5.0: migración 0010 (credenciales CLI, vecinos LLDP, eventos, estado de nodos); módulos nuevos `cli`,
  `topology` y `validators`: si `ZTNMS_MODULES` seguía en el valor de fábrica de 0.4.0 el instalador lo actualiza solo
  a `about,snmp,discovery,mibdb,cli,topology,validators`; si lo personalizó, se respeta y se informa. Para usar la
  CLI: Credenciales CLI (pestaña «CLI») y el método por sitio o nodo. Los nodos existentes aparecen «sin monitorear»
  hasta el primer chequeo (≤ 5 min). **La CLI solo lee** (`display`/`show` de la lista permitida del perfil); Telnet
  viaja en texto plano. (Las claves SSH se verifican desde la migración 0028: ver «Identidad SSH» más abajo.)

- desde 0.6.0: migración 0011 (pool de credenciales CLI): la credencial CLI única de cada nodo, sitio y la por defecto pasa a la
  posición 1 de su lista; no hay módulos nuevos. Pestaña «Topología» (grafo LLDP). El alta de nodo pide solo la community v2c.

- desde 0.7.0: migración 0012 (series de tiempo: `sample`, `sample_status`, agregado `sample_1h`, últimos valores, ciclos del poller) y
  módulo nuevo `poller` + servicio `zt-poller` (si `ZTNMS_MODULES` seguía en el valor de fábrica de 0.6.0 el instalador agrega `poller`;
  si lo personalizó, agréguelo a mano). **El catálogo pasa a modo «automático» por defecto:** al terminar un discovery (y en cada
  re-discovery) se activan solos los ítems recomendados; lo que usted haya desactivado a mano no se reactiva. Los datos se ven en
  «Ver datos recolectados» de cada nodo. Retención por `ZTNMS_RETENTION_RAW_DAYS` (30) y `ZTNMS_RETENTION_1H_DAYS` (365) (la purga la hace TimescaleDB; **Sistema → Salud** avisa si hay datos vencidos sin borrar desde hace más de 2 días o si un trabajo de retención o compresión lleva más de 2 días sin ejecutarse; en una base con muchas bases de datos de prueba los trabajos pueden quedarse sin procesos de fondo, límite `timescaledb.max_background_workers`, 16); varios pollers con
  `ZTNMS_POLLER_SHARD=<índice>/<total>` y, en el `.env` común, `ZTNMS_POLLER_SHARDS_TOTAL=<total>` para que el sistema espere un shard que aún no reportó.

- desde 0.8.0: migración 0013 (reglas, alertas, etiquetas y registro de eventos de solo anexado) y módulo nuevo `alerting` + servicio
  `zt-trapd` (si `ZTNMS_MODULES` seguía en el valor de fábrica de 0.7.0 el instalador agrega `alerting`; si lo personalizó, agréguelo a mano).
  - **Alertas:** pestaña «Alertas». Reglas por defecto en `alerts/default.yaml` (dentro de la imagen), editables por el admin (reglas
    propias globales, por nodo o por ítem). Se evalúan solas tras cada ronda del poller; se cierran solas al recuperarse (histéresis).
    Calibre los umbrales con su red real: los de fábrica salen de simulaciones.
  - **Traps v2c:** los equipos deben enviar al servidor, puerto UDP `ZTNMS_TRAP_HOST_PORT` (1162 por defecto; **162 en producción**).
    De la IP de un nodo registrado solo se acepta la community del **perfil SNMP que aplica a ese nodo** (propio, de su rol, de su sitio
    o por defecto) y solo si ese perfil está **marcado «para traps»** (hasta `v0.19.0` valía la de cualquier perfil marcado; si sus
    equipos envían traps con otra community que la de consulta, con esta regla quedan rechazados). El resto queda como evento
    «rechazado» (con límite por minuto). Para ráfagas grandes suba el buffer UDP del servidor: `sysctl -w net.core.rmem_max=8388608`.
  - **ntfy (opcional):** defina `ZTNMS_NTFY_URL` y `ZTNMS_NTFY_TOPIC` (y `ZTNMS_NTFY_TOKEN` si su servidor lo pide) en `.env`; envía solo el
    conteo de alertas por severidad, sin nombres. Con datos reales use **solo un servidor ntfy dentro de su red**: uno externo, como
    ntfy.sh, recibe esos avisos aunque tenga token (el token solo limita quién los lee). Sin esas variables no se envía nada.

- desde 0.9.0 (M8, ADR-037/040/041): migraciones 0014 a 0018 (POPs, tipos y reglas de nemónico, carga de Excel, trabajos de importación,
  enlaces inferidos). **No hay módulo nuevo**: `ZTNMS_MODULES` no cambia. Variables nuevas (opcionales, ver `.env.example`):
  `ZTNMS_IMPORT_MAX_MB` (20), `ZTNMS_IMPORT_MAX_ROWS` (50000), `ZTNMS_IMPORT_DISCOVERY_CONCURRENCY` (5), `ZTNMS_DESCRIPTOR_PATTERN`,
  `ZTNMS_DESCRIPTOR_FIELDS`, `ZTNMS_DESCRIPTOR_EVERY_S`.
  - **POPs:** un sitio es un POP con un **nemónico único** (`ZZ901`); los sitios que ya existían reciben uno provisional (derivado del
    nombre, marcado «provisional»: confírmelo o corríjalo en «POPs»). Tipos de sitio editables (RE, POP, NOC, DATACENTER, CORE, …).
    API `/api/v1/pops` (y `/api/v1/sites`, el nombre anterior).
  - **Importar desde Excel (.xlsx):** «Alta masiva» → suba el archivo (no se guarda) → asigne columnas (no existe «community»: las credenciales
    SNMP se eligen aparte) → vista previa obligatoria (POPs nuevos, nodos nuevos, ya existentes, conflictos) → confirmar. Corre en segundo
    plano con avance; «lanzar el discovery» es opcional y va escalonado (`ZTNMS_IMPORT_DISCOVERY_CONCURRENCY` a la vez). Las reglas que
    sacan el nemónico del hostname son datos editables en «POPs → Reglas de nemónico». Medición con 10.000 filas: `docs/bench/import-m8.md`.
  - **Nodos sin LLDP:** si la descripción de una interfaz nombra el nemónico de un POP conocido, se dibuja un enlace «inferido» (violeta,
    confianza menor que LLDP); desaparece en cuanto el nodo aprende vecinos LLDP.
  - `make check-env` (desarrollo) compara `ZTNMS_MODULES` con la lista de fábrica sin tocar el `.env`.

- M9 (Self-Health, ADR-042): migración 0020 y **módulo nuevo `selfhealth`** (pestaña «Sistema», `GET /api/v1/system/health`, nodo interno
  `zt-nms-self`). La lista de fábrica de `ZTNMS_MODULES` pasa a `about,snmp,discovery,mibdb,cli,topology,selfhealth,validators,poller,alerting`:
  si la suya seguía en el valor de la versión anterior el instalador la actualiza solo; si la personalizó, agregue `selfhealth` a mano
  (en desarrollo, `make check-env` imprime la línea exacta). El colector corre en el servicio `zt-worker` cada minuto y escribe en las mismas
  series que los nodos; `zt-trapd` guarda sus contadores por minuto en la tabla `system_stat`. El nodo `zt-nms-self` no es un nodo de red: no
  aparece en listas, conteos, exportaciones ni topología.

- **0.15.0 (M13–M15, ADR-081/082):** migraciones **0036** (motor del asistente elegido desde la web, clave cifrada con
  `ZTNMS_SECRET_KEY`) y **0037** (tablas `legacy_*` de la migración desde Zabbix/PRTG); el instalador las aplica solo. **El módulo
  `ai` entra en la lista de fábrica** de `ZTNMS_MODULES` (`...,alerting,ai`): si su `.env` conservaba el valor por defecto de 0.13–0.14 el
  instalador lo actualiza; si lo personalizó, agregue `ai` a mano (`make check-env` imprime la línea). Sin modelo el asistente responde con
  reglas. Variables nuevas (opcionales): `ZTNMS_AI_BRIEFING_ON_LOGIN` (resumen de inicio tras el login, `true` por defecto) y las de
  `ZTNMS_AI_*` ya existentes; el motor del modelo (sin modelo, Ollama o API de Anthropic) se elige desde Asistente → «Configurar el motor del
  modelo» (solo admin), y esa configuración sustituye a las variables. **Con la API de Anthropic, o un Ollama fuera de su red, la pregunta y la evidencia (datos reales) salen de la red**; ver `LAB.md`, «Datos de la red real». `ztnms check-secrets` cuenta también la clave del motor.

- M12 (fuentes de datos externas, ADR-045): migración 0023 y **módulo nuevo `datasources`** (pestaña «Fuentes de datos», solo admin; secciones de
  transporte en el POP y en el nodo). La lista de fábrica de `ZTNMS_MODULES` pasa a
  `about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting`: si la suya seguía en el valor de la versión anterior el
  instalador la actualiza solo; si la personalizó, agregue `datasources` a mano (en desarrollo, `make check-env` imprime la línea exacta). La fuente
  Neo4j **se configura desde la web** (URI, usuario, contraseña, mapa de esquema); no hay variables `ZTNMS_NEO4J_*`. zt-nms solo lee. Sin fuentes
  configuradas nada cambia. La imagen incluye el driver `neo4j`; el servidor Neo4j es externo (no va en el compose del producto).

- Mapa de POPs (ADR-046): pestaña «Mapa» junto a «POPs». Variable nueva `ZTNMS_MAP_TILE_URL` (opcional; por defecto las teselas de OpenStreetMap, que
  descarga el navegador del operador: requiere internet **en ese navegador**, no en el servidor). Vacía = sin mapa base, solo los puntos; **con datos reales, vacía o con teselas propias**. La CSP permite
  imágenes solo de ese host. Sin migración.

- Simplificación de POP y Nodo (ADR-047): migración 0024 (`make migrate`). Quita los tipos de POP que nombraban un rol de equipo (core, agregación, RAN 4G/5G,
  transporte, acceso) **solo si ningún POP los usa** y deja los de sitio (R/E, POP, NOC, data center); y permite tipos de fuente de datos distintos de `neo4j`.
  El menú «Alta masiva» pasa a «Importar»; los nodos sin POP ya no se importan a un sitio `SIN-POP` (la vista previa los marca como inválidos). Los POP que ya
  existen con ese sitio de reserva no se tocan.
- **Telnet y consola SAFE piden autorización (ADR-111): migración 0047 (`make migrate`).** Tras actualizar, los nodos Telnet y
  las líneas SAFE **dejan de leerse** hasta que un administrador los autorice (0048 anula además las autorizaciones dadas con 0047; cambiar
  después la dirección, el puerto, la línea o las credenciales vuelve a pedirla) («CLI › Identidad SSH», sección «Telnet y consola
  SAFE por autorizar», en lote; o la ficha CLI del nodo). Si había una transición SSH activa, esos nodos pasan a «CLI pendiente
  de verificar».
  La migración 0049 agrega la compuerta de envío (`cli_send_gate`, vacía); no cambia datos.
  La 0050 completa esa protección. **Para volver atrás** desde 0049/0050, bajar las migraciones con los servicios
  detenidos. La aplicación usa un solo rol de base de datos (dueño de las tablas); separar roles no está previsto.
- **Identidad SSH de los equipos (auditoría #1, ADR-050; simplificada por ADR-070): migración 0028 (`make migrate`; tabla `ssh_host_key`).** zt-nms **no envía credenciales a un equipo cuya
  clave SSH no haya aceptado una persona**. Desde ADR-070 la aceptación es la habitual de la primera conexión (**«Confiar y continuar»**), sin teclear huellas. Qué pasa al actualizar:
  1. El SNMP de todos los nodos sigue igual. El CLI (consola, ítems por comando, LLDP) de los nodos SSH **queda «CLI pendiente de verificar»** hasta que se acepte su clave;
     LLDP queda pendiente por identidad y se reintenta solo al aceptarla, sin repetir el discovery SNMP.
  2. **Acepte las claves:** «CLI › Identidad SSH» (o desde el lote importado) muestra, por nodo, nombre, IP, puerto y huella con **«Confiar y continuar»** o **«Cancelar»**; se pueden revisar y aceptar
     **varios equipos a la vez** y «Leer las claves» trae las de los nodos que todavía no presentaron ninguna (conexión sin autenticar). «CLI › Acceso y credenciales de los nodos» crea o elige
     la credencial SNMP y la CLI y las aplica a muchos nodos antes de ese paso. La aceptación guarda el usuario y la fecha.
  3. No hay modo que envíe credenciales sin clave aceptada (la «transición» se retiró, ADR-111). Las huellas de un
     inventario pueden importarse en lote (CSV `ip_gestion,huella_sha256[,puerto]` o `known_hosts`).
  4. Si la clave de un equipo **ya aceptado cambia**, la sesión se detiene **antes de autenticar** (no se envía ninguna contraseña), se registra un evento y se abre una alerta (una por nodo y destino SSH);
     la pantalla de identidad la muestra aparte («Claves que cambiaron») con la huella anterior y la nueva, y un administrador la acepta **nodo por nodo** tras revisarla (nunca en lote). Telnet no tiene identidad que aceptar.

- **0.16.0 (ADR-083/084):** migración **0038** (reglas de traps del operador y sus recepciones); el instalador la aplica solo. Sin
  módulos ni variables nuevas. Cambian Inicio (un solo panel con tabla de fallas o actividad y el chat), la pantalla de alertas (filtros,
  historial y páginas) y Monitoreo → Alertas suma «Eventos y reglas de traps». Una regla nace inactiva. Las reglas se probaron con
  traps sintéticos, no con equipos reales.
  - **Inicio después del login:** las instalaciones que vienen de 0.14.0–0.15.4 suelen tener `ZTNMS_AI_BRIEFING_ON_LOGIN=true` en
    `.env` y el instalador lo conserva: tras ingresar se abre el resumen del asistente. Para abrir directamente Inicio, ponga
    `ZTNMS_AI_BRIEFING_ON_LOGIN=false` y ejecute `docker compose -p zt-nms up -d` en `/opt/zt-nms`.
  - **Volver a 0.15.4:** 0.15.4 **no arranca** sobre el esquema 0038. Con 0.16.0 todavía instalada, detenga la aplicación, baje la
    migración (borra las reglas de traps y su cuenta de recepciones; las alarmas ya creadas quedan) y ejecute el instalador del bundle
    0.15.4, que respalda la base antes de levantar:
    ```bash
    cd /opt/zt-nms
    docker compose -p zt-nms stop zt-api zt-worker zt-poller zt-trapd
    docker compose -p zt-nms run --rm --no-deps -T --entrypoint python zt-migrate -c \
      'from alembic import command; from ztnms.core.config import get_settings; from ztnms.core.migrations import alembic_config; command.downgrade(alembic_config(get_settings()), "0037")'
    cd /ruta/a/zt-nms-0.15.4 && sudo ./install.sh
    ```

- **0.17.0 (ADR-085):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`. En el chat de Inicio, con una
  alerta elegida, «¿qué pasó?» y «¿qué reviso primero y por qué?» responden qué se observó, qué recomienda la documentación cargada
  (frases literales con cita que abre la página o sección) y qué falta verificar. Sin documentos pertinentes lo dice y muestra solo la
  evidencia. Funciona sin modelo; con Ollama configurado, el modelo solo elige y ordena frases citadas. Probado con un documento
  sintético, no con manuales reales de óptica.
  - **Volver a 0.16.0:** no hay migración que bajar; ejecute el instalador del bundle 0.16.0, que respalda la base antes de levantar:
    ```bash
    cd /ruta/a/zt-nms-0.16.0 && sudo ./install.sh
    ```
  - **Desde 0.15.4 directamente** (sin pasar por 0.16.0): el instalador aplica la migración 0038 y valen las notas de 0.16.0,
    incluido el resumen al ingresar. **Volver a 0.15.4:** los mismos comandos de la nota de 0.16.0, ejecutados con 0.17.0
    todavía instalada (se borran las reglas de traps y su cuenta de recepciones).

- **0.18.0 (ADR-086/087):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`.
  - **Traps:** la lista y el detalle explican cada trap con las MIB cargadas al mostrarlo (también los ya guardados). Importe la MIB
    del fabricante en MIBs → Importar; sin definición exacta se muestra el OID y se dice. Desde un trap se abre la regla que lo vigila.
  - **Alarmas de regla:** muestran lo que la regla pedía al abrirse y qué recepciones contaron; las abiertas con una versión anterior
    muestran la regla actual y lo advierten.
  - **Chat:** con una alarma de trap separa trap, MIB, regla y documentación. «¿Qué reviso primero?» muestra una comprobación con su
    motivo y fuente y las demás plegadas; «¿y las demás?» las abre. Con Ollama, el modelo solo cambia el orden si la guía da prioridad.
  - Probado con MIB, traps y guía sintéticos, no con equipos ni manuales reales.
  - **Volver a 0.17.0:** no hay migración que bajar; ejecute el instalador del bundle 0.17.0, que respalda la base antes de levantar:
    ```bash
    cd /ruta/a/zt-nms-0.17.0 && sudo ./install.sh
    ```

- **0.20.0 (interfaz en inglés):** migración **0051** (columna `app_user.language`); no hay módulos ni variables nuevas y el
  instalador conserva el `.env`. Se actualiza desde 0.19.2 como siempre (`install.sh` respalda la base antes de migrar).
  - **Idiomas:** español (fuente) e inglés. Cada usuario elige el suyo en **Cuenta → Cambiar contraseña** y se guarda en su
    usuario; sin elección, cookie `ztnms_lang`, luego `Accept-Language`, luego español. Un idioma nuevo es solo un archivo
    `messages.po`. Texto de pantalla, mensajes de error de la API (`detail`) y textos de JavaScript se traducen; los datos que ya
    están en la base de datos (títulos de alertas abiertas, eventos, auditoría) y los datos de usuario **no** se traducen.
  - **Asistente de IA:** con un modelo configurado se le pide responder en el idioma de la interfaz y las comprobaciones que
    vigilan sus frases (cifras, causas, pasos fuera de la guía, afirmaciones sobre el presente) entienden inglés y español.
    Entender la *pregunta* en inglés es más limitado: los atajos que reconocen preguntas frecuentes están escritos para español.
  - **Volver a 0.19.2:** la columna nueva es opcional y 0.19.2 la ignora; no hace falta bajar la migración. Instale el bundle 0.19.2
    encima (respalda la base antes de levantar).

- **0.20.1 (corrección):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`. Se actualiza desde 0.20.0
  como siempre (`install.sh` respalda la base antes de migrar).
  - **Sesión vencida con la pestaña abierta:** al volver a ingresar ya no se llega a una página sin estilos con solo enlaces de texto.
    Antes, los paneles de fondo de Inicio (y otras tablas que se refrescan solas) pedían su contenido con la sesión vencida y el
    servidor mandaba a ingresar «de vuelta» a ese fragmento de HTML (`/ui/home/panels`). Ahora se vuelve a la página que hizo la
    petición, con sus filtros, y nunca a una ruta de fragmentos, archivos estáticos o API.
  - **Volver a 0.20.0:** no hay migración que bajar; ejecute el instalador del bundle 0.20.0 encima.

- **0.20.2 (corrección de traducción):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`. Se actualiza
  desde 0.20.1 como siempre (`install.sh` respalda la base antes de migrar).
  - **Interfaz en inglés:** se traducen los estados «completo/parcial» (MIBs, recorrido del catálogo, evento), «programado»,
    «correcto», «pendiente», «en curso» (Respaldos), «modo de catálogo de fábrica/global/del sitio/del rol/del nodo», la barra
    «Encontrados · elegidos · por activar», la categoría «Environment», los nombres de las capacidades de «Qué monitorear», los
    nombres de series del asistente, los períodos del resumen de turno y los rótulos de los gráficos pequeños de Salud.
  - **Volver a 0.20.1:** no hay migración que bajar; ejecute el instalador del bundle 0.20.1 encima.
- **0.20.3 (corrección de traducción):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`. Se actualiza
  desde 0.20.2 como siempre (`install.sh` respalda la base antes de migrar).
  - **Interfaz en inglés:** las respuestas del asistente operacional (resumen, hallazgos, notas, «Referencias», «Otros hallazgos»,
    «Alcance», «Cómo se obtuvo esta respuesta») y los períodos del selector de «Datos» («1 hora», «24 horas»…) salen en inglés.
    Lo que ya estaba guardado en la base de datos (alertas, auditoría) sigue en el idioma en que se registró.
  - **Volver a 0.20.2:** no hay migración que bajar; ejecute el instalador del bundle 0.20.2 encima.
- **0.21.0 (gestión de usuarios y roles):** migración **0052** (columnas opcionales `full_name` y `email` en `app_user`; el instalador migra
  solo). Sin módulos ni variables nuevas; el instalador conserva el `.env`. Se actualiza desde 0.20.3 como siempre (`install.sh` respalda la
  base antes de migrar).
  - **Usuarios:** nombre y correo opcionales, buscador y filtros por rol y estado, detalle con sesiones activas y «Cerrar todas las
    sesiones», «Desbloquear cuenta», eliminar solo usuarios sin historial (si no, se desactivan), tabla «Qué puede hacer cada rol» y la
    política de contraseñas a la vista. Todo queda en la auditoría (`user.unlock`, `user.sessions_revoked`, `user.delete`).
  - **Volver a 0.20.3:** las columnas nuevas son opcionales y 0.20.3 las ignora; no hace falta bajar la migración. Ejecute el
    instalador del bundle 0.20.3 encima.
- **0.21.1 (corrección de traducción):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`. Se actualiza
  desde 0.21.0 como siempre (`install.sh` respalda la base antes de migrar).
  - **Usuarios:** en la interfaz en inglés los roles salen como «viewer», «operator» y «admin» (antes «lectura» y «operador»), el
    detalle de un usuario muestra el nombre del rol y el buscador de la lista es más ancho.
  - **Volver a 0.21.0:** no hay migración que bajar; ejecute el instalador del bundle 0.21.0 encima.
- **0.21.2 (corrección de traducción):** sin migraciones, módulos ni variables nuevas; el instalador conserva el `.env`. Se actualiza
  desde 0.21.1 como siempre (`install.sh` respalda la base antes de migrar).
  - **Documentos:** en la interfaz en inglés, el texto de un documento (página abierta y fragmentos de la búsqueda) ya no se traduce
    palabra por palabra: se muestra tal como se cargó.
  - **Interfaz en inglés:** la explicación de las reglas de trap («Disparará una alarma… cuando lleguen N veces…»), los operadores y
    tipos de campo, «Estado:» y «Ejemplos:» de esa pantalla, las frases y fuentes de la entrega de turno y el origen del motor del
    asistente salen completos en inglés.
  - **Volver a 0.21.1:** no hay migración que bajar; ejecute el instalador del bundle 0.21.1 encima.
- **0.21.4 (corrección de traducción, incluye lo de 0.21.3, que no se publicó):** sin migraciones, módulos ni variables nuevas; el
  instalador conserva el `.env`. Se actualiza desde 0.21.2 o 0.21.3 como siempre (`install.sh` respalda la base antes de migrar).
  - **Interfaz en inglés:** informe de transporte y evidencia de una alarma de nodo sin gestión, resumen de cada alarma, filtros y
    etiquetas de Alertas, resumen de nodos y vecinos BGP, diagnósticos guardados de alarmas, eventos guardados (discovery, nodo
    agregado, vecinos, cadencia, estados), eventos del recolector y fecha de última recuperación en Salud, y el formulario del sitio
    (credencial preferida, «+ New credential», «N selected»). Un texto con una oración en inglés y otra en español se traduce completo.
  - **Volver a 0.21.2:** no hay migración que bajar; ejecute el instalador del bundle 0.21.2 encima.
- **0.22.1 (2026-12-28):** sin migración ni variables nuevas. **Importar huellas SSH en lote (A3-03):** la vista previa entrega un
  resumen de lo que se aplicaría y la confirmación solo aplica si sigue siendo el mismo; si otro administrador cambió una huella
  verificada o un nodo entre la vista previa y la confirmación, no se aplica nada y se muestra el plan nuevo para revisarlo. Ya no hace
  falta importar «con un solo administrador a la vez».
- **0.22.0 (2026-12-28; consolida las candidatas rc.1 a rc.3):** migración **0053** (la clave SSH de un equipo y la de su servidor de consola pasan a ser
  identidades distintas: columna de ámbito en las claves aceptadas; ADR-118). `ZTNMS_MODULES` y las variables existentes no cambian;
  el instalador conserva el `.env`. `ZTNMS_POLLER_SNMP_CACHE_SIZE` ahora es **automático si no se define** (antes 128 fijo).
  - **Actualizar:** `install.sh` corre antes un **chequeo previo** (`--preflight`, `--ack-impact`, `--recheck`; [PREFLIGHT.md](PREFLIGHT.md)):
    si la actualización haría perder el acceso CLI de algún nodo se detiene con código 20 antes de modificar nada, hasta que se acepte el
    informe exacto. Una actualización interrumpida se reanuda sin repetir lo hecho.
  - **Reglas de traps (rc.3):** una regla cuya apertura y recuperación usan el mismo OID con condiciones que pueden cumplirse con el mismo
    trap ya no se guarda ni se activa (antes la alarma nunca se abría y la simulación decía que sí); y al editar una regla (OID o
    definición) se descartan sus ocurrencias pendientes y sus alarmas abiertas siguen abiertas pero dejan de absorber traps nuevos
    (cierre manual).
  - **Límites conocidos de esta versión:** (1) el desarrollo de SSH sigue congelado (ADR-119): al importar claves SSH, hágalo **con un solo
    administrador a la vez**, porque la confirmación recalcula las coincidencias sin compararlas con la vista previa (A3-03; se corrige en
    la 0.22.1); (2) **un solo worker** por instalación (A4-02, ver ARCHITECTURE.md §13).
  - **Respaldo y restauración:** `zt-restore.sh` lee el respaldo completo antes de tocar nada, lo restaura en una base nueva mientras la
    aplicación sigue, y solo entonces la intercambia por renombre; la base anterior se conserva como `<base>_prev_<fecha>`. Un fallo o una
    interrupción antes del intercambio no cambia nada; un corte brusco a mitad del intercambio se repara en la corrida siguiente. Se cierran
    todas las sesiones web al restaurar. Acepta rutas relativas.
  - **Seguridad y datos:** el rol de servicios de la base ya no puede mover las secuencias (`setval`); las celdas de columnas con
    credenciales de un Excel no se guardan ni se muestran; los secretos que genera el instalador no pasan por argumentos de procesos; borrar
    un POP solo borra los nodos que se mostraron; cambiar la contraseña, cerrar alarmas, heredar coordenadas de una fuente y activar OID
    bloquean y releen antes de escribir; una etapa cuyo cierre no se pudo guardar se recupera; el poller descarta lo leído de un destino
    editado mientras tanto; el chequeo periódico no mezcla una credencial antigua con una IP nueva; las migraciones de monitoreo no emparejan
    equipos con conflicto.
  - **Rendimiento:** la caché de clientes SNMP del poller se dimensiona sola según los destinos del shard (con 1.000 nodos y 4 shards el valor
    fijo de 128 multiplicaba la CPU por 3,7). Medido: 1.000 nodos × 16 ítems a 60 s durante 1 hora, 960.000 de 960.000 muestras.
  - **Volver a 0.21.4:** la migración 0053 tiene bajada; restaure el respaldo hecho antes de actualizar (INSTALL.md §6) y ejecute el instalador
    del bundle 0.21.4.

