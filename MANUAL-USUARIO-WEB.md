# Manual de usuario: la plataforma web de zt-nms

Cómo usar zt-nms desde el navegador una vez instalado: entrar, dar de alta equipos, elegir qué monitorear, revisar la salud del propio sistema y atender alertas y traps.

**Sobre las capturas.** Cada sección dice qué imagen ilustra esa pantalla, para armar después una presentación visual. Casi todas son de zt-nms **0.19.0 sobre el laboratorio sintético** (equipos `172.31.10.x`, sitios ficticios); la interfaz de 0.19.2 puede diferir en detalles. Las del conjunto `docs/capturas/demo-presentacion/` están descritas en su `README.md`. Donde no existe una captura se dice «sin captura».

Todas las rutas de imagen son relativas a la raíz del repositorio (`docs/capturas/...`).

> English edition: [MANUAL-USUARIO-WEB.en.md](MANUAL-USUARIO-WEB.en.md).

## Índice

1. [Entrar y cambiar la contraseña](#1-entrar-y-cambiar-la-contraseña)
2. [Recorrido por la pantalla y el menú](#2-recorrido-por-la-pantalla-y-el-menú)
3. [Inicio: el estado de la red](#3-inicio-el-estado-de-la-red)
4. [Alta de un nodo](#4-alta-de-un-nodo)
5. [Importar muchos nodos](#5-importar-muchos-nodos)
6. [La lista de nodos y la ficha de un nodo](#6-la-lista-de-nodos-y-la-ficha-de-un-nodo)
7. [Catálogo: elegir qué monitorear](#7-catálogo-elegir-qué-monitorear)
8. [Datos: series de tiempo](#8-datos-series-de-tiempo)
9. [Sistema → Salud](#9-sistema--salud)
10. [Alertas](#10-alertas)
11. [Traps SNMP](#11-traps-snmp)
12. [Topología, mapa, sitios y fuentes de datos](#12-topología-mapa-sitios-y-fuentes-de-datos)
13. [Asistente operacional (IA)](#13-asistente-operacional-ia)
14. [Operación y administración](#14-operación-y-administración)
15. [Tabla de capturas](#15-tabla-de-capturas)

---

## 1. Entrar y cambiar la contraseña

1. Abra `http://<servidor>:8480` (el puerto lo elige la instalación; por omisión 8480). Si el administrador publicó zt-nms detrás de un proxy HTTPS, use la dirección que él indique.
2. En la pantalla **zt-nms · «Ingrese con su usuario local»** escriba su usuario y su contraseña y pulse **Ingresar**.
3. El administrador inicial lo crea el instalador y muestra **una sola vez** una *contraseña temporal*. La primera vez, zt-nms le pide cambiarla antes de seguir: **Contraseña actual**, **Contraseña nueva** y **Repetir contraseña nueva** (mínimo 10 caracteres y distinta del nombre de usuario). Después puede volver a cambiarla desde la cuenta.

**Roles.** Lo que ve depende de su rol: *lectura* (solo ver), *operador* (además agrega e importa nodos y usa la CLI de solo lectura) y *administrador* (además credenciales, usuarios, auditoría, respaldos, fuentes de datos y el motor de IA). Un grupo del menú que no tiene nada visible para su rol no se dibuja.

**Capturas:** `docs/capturas/demo-presentacion/ingreso.png` (pantalla de ingreso) y `docs/capturas/demo-presentacion/cambiar-contrasena.png` (cambio de contraseña).

<!-- galeria -->
**Capturas de esta sección**

![ingreso](docs/capturas/demo-presentacion/ingreso.png)

![cambiar contrasena](docs/capturas/demo-presentacion/cambiar-contrasena.png)
<!-- /galeria -->

## 2. Recorrido por la pantalla y el menú

A la izquierda hay una barra con iconos que se despliega con el botón de menú (☰). Los grupos y sus entradas son:

| Grupo | Entradas (según su rol) |
|---|---|
| *(suelto)* | **Inicio** |
| **Inventario** | Nodos · Mapa · Agregar nodo · Importar · Credenciales |
| **Monitoreo** | Cómo recolectar · Qué monitorear · Alertas |
| **Transporte** | Topología · Fuentes de datos |
| **IA / ML** | Asistente operacional · Anomalías · Entrega de turno · Documentos (RAG) · Motor del asistente |
| **Operación** | Validador · MIBs · CLI · Eventos |
| **Sistema** | Salud · Usuarios · Auditoría · Respaldos · Acerca de |

Arriba a la derecha hay un reloj con la hora local. Los módulos activos dependen de cómo se instaló (`ZTNMS_MODULES`); si no ve una entrada, su módulo no está activo o su rol no la permite.

**Captura:** `docs/capturas/demo-presentacion/inicio.png` (barra lateral con iconos y encabezado) y `docs/capturas/ronda-web/inicio-escritorio.png` (versión posterior del inicio).

<!-- galeria -->
**Capturas de esta sección**

![inicio](docs/capturas/demo-presentacion/inicio.png)

![inicio escritorio](docs/capturas/ronda-web/inicio-escritorio.png)
<!-- /galeria -->

## 3. Inicio: el estado de la red

**Inicio** («Estado de la red») se actualiza solo cada 30 segundos y resume, en tarjetas:

- **Disponibilidad de nodos**: total, UP, DOWN, WARNING y sin monitorear, según el último chequeo SNMP.
- **Sitios afectados**: sitios con al menos un nodo caído.
- **Alertas activas**: críticas, avisos, informativas y reconocidas, con enlaces a **Ver alertas** y **traps recibidos**.
- **Interfaces**: total, activas, con errores y con potencias degradadas.
- **Poller**: si está en servicio y cuándo hizo su última ronda con trabajo.
- **Servidor zt-nms**: CPU, RAM, disco y tiempo encendido del servidor donde corre la web.
- **Resumen de red y asistente**: alcance, nodos disponibles, alertas abiertas y pendientes, con acceso a **Preguntar a la IA** (ver §13).

Arriba, tres atajos: **Importar nodos**, **Agregar nodo** y **Ver topología**.

**Capturas:** `docs/capturas/demo-presentacion/inicio.png`; versiones posteriores del inicio en `docs/capturas/ronda-web/inicio-escritorio.png` y `docs/capturas/inicio-preguntar/clic-383.png`.

<!-- galeria -->
**Capturas de esta sección**

![inicio](docs/capturas/demo-presentacion/inicio.png)

![inicio escritorio](docs/capturas/ronda-web/inicio-escritorio.png)

![clic 383](docs/capturas/inicio-preguntar/clic-383.png)
<!-- /galeria -->

## 4. Alta de un nodo

*Rol necesario: operador.* **Inventario → Agregar nodo** (o el botón **Agregar nodo** de Inicio y de la lista de Nodos). Un nodo es un equipo de red que zt-nms va a descubrir y monitorear. No hay plantillas por modelo: el sistema lo identifica solo.

Campos principales:

- **IP de gestión** (la que usa SNMP y CLI) e **IP safe** (opcional, informativa).
- **Sitio**: nemónico del POP o sitio donde está el equipo. Todo nodo pertenece a un sitio. Si el sitio no existe, aparece **Datos del sitio si es nuevo** (nombre, tipo, latitud y longitud) y se crea solo.
- **Nombre del nodo**, **Tipo de nodo** (ATN, ACSR, R6K, PE, OTRO) y **Rol**: opcionales; lo que falte lo completa el descubrimiento.
- **Credencial SNMP primaria**: «heredar del sitio / por defecto» o un perfil guardado; **+ Nueva credencial** permite crear uno sin salir del formulario.
- **Acceso SSH/Telnet**: **Método de acceso** (heredar, SSH o Telnet), **Credencial SSH/Telnet**, **Puerto CLI** y **Credenciales de respaldo**. SSH exige aceptar la identidad del equipo antes de autenticar; Telnet transmite las credenciales en texto plano (solo para una red de gestión aislada).
- **Consola SAFE** (opcional): servidor de consolas, protocolo, puerto TCP de la línea y credencial SAFE, para leer el equipo por consola si su gestión habitual no responde. Guardar el nodo **no abre sesiones**. Captura de la sección «Consola SAFE» plegada: `docs/capturas/consola-safe/agregar-nodo.png`.
- **Avanzado**: nombre exacto del prompt; credencial SNMP de respaldo; pistas de vendor y modelo.

Antes de guardar, **Probar credenciales** comprueba que el equipo responde con las credenciales elegidas. Antes de guardar, la sección **Qué monitorear** ofrece tres modos: **Descubrir y elegir después** (por omisión: se descubre el equipo y no se recolecta ninguna métrica hasta que usted lo confirme; el chequeo de disponibilidad cada 5 minutos, el redescubrimiento completo cada 24 horas y la lectura de vecinos LLDP cada 12 horas siguen corriendo, ver INSTALL.md sección 3), **Aplicar automáticamente lo heredado** o **Aplicar automáticamente una política guardada**. Luego **Agregar e incorporar** crea el nodo y lanza su descubrimiento (identidad, interfaces, vecinos y catálogo de lo que expone). Las credenciales SNMP y CLI se eligen entre las ya guardadas en **Inventario → Credenciales**; un administrador las crea allí (nunca se escriben en archivos de importación).

**Capturas:** `docs/capturas/demo-presentacion/agregar-nodo.png` (formulario completo); el resultado del alta, con la ficha ya descubierta, en `docs/capturas/demo-presentacion/ficha-atn.png`.

<!-- galeria -->
**Capturas de esta sección**

![agregar nodo](docs/capturas/consola-safe/agregar-nodo.png)

![agregar nodo](docs/capturas/demo-presentacion/agregar-nodo.png)

![ficha atn](docs/capturas/demo-presentacion/ficha-atn.png)
<!-- /galeria -->

## 5. Importar muchos nodos

*Rol necesario: operador.* **Inventario → Importar** (o **Importar nodos** en la lista de Nodos). Sirve para dar de alta o **actualizar en bloque** nodos existentes:

El asistente tiene cuatro pasos, marcados arriba: **1. Importar**, **2. Descubrir**, **3. Elegir qué monitorear** y **4. Verificar muestras**. Dentro del paso 1 se elige entre **Importar nodos nuevos** y **Actualizar nodos existentes** (corrige en bloque campos elegidos, con vista previa de cada cambio).

1. Suba un CSV o Excel, o **pegue una lista** en el cuadro. **Descargar plantilla** entrega un CSV solo con el encabezado de las columnas que el sistema reconoce (coma, punto y coma o tabulador; UTF-8; hasta 5.000 filas). Con un Excel, las columnas se asignan en el paso siguiente y el archivo no se guarda. También hay una importación desde Zabbix (archivo JSON o API, solo administradores).
2. Fije lo que vale para las filas que no lo traigan: rol por defecto, credenciales SNMP y SSH/Telnet (primaria y de respaldo), acceso CLI y política guardada. Opciones: «solo crear los nodos, sin lanzar el discovery» (no recomendado) y «sobrescribir las coordenadas de los sitios que ya las tienen».
3. **Vista previa**: dice qué filas se importan y cuáles no, y por qué, y permite corregir el sitio antes de confirmar.
4. Confirme. Siguen las pantallas de progreso, resultados y la revisión del lote (qué se encontró, qué falta, qué monitorear).

En el alta solo **`ip_gestion`** y **`sitio`** son obligatorias. Las credenciales se indican por el **nombre** de una ya guardada; un archivo nunca trae claves ni communities. La descripción completa de columnas está en `docs/IMPORTACION.md`.

**Capturas:** `docs/capturas/demo-presentacion/importar.png` (paso 1 con la tabla de columnas de la plantilla, imagen alta); la lista resultante en `docs/capturas/demo-presentacion/nodos.png`.

<!-- galeria -->
**Capturas de esta sección**

![importar](docs/capturas/demo-presentacion/importar.png)

![nodos](docs/capturas/demo-presentacion/nodos.png)
<!-- /galeria -->

## 6. La lista de nodos y la ficha de un nodo

**Inventario → Nodos** (`docs/capturas/demo-presentacion/nodos.png`):

- Filtros por **Buscar** (IP, nombre, modelo), **Sitio**, **Vendor**, **Rol**, **Tipo de nodo** y **Monitoreo**.
- La tabla muestra nodo e IP, tipo, equipo (vendor y modelo), sistema operativo, sitio, estado SNMP, estado (UP/DOWN), monitoreo, incorporación y cuántos **ítems de catálogo** se detectaron.
- Exportación del inventario a Excel o CSV (nodos, sitios, componentes, interfaces).
- Acciones sobre los seleccionados: **Borrar los seleccionados** (pide confirmación y muestra qué se pierde), **Cambiar de sitio**, **Aplicar política a los seleccionados** y **Activar/desactivar un ítem**.

Al abrir un nodo se ve su **ficha** (`docs/capturas/demo-presentacion/ficha-atn.png`): nombre de inventario, sysName observado, IP, sitio, rol, vendor, familia, modelo, sistema operativo, perfil de identificación, sysObjectID, sysDescr, credencial SNMP usada y su última consulta, CLI (**Acceso CLI y consola de solo lectura**, **Vecinos LLDP**, **Impacto si cae**), gestión y consola SAFE (`docs/capturas/consola-safe/ficha-nodo-consola-asignada.png` con una línea asignada, `docs/capturas/consola-safe/ficha-nodo-sin-consola.png` sin ella: la identidad de la línea aparece «pendiente de verificación» hasta que un administrador la confirma). Desde la ficha: **Editar nombre**, **Re-descubrir** y **Preguntar por este equipo** (ver §13).

<!-- galeria -->
**Capturas de esta sección**

![nodos](docs/capturas/demo-presentacion/nodos.png)

![ficha atn](docs/capturas/demo-presentacion/ficha-atn.png)

![ficha nodo consola asignada](docs/capturas/consola-safe/ficha-nodo-consola-asignada.png)

![ficha nodo sin consola](docs/capturas/consola-safe/ficha-nodo-sin-consola.png)
<!-- /galeria -->

## 7. Catálogo: elegir qué monitorear

zt-nms no usa plantillas: tras el descubrimiento muestra **lo que el equipo realmente tiene**, agrupado por categorías (sistema, interfaces, ópticas, protocolos, entorno...). En la lista de Nodos, el enlace **«N ítems»** de cada fila abre el catálogo de ese nodo.

En el catálogo (`docs/capturas/demo-presentacion/catalogo.png`):

- Cada ítem tiene una casilla, una marca ★ si es **recomendado**, su lectura actual y un **intervalo** de sondeo propuesto (segundos).
- Botones por categoría: **Marcar recomendados**, **Marcar recomendados por la flota**, **Marcar toda la categoría**, **Desmarcar la categoría**.
- **Marcar no activa nada.** Abajo, la barra «Encontrados · elegidos · por activar» y **Revisar selección** llevan a una revisión final; solo al confirmarla se activa el monitoreo.

**Monitoreo → Qué monitorear** (`docs/capturas/demo-presentacion/que-monitorear.png`) guarda **políticas**: qué activar del catálogo de cada equipo (por categoría y con selectores como «solo UP»), nunca listas de OIDs. Se aplican a un nodo, una selección, un vendor, un sitio o un rol, y también a lo que se descubra después. **Monitoreo → Cómo recolectar** (administrador, `docs/capturas/demo-presentacion/como-recolectar.png`) fija las ventanas semanales de monitoreo y redescubrimiento, los intervalos y el presupuesto de descubrimiento; los valores se heredan global → sitio → rol → nodo.

<!-- galeria -->
**Capturas de esta sección**

![catalogo](docs/capturas/demo-presentacion/catalogo.png)

![que monitorear](docs/capturas/demo-presentacion/que-monitorear.png)

![como recolectar](docs/capturas/demo-presentacion/como-recolectar.png)
<!-- /galeria -->

## 8. Datos: series de tiempo

Desde un nodo, **Datos** muestra los gráficos de lo que se está monitoreando (temperatura de sensores, CPU, memoria, tráfico...) con un selector de **Período** (24 horas y otros) y el botón **Ver**. Arriba indica cuántos ítems están activos y la hora de la última lectura. Enlaces: **Volver al nodo** y **Catálogo (qué monitorear)**.

**Captura:** `docs/capturas/demo-presentacion/datos.png`.

<!-- galeria -->
**Capturas de esta sección**

![datos](docs/capturas/demo-presentacion/datos.png)
<!-- /galeria -->

## 9. Sistema → Salud

*Menú Sistema → Salud; la pantalla se titula «Sistema».* Muestra la salud **del propio zt-nms** (no la de los equipos), medida por un colector interno cada minuto; la pantalla se refresca cada 30 s.

- **Estado general**: Sano / Degradado, con la hora de la última lectura del colector.
- **Trabajo de recolección**: por recolector y carril (SNMP, SSH/Telnet), estado, cantidad de ítems, **último trabajo útil** (la última muestra válida guardada de un equipo) y **próximo sondeo previsto**.
- **Poller**: ciclos por minuto, tiempo promedio por ciclo, nodos por ciclo, nodos con timeout o inalcanzables, atraso máximo.
- **Base de datos**: tamaño de la base y de las series, muestras por minuto, conexiones, consultas lentas.
- Enlaces: **Estado por módulo**, **Consultar cupos del recolector** y **JSON de la API** (para integrarlo con otras herramientas).

Salud también avisa de la **purga de datos antiguos**: si hay datos vencidos que no se han borrado, o las políticas de retención faltan o fueron alteradas, aparece un aviso. Un recolector sin trabajo informa igualmente cada minuto; que no registre ciclos no es un fallo.

**Capturas:** `docs/capturas/demo-presentacion/salud.png`; versión posterior en `docs/capturas/ronda-web/sistema-abierto-escritorio.png`. **Acerca de** (versión instalada): `docs/capturas/version-dev/dev-escritorio-acerca.png`.

<!-- galeria -->
**Capturas de esta sección**

![salud](docs/capturas/demo-presentacion/salud.png)

![sistema abierto escritorio](docs/capturas/ronda-web/sistema-abierto-escritorio.png)

![dev escritorio acerca](docs/capturas/version-dev/dev-escritorio-acerca.png)
<!-- /galeria -->

## 10. Alertas

**Monitoreo → Alertas** tiene cuatro pestañas: **Activas**, **Historial**, **Eventos y reglas de traps** y **Reglas de métricas**.

**Activas** (`docs/capturas/demo-presentacion/alertas.png`): contadores por severidad (críticas, avisos, informativas, reconocidas) y filtros por **Estado**, **Severidad**, **Sitio**, **Tipo**, **Nodo** y fechas. Cada fila muestra severidad, alerta (con enlace al detalle), nodo, sitio, desde cuándo y estado, y el botón **Reconocer** (el operador toma nota de la alerta sin cerrarla).

**Detalle de una alerta** (`docs/capturas/demo-presentacion/alerta-trap.png`): severidad y estado, nodo, origen (trap SNMP o regla de métrica), cuándo se abrió y, si se cerró, **cuándo y por qué**. Una alerta se cierra sola **solo con evidencia**: por ejemplo, un sondeo posterior que muestra el puerto «up». Abajo está la **Línea de tiempo**, un registro de solo anexar (nada se edita ni se borra). El botón **Preguntar por esta alarma** abre el asistente con ese contexto (ver §13).

**Alarma de un nodo sin gestión** (`docs/capturas/consola-safe/alarma-nodo-sin-gestion.png`): al abrirse, la alerta trae un **informe de transporte y evidencia** (`docs/capturas/consola-safe/informe-alarma.png`): el tramo probable, qué permite señalarlo, qué pasó, la causa probable, qué revisar primero, la evidencia a favor y en contra, los datos que faltan, la guía citada y las auditorías de las últimas 24 h. Distingue lo observado de lo registrado en el mapa y no declara una causa que la evidencia no sostiene; el informe lo redacta zt-nms con reglas, sin modelo de lenguaje.

**Reglas de métricas**: umbrales por regla; el editor tiene vista previa. Captura: `docs/capturas/ronda-3/regla-editor-vista-previa.png`. Ciclo completo de una alarma (abre, empeora, mejora, se recupera, nodo sin respuesta): `docs/capturas/ciclo-alarmas/` (`1-abre.png` a `10-puerto-caido.png`).

<!-- galeria -->
**Capturas de esta sección**

![alertas](docs/capturas/demo-presentacion/alertas.png)

![alerta trap](docs/capturas/demo-presentacion/alerta-trap.png)

![alarma nodo sin gestion](docs/capturas/consola-safe/alarma-nodo-sin-gestion.png)

![informe alarma](docs/capturas/consola-safe/informe-alarma.png)

![regla editor vista previa](docs/capturas/ronda-3/regla-editor-vista-previa.png)

![1 abre](docs/capturas/ciclo-alarmas/1-abre.png)

![10 puerto caido](docs/capturas/ciclo-alarmas/10-puerto-caido.png)
<!-- /galeria -->

## 11. Traps SNMP

**Alertas → Eventos y reglas de traps** tiene tres subpestañas: **Traps recibidos**, **Reglas de traps** y **Correlación de loops L2**.

**Traps recibidos** (`docs/capturas/demo-presentacion/traps.png`): los traps SNMP v2c que recibe `zt-trapd`, explicados con las MIBs cargadas. Filtros por **Tipo**, **OID**, **Nodo u origen** y **Últimas horas**.

- **recibido**: llegó de un equipo conocido con una community aceptada. Se asocia al nodo y a la interfaz exacta (ej. `linkDown` con su `ifIndex`), y un enlace **Abrir** lleva a la alerta que abrió. Las variables completas se ven en «N variables».
- **rechazado**: llegó de un origen desconocido o con una community no aceptada. Solo se aceptan communities de perfiles marcados «para traps». La community nunca se guarda.

**Reglas de traps**: el operador define qué trap abre una falla visible en Inicio y en el chat. El ciclo de una alerta abierta por trap y resuelta por sondeo se ve en `docs/capturas/ciclo-alarmas/8-trap-abre.png` y `docs/capturas/ciclo-alarmas/9-trap-cerrada.png`; un trap ya interpretado en `docs/capturas/tuning/trap-interpretado.png`.

<!-- galeria -->
**Capturas de esta sección**

![traps](docs/capturas/demo-presentacion/traps.png)

![8 trap abre](docs/capturas/ciclo-alarmas/8-trap-abre.png)

![9 trap cerrada](docs/capturas/ciclo-alarmas/9-trap-cerrada.png)

![trap interpretado](docs/capturas/tuning/trap-interpretado.png)
<!-- /galeria -->

## 12. Topología, mapa, sitios y fuentes de datos

- **Transporte → Topología** (`docs/capturas/demo-presentacion/topologia.png`): grafo de la red con los sitios como contenedores y los equipos con su tipo. Los enlaces se **descubren por LLDP** (leído por CLI); la leyenda distingue «Pertenencia al sitio», «LLDP observado», «Inferido» y «Enlaces resumidos». Hay buscador, zoom y filtros; **Comparar rutas OSPF** está arriba a la derecha.
- **Inventario → Mapa** (`docs/capturas/demo-presentacion/mapa.png`): los POP sobre un mapa, con los enlaces de fibra, microondas y banda E que trae el grafo externo, y el tipo de sitio en el borde del punto. El mapa base lo descarga el navegador (teselas de OpenStreetMap); si el administrador dejó `ZTNMS_MAP_TILE_URL` vacío, no hay mapa base.
- **Sitios** (avanzado, `docs/capturas/demo-presentacion/sitio.png`): lista de sitios con tipo, estado, coordenadas y cantidad de nodos. El sitio es un dato del nodo; esta pantalla sirve para limpiar sitios vacíos y editar sus datos.
- **Transporte → Fuentes de datos** (administrador, `docs/capturas/demo-presentacion/fuentes.png`): conecta sistemas externos **en solo lectura** (hoy Neo4j, con el grafo de transporte). **Probar conexión**, **Sincronizar ahora**, **Editar** y **Agregar fuente**. Si la fuente no responde, el resto de zt-nms sigue funcionando. Lo que viene del grafo aparece en las fichas de sitio y de nodo: `docs/capturas/demo-presentacion/neo4j-agg.png`, `neo4j-nodo.png` y `neo4j-radio.png`.

<!-- galeria -->
**Capturas de esta sección**

![topologia](docs/capturas/demo-presentacion/topologia.png)

![mapa](docs/capturas/demo-presentacion/mapa.png)

![sitio](docs/capturas/demo-presentacion/sitio.png)

![fuentes](docs/capturas/demo-presentacion/fuentes.png)

![neo4j agg](docs/capturas/demo-presentacion/neo4j-agg.png)

![neo4j nodo](docs/capturas/demo-presentacion/neo4j-nodo.png)

![neo4j radio](docs/capturas/demo-presentacion/neo4j-radio.png)
<!-- /galeria -->

## 13. Asistente operacional (IA)

**IA / ML → Asistente operacional** (`docs/capturas/demo-presentacion/ia-nodo.png`). Se pregunta «como en el turno»: responde con datos que zt-nms ya guardó y con las guías cargadas. **Escribir no se conecta a ningún equipo**: un diagnóstico en vivo (solo lectura) se ejecuta únicamente cuando usted confirma el botón que nombra al equipo.

- Puede acotar el contexto a un equipo o a una alarma (**Preguntando por: Equipo X**, **Cambiar de equipo**, **Elegir una alarma**, **Quitar el contexto**). Los botones **Preguntar por este equipo** (ficha) y **Preguntar por esta alarma** (detalle) lo abren ya acotado.
- La respuesta trae **Referencias** y, bajo **Cómo se obtuvo esta respuesta**, de dónde salió cada dato. Si hay un modelo de lenguaje configurado, sus **Observaciones del modelo** se muestran aparte; sin modelo, responde solo con los datos guardados.
- **Anomalías** y **Entrega de turno** (`docs/capturas/ai-briefing/briefing-escritorio.png`) resumen lo que cambió.
- **Motor del asistente** (administrador): elige el motor, por ejemplo un Ollama propio, sin que los datos salgan del servidor. Captura: `docs/capturas/ai-motor/motor-escritorio-entorno.png`; respuesta con modelo: `docs/capturas/ai-modelo/modelo-escritorio-respuesta.png`.
- **Documentos (RAG)**: guías y manuales cargados que el asistente cita. Captura: `docs/capturas/diagnostico-documental/cita-abierta.png`.

El «Resumen de red y asistente» de Inicio usa el mismo asistente: `docs/capturas/inicio-preguntar/clic-383.png`.

<!-- galeria -->
**Capturas de esta sección**

![ia nodo](docs/capturas/demo-presentacion/ia-nodo.png)

![briefing escritorio](docs/capturas/ai-briefing/briefing-escritorio.png)

![motor escritorio entorno](docs/capturas/ai-motor/motor-escritorio-entorno.png)

![modelo escritorio respuesta](docs/capturas/ai-modelo/modelo-escritorio-respuesta.png)

![cita abierta](docs/capturas/diagnostico-documental/cita-abierta.png)

![clic 383](docs/capturas/inicio-preguntar/clic-383.png)
<!-- /galeria -->

## 14. Operación y administración

- **Operación → CLI** (operador, `docs/capturas/demo-presentacion/cli.png`): «CLI de solo lectura». Lista los nodos con su sitio, IP, vendor y un estado de acceso (**Listo** o **Sin acceso**); **Abrir consola** abre solo comandos `display`/`show` de la lista permitida del perfil, y cada ejecución queda auditada. Nunca hay texto libre ni modo configuración.
- **Operación → Validador** (`docs/capturas/demo-presentacion/validador.png`): lee en vivo interfaces, errores y potencias de un nodo o sitio.
- **Operación → Eventos** (`docs/capturas/demo-presentacion/eventos.png`): lo que pasó en la red o en el alta (nodo agregado, discovery, cambios de estado), con filtros por nodo, tipo y fechas. No es la auditoría.
- **Inventario → Credenciales** (administrador, `docs/capturas/demo-presentacion/credenciales.png`): pestañas **SNMP**, **SSH/Telnet**, **Consolas SAFE** y **Asignar a nodos**. En **Consolas SAFE** (`docs/capturas/consola-safe/credenciales-consolas-safe.png`) se registran los servidores de consola (un puerto TCP por línea serie), sus líneas asignadas y, por cada línea, el equipo que se espera en el prompt y si coincide con su sysName. Perfiles reutilizables v2c (comunidad) o v3; la herencia es nodo → sitio → perfil por defecto. Los secretos se guardan cifrados y nunca se muestran.
- **Sistema → Usuarios** (administrador, `docs/capturas/demo-presentacion/usuarios.png`): **Nuevo usuario** con rol *admin* (usuarios y configuración), *operador* (nodos, documentos) o *lectura* (solo ver); se genera una contraseña temporal. En cada fila: cambiar rol, activar o desactivar, y **Restablecer contraseña**.
- **Sistema → Auditoría** (administrador, `docs/capturas/demo-presentacion/auditoria.png`): registro de solo lectura de quién hizo qué, con filtros y **Exportar CSV**; nadie puede editarlo ni borrarlo desde la web. En esa captura las direcciones de los clientes se reemplazaron por una dirección de documentación (`198.18.0.10`).
- **Sistema → Respaldos** (administrador): programación del respaldo diario, cuántos se conservan, directorio, **Respaldar ahora** y las últimas ejecuciones. La restauración se hace desde el servidor con `./packaging/zt-restore.sh`. **Sin captura** (ver abajo).
- **Sistema → Acerca de** (`docs/capturas/demo-presentacion/acerca-de.png`): versión instalada, Python, PostgreSQL, estado de las migraciones, módulos activos e historial de versiones.
- **Operación → MIBs**: catálogo de MIBs cargadas. Sin captura.

<!-- galeria -->
**Capturas de esta sección**

![cli](docs/capturas/demo-presentacion/cli.png)

![validador](docs/capturas/demo-presentacion/validador.png)

![eventos](docs/capturas/demo-presentacion/eventos.png)

![credenciales](docs/capturas/demo-presentacion/credenciales.png)

![credenciales consolas safe](docs/capturas/consola-safe/credenciales-consolas-safe.png)

![usuarios](docs/capturas/demo-presentacion/usuarios.png)

![auditoria](docs/capturas/demo-presentacion/auditoria.png)

![acerca de](docs/capturas/demo-presentacion/acerca-de.png)
<!-- /galeria -->

## 15. Tabla de capturas

| Sección | Captura principal | Otras |
|---|---|---|
| 1. Entrar | `docs/capturas/demo-presentacion/ingreso.png` | `docs/capturas/demo-presentacion/cambiar-contrasena.png` |
| 2. Menú | `docs/capturas/demo-presentacion/inicio.png` | `docs/capturas/ronda-web/inicio-escritorio.png` |
| 3. Inicio | `docs/capturas/demo-presentacion/inicio.png` | `docs/capturas/inicio-preguntar/clic-383.png` |
| 4. Alta de nodo | `docs/capturas/demo-presentacion/agregar-nodo.png` | `docs/capturas/demo-presentacion/ficha-atn.png` |
| 5. Importar | `docs/capturas/demo-presentacion/importar.png` | `docs/capturas/demo-presentacion/nodos.png` |
| 6. Nodos y ficha | `docs/capturas/demo-presentacion/nodos.png`, `ficha-atn.png` | — |
| 7. Catálogo | `docs/capturas/demo-presentacion/catalogo.png` | `docs/capturas/demo-presentacion/que-monitorear.png`, `como-recolectar.png` |
| 8. Datos | `docs/capturas/demo-presentacion/datos.png` | — |
| 9. Salud | `docs/capturas/demo-presentacion/salud.png` | `docs/capturas/ronda-web/sistema-abierto-escritorio.png`, `version-dev/dev-escritorio-acerca.png` |
| 10. Alertas | `docs/capturas/demo-presentacion/alertas.png`, `alerta-trap.png` | `docs/capturas/ronda-3/regla-editor-vista-previa.png`, `docs/capturas/ciclo-alarmas/` |
| 11. Traps | `docs/capturas/demo-presentacion/traps.png` | `docs/capturas/tuning/trap-interpretado.png`, `ciclo-alarmas/8-trap-abre.png`, `9-trap-cerrada.png` |
| 12. Transporte | `docs/capturas/demo-presentacion/topologia.png`, `mapa.png`, `sitio.png`, `fuentes.png` | `neo4j-agg.png`, `neo4j-nodo.png`, `neo4j-radio.png` |
| 13. Asistente | `docs/capturas/demo-presentacion/ia-nodo.png` | `docs/capturas/ai-motor/motor-escritorio-entorno.png`, `ai-briefing/briefing-escritorio.png`, `diagnostico-documental/cita-abierta.png` |
| 4, 6, 10 y 14. Consola SAFE e informe de alarma | `docs/capturas/consola-safe/agregar-nodo.png`, `ficha-nodo-consola-asignada.png`, `ficha-nodo-sin-consola.png` | `informe-alarma.png`, `alarma-nodo-sin-gestion.png`, `credenciales-consolas-safe.png` |
| 14. Administración | `docs/capturas/demo-presentacion/cli.png`, `credenciales.png`, `usuarios.png`, `auditoria.png` | `validador.png`, `eventos.png`, `acerca-de.png` |

**Pantallas sin captura:** **Sistema → Respaldos** y **Operación → MIBs**. Respaldos se capturó, pero el servicio de respaldos no corría en el entorno de demostración y la pantalla mostraba el aviso «El servicio zt-backup no está respondiendo», que confundiría; conviene tomarla en una instalación con el servicio activo.
