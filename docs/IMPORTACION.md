# Importación de nodos: plantilla CSV

La pantalla **Importar** (menú, o «Importar nodos y POPs» en la lista de Nodos) tiene un botón **Descargar plantilla**: un CSV solo con el
encabezado, con las columnas que el sistema reconoce, en este orden. Se completa desde Excel o desde la base de datos de origen y se sube
(o se pega) tal cual: si todas las columnas se reconocen, va directo a la vista previa, sin asignarlas a mano.

- Separador: coma, punto y coma o tabulador. Codificación UTF-8. Hasta 5.000 filas por carga.
- Al importar nodos nuevos, solo **`ip_gestion`** y **`sitio`** son obligatorias. Todo nodo pertenece a un POP: una fila sin `sitio` no se importa (la vista previa dice cuáles).
- Las **credenciales** se eligen por el **nombre de una ya guardada** (Credenciales SNMP / Credenciales CLI). Un archivo nunca trae claves ni
  communities: una columna que parezca contenerlas se rechaza.
- Lo que no traiga una fila lo completan las opciones del lote (credenciales, acceso CLI, política de monitoreo, categorías).
- El **discovery es siempre el completo**, igual que al agregar un nodo a mano; la importación solo acelera el ingreso de datos.

## Columnas (orden fijo)

| Columna | ¿Obligatoria? | Qué es |
|---|---|---|
| `ip_gestion` | sí | IP con la que se monitorea el nodo (SNMP/CLI). Es la clave: no puede repetirse. |
| `ip_safe` | no | Segunda IP (red de administración/segura). Solo informativa por ahora. |
| `sitio` | sí | Nemónico del POP donde está el nodo (p. ej. ZZ902). Si no existe, se crea. |
| `nodo` | no | Nombre/hostname. Si se deja vacío lo descubre el discovery. |
| `tipo_nodo` | no | ATN, ACSR, R6K, PE u OTRO. Informa y filtra; da el rol por defecto. |
| `latitud` | no | Latitud del POP (grados decimales; -33.45 o -33,45). |
| `longitud` | no | Longitud del POP (grados decimales; -70.66 o -70,66). |
| `credencial_snmp_primaria` | no | Nombre de una credencial SNMP ya guardada. |
| `credencial_snmp_respaldo` | no | Nombre de otra credencial SNMP guardada: se prueba si la primaria no responde. |
| `credencial_cli_primaria` | no | Nombre de una credencial CLI (SSH/Telnet) ya guardada. |
| `credencial_cli_respaldo` | no | Nombre de otra credencial CLI guardada: se prueba si la primaria es rechazada. |
| `protocolo` | no | Acceso CLI del nodo: ssh, telnet o ninguno. Vacío = hereda. |
| `categorias_monitoreo` | no | Categorías a monitorear, separadas por «;»: base (cpu, ram), interfaces (errores, descartes), optics, protocols (ospf, bgp), mpls, lldp, environment, alarms, transport_radio. |
| `rol` | no | PE, P, agregacion, acceso, transporte u otro. Vacío = el que da tipo_nodo. |
| `vendor` | no | Pista del fabricante (se verifica contra lo que dice el equipo). |
| `modelo` | no | Pista del modelo (se verifica contra lo que dice el equipo). |
| `nombre_sitio` | no | Nombre del POP (solo si el POP es nuevo; por defecto, el nemónico). |
| `tipo_sitio` | no | Tipo del POP: RE, POP, NOC o DATACENTER. |
| `region` | no | Región del POP. |
| `comuna` | no | Comuna del POP. |
| `direccion_sitio` | no | Dirección del POP. |
| `servidor_consola` | no | Consola SAFE: nombre o IP del servidor de consolas (no es `ip_safe`). Si no está registrado, un administrador lo registra al confirmar. |
| `puerto_linea` | no | Consola SAFE: puerto TCP de la línea; va junto con `servidor_consola`. |
| `protocolo_consola` | no | `telnet` o `ssh`. Vacío = el del servidor registrado; Telnet si es nuevo. |
| `credencial_safe` | no | Nombre de una credencial guardada. Vacío = pendiente de credencial SAFE. |
| `credencial_servidor_consola` | no | Credencial del servidor, solo para un servidor SSH nuevo. |
| `nombre_prompt` | no | Nombre exacto del prompt, si difiere del nombre del nodo o del sysName (solo administradores). |

## Notas

- **`ip_safe`** es informativa: ni el poller ni la CLI la usan todavía.
- **`tipo_nodo`** da el rol por defecto: ATN y ACSR → acceso, R6K → agregación, PE → PE, OTRO → otro. Una fila puede traer su propio `rol`.
- **`protocolo`** es el acceso CLI del nodo (ssh, telnet o ninguno). La versión de SNMP la define la credencial elegida; los traps se activan en la
  credencial («usar para traps»).
- **`categorias_monitoreo`** elige qué se **monitorea** de lo descubierto; no recorta el discovery. Acepta los nombres del catálogo y sinónimos
  (cpu, ram → base; errores, descartes → interfaces; ospf, bgp → protocols). `procesos` y `eigrp` no están en ningún perfil: se avisan y se definen como
  ítem manual.
- **Política de monitoreo del lote:** se elige en la pantalla (no en el archivo) y se aplica a cada nodo cuando termina su discovery.
- **Credencial SNMP de respaldo:** si la primaria no responde, el discovery prueba la de respaldo antes de marcar el nodo como no alcanzable; la que
  responde pasa a ser la principal y queda un evento en el historial.
- **Coordenadas:** latitud y longitud van juntas; se acepta coma decimal. Un punto válido fuera de Chile solo da una nota (¿invertidas?).
  Para corregir las de POP ya existentes, marque «sobrescribir las coordenadas».

## Qué se puede monitorear y los ítems por OID (vista previa)

La vista previa muestra una tabla con lo que se pide (CPU, RAM, procesos, interfaces, ópticas, errores, OSPF, EIGRP, BGP, LLDP) contra los
vendors del lote: «sí» (los perfiles lo describen), «NO» (ningún perfil lo cubre), «por CLI» (LLDP, requiere credencial CLI) o «?» (vendor
sin perfil: se sabrá al terminar el discovery). Lo que falta se cubre con un **ítem por OID**: nombre, OID numérico, tipo, unidad e intervalo,
con «Probar lectura» (un SNMP GET de solo lectura contra un nodo del lote). Se puede guardar sin probar: queda «no verificado».
El ítem se aplica a cada nodo al terminar su discovery y **solo a los nodos cuyo catálogo no tiene esa categoría**; después es un ítem
del catálogo como cualquier otro (categoría «Ítems por OID», mismo poller, historial y alertas) y el re-discovery no lo marca como desaparecido.

## Verificar una muestra

En la vista previa, «Verificar muestra» consulta (solo lectura, 3 s de espera) un nodo por vendor y tipo, hasta 10: identidad, interfaces y CPU.
Cada fila carga su resultado por separado y no bloquea la importación. Es una muestra: no guarda nada y no reemplaza al discovery.

## Umbrales de alerta del lote

Con el módulo `alerting` activo, la vista previa permite definir **umbrales para los nodos de esa importación** (métrica de la lista de las reglas
incorporadas, condición, umbral, recuperación, duración y severidad). Es una capa entre la global y la de nodo: pisa las reglas globales, la
pisa una regla de nodo o de ítem, y no alcanza a nodos de otros lotes. Una regla «desactivar esta severidad» del lote quita esa alerta para el lote.
Valen también para los nodos ya importados (el evaluador las lee en cada pasada) y se ven en Alertas → Reglas como «lote …».

## Un nodo suelto: lo mismo que en la importación

En la ficha de cada nodo, la sección **«Qué monitorear»** reutiliza los mismos bloques de la vista previa: la tabla de categorías (los selectores de una
política de monitoreo, prellenada con las reglas del nodo; **Guardar y activar** activa de inmediato), la tabla «qué se puede monitorear» calculada con el
**catálogo real** del nodo (sí / NO / por CLI) y el formulario de ítem por OID (probar lectura de solo lectura, guardar «no verificado»). Un ítem por OID de un
nodo entra a su catálogo (categoría «Ítems por OID») y se monitorea con el mismo poller, historial y alertas. Necesita el rol operador.

El **tipo de nodo** se sugiere solo tras identificar el equipo cuando el perfil lo declara (hoy: ATN de Huawei) y el campo está vacío; se marca «detectado por el perfil»
y se puede cambiar. Un tipo elegido por el operador nunca se pisa.

## Elegir ítem por ítem (ficha del nodo)

En «Qué monitorear» de un nodo ya descubierto, cada categoría se expande y muestra los ítems que el descubrimiento encontró, con una casilla por ítem (★ = recomendado). Parten de la regla guardada arriba; marcar o desmarcar uno actúa al instante y queda como excepción de ese nodo (la regla no cambia, y un re-descubrimiento la respeta). Desmarcar un ítem que se monitoreaba lo desactiva; su histórico se conserva. En la importación todavía no hay catálogo, por eso allí solo se elige por categoría; el detalle se hace después en cada nodo.

## Ítems por comando CLI (ficha del nodo)

Para lo que SNMP no da: en «Qué monitorear» del nodo, «Ítem por comando CLI». Se elige un comando de la lista permitida del equipo (solo lectura, sin parámetros), una expresión regular y si se extrae el primer valor capturado o la cantidad de coincidencias. «Probar expresión» funciona con una salida pegada (no toca el equipo) o corriendo el comando una vez. Se lee como mínimo cada 300 s, por una sesión y con un máximo de 10 ítems CLI por nodo. Si el comando falla o la expresión no encuentra nada, el ítem lo dice.



## La tabla «Qué monitorear»: las mismas opciones en todas partes

Cada categoría muestra siempre su lista de opciones en español simple (p. ej. Salud del nodo: CPU, RAM, Temperatura, Voltaje, Velocidad de ventiladores, Uptime), marcadas por defecto las ★, más «otros de esta categoría» para lo que no está en la lista. En la **ficha del nodo** cada opción dice si el nodo la tiene (con el valor leído en el descubrimiento) o que no está disponible por SNMP estándar, y ofrece el ítem por OID o por comando CLI. En la **importación** todavía no hay catálogo: cada opción dice qué perfiles la describen. La regla guarda solo las opciones marcadas; cada nodo aporta lo que tenga detrás.

## Excel: la pantalla «asignar columnas» también lleva «Lo que se aplica a este lote»

Cuando el Excel no trae todos los encabezados reconocidos, la pantalla de columnas muestra la misma sección que la de pegar lista/CSV (es el mismo componente, `_bulk_defaults.html`): POP por defecto, credencial SNMP y CLI primaria/respaldo **ya guardadas**, acceso CLI. **Qué monitorear no se elige en ninguno de los tres pasos previos al escaneo** (subir, asignar columnas, revisar y confirmar; tampoco en «Avanzado»): el escaneo guarda lo observado sin activar nada nuevo y se elige después, en masa. Valen para las filas que el archivo no resuelve (sin columna de credenciales, o con un POP que no se reconoce). Lo elegido en la pantalla de subida llega preseleccionado. Las credenciales siguen sin leerse jamás de un archivo.


## Después de importar: elegir qué monitorear y verificar (lotes de 100 a 1.000 nodos)

0. El recorrido es: cargar Excel → asignar columnas (los encabezados `EQUIPO_IP`, `EQUIPO_NOMBRE`, `EQUIPO_MPU`, `EQUIPO_REGION` y `EQUIPO_POP` se reconocen solos como IP de gestión, hostname, modelo, región y POP, y se pueden corregir) → revisar y confirmar → escanear → elegir qué monitorear. Desde el avance de la importación, **«Elegir qué monitorear»** está visible en cuanto hay discovery, y trabaja sobre lo ya guardado: no repite el barrido.
1. En la vista previa, **«Importar y descubrir»** crea los nodos y hace el discovery completo (escalonado). El catálogo de cada nodo se **guarda y no se activa nada nuevo** hasta que usted elija
   («Descubrir y aplicar esta política automáticamente» solo aparece si eligió una selección para el lote, y activa sin revisión).
2. Al terminar, **«Elegir qué monitorear»** agrupa lo descubierto por capacidad (**Salud, Interfaces, Ópticas, Routing, MPLS, Topología, Alarmas y Transporte**, y al final **«Otras capacidades descubiertas»** con lo que el vocabulario no nombra), con filtros por POP, rol, familia y resultado del discovery, y distingue **encontrada**, **no observada**
   (el discovery del nodo se completó y no estaba) y **pendiente de verificar** (discovery parcial, fallido o sin terminar). Antes de activar dice cuántos ítems y nodos se activarían, **con qué intervalo y cuáles ya estaban activos**, y solo deja confirmar esos números. «Ver brechas» explica el motivo conocido y ofrece reintentar el discovery, verificar la clave SSH, probar un OID, importar una MIB o incorporar un comando autorizado, según corresponda.
3. **Activar la selección** trabaja sobre el catálogo guardado, por tandas, sin volver a consultar los equipos; repetirla no duplica nada ni cambia las excepciones de un nodo. Puede activar lo ya
   descubierto aunque otros nodos del lote sigan pendientes (incluidos los que esperan verificar su clave SSH): vuelva a aplicar la misma selección cuando terminen.
4. **«Verificar el resultado»** cuenta los ítems como *esperando primera muestra*, *midiendo* (hay una muestra válida posterior a la activación) y *error de lectura*; cada contador abre su lista.
   Para cubrir una capacidad que un equipo no expone, el detalle de la brecha lleva al nodo (ítem por OID, comando CLI o script) y a las MIBs.


## Sitio como dato del nodo (ADR-063)

- La operación es **por nodos**: «Inventario → Nodos» es la única entrada. El **sitio** (el nemónico, p. ej. `ZL508`) es un dato del nodo: se busca (el buscador de Nodos también encuentra sitios), se filtra («Sitio») y se cambia en masa con **«Cambiar de sitio los seleccionados…»**.
- **Importar nodos** (ya no existe «Solo POPs planificados»). El sitio de cada fila sale, en este orden, de la **columna del archivo**, de las **reglas de nomenclatura** (p. ej. `CSG-NOMBRE-ZL508` → `ZL508` con la regla de Ericsson; se editan en «Reglas de nomenclatura») o del sitio por defecto del lote. La **vista previa** muestra el resultado y de dónde salió («del archivo», «por nomenclatura», «corregido») y permite **corregirlo por fila** o darle el mismo sitio a todas las filas sin sitio; un sitio que no existe se crea al confirmar.
- **Sin segunda limpieza:** un sitio que queda sin nodos al borrar o mover nodos se quita solo (en el borrado en masa viene marcado «Eliminar también los sitios que queden vacíos»). Se **conserva** el sitio que tenga credenciales, acceso o políticas propias, o que el grafo externo liste con equipos de transporte; el resultado dice cuáles y por qué. Los sitios vacíos que ya había **no se tocan** salvo que el operador los limpie desde «Sitios (avanzado)».
- **Acceso y credenciales del sitio** (perfil SNMP, método y puerto CLI, lista de credenciales CLI que heredan los nodos) se configuran desde la **ficha del nodo**, en «Acceso y credenciales del sitio», y en el lote al importar. Las coordenadas y el tipo del sitio también se editan ahí.


## Probar un OID en varios nodos desde «Ver brechas» (ADR-065)

Después del discovery, en «Elegir qué monitorear → Ver brechas» se marcan los nodos (por página, parcial, o todos los de la brecha) y se usa **«Probar un OID en los seleccionados»**: OID, nombre de la métrica, tipo, unidad e intervalo. Con el OID de una **columna de tabla** se listan las instancias de cada nodo (sus índices pueden ser distintos) y se eligen; si hace falta, la columna de nombre (p. ej. `ifDescr`) las rotula. Nada se activa hasta **«Revisar la activación…»** (nodos, instancias, métrica, tipo, unidad, intervalo, ítems nuevos / ya activos / excepciones) y **«Confirmar»**; repetir no duplica y no reactiva lo que se apagó a mano. Luego se sigue en «esperando primera muestra / midiendo / error de lectura».


## Interfaces por estado y descripción en «Elegir qué monitorear» (ADR-066)

En la sección **Interfaces**: «Todas las interfaces descubiertas» o «Filtrar interfaces» (solo UP, físicas, con tráfico, y la **descripción `ifAlias`** con textos a incluir —cualquiera o todos— y a excluir; las interfaces **sin descripción** se marcan y se eligen incluirlas o excluirlas). Marque además qué medir (estado, tráfico, errores, descartes…). «Ver qué se activaría» muestra nodos, interfaces e ítems, cuáles ya están activos y la **lista revisable**. **UP solo decide qué se activa ahora**: una interfaz que después cae sigue monitoreándose y su caída se registra; los redescubrimientos conservan lo activado y las excepciones; repetir no duplica. «Guardar esta selección como política reutilizable» deja los criterios para futuros descubrimientos (y, si se pide, para los redescubrimientos de este lote).


## Actualizar nodos que ya existen (ADR-067)

**Importar nodos** tiene dos operaciones (pestañas arriba): *Importar nodos nuevos* (las columnas obligatorias son `ip_gestion` y `sitio`) y *Actualizar nodos existentes*, que corrige datos
de nodos ya creados. Las columnas obligatorias **de la actualización** son: una columna que **identifique** cada nodo —su **IP de gestión actual** (`ip_gestion`) o su **nombre actual**
(`nodo`)— y **al menos una columna** de un campo a cambiar. `sitio` no es obligatorio aquí: si está, mueve el nodo a otro POP que ya existe. Hay una plantilla propia
(«Descargar plantilla de actualización») y la pantalla explica sus columnas.

1. **Cargar y asignar columnas** (pegar, CSV o Excel). Para **renombrar** use `nodo` (nombre actual) y `nodo_nuevo` (nombre nuevo); para **cambiar la IP**, `ip_gestion` (actual) e `ip_nueva`
   (nueva): nunca la misma columna para las dos.
2. **Elegir los campos**: nombre, IP de gestión, IP safe, sitio, rol, tipo de nodo, credenciales SNMP y CLI (por **nombre de una guardada**), acceso y puerto CLI, vendor y modelo (son las
   **pistas** del operador; lo que el equipo reporta no se edita) y, del **sitio**, coordenadas, región, comuna, dirección y tipo de sitio. La pantalla marca los campos cuya columna existe.
3. **Solo lo elegido cambia.** Una columna sin asignar queda fuera; una **celda vacía conserva** el valor; para **borrar** un valor opcional escriba `[borrar]` (rol, sitio, IP y coordenadas no se borran).
4. **Vista previa por cambio**: nodo, campo, valor actual → nuevo, y las filas *sin coincidencia*, *ambiguas*, *inválidas* y *en conflicto* (IP ya usada, valores contradictorios para un sitio compartido).
   Los datos del **sitio** los comparten todos sus nodos: la tabla «alcance» los lista todos y hay que reconocerlo para confirmar.
5. **Confirmar.** El nodo conserva su identidad (id, historial, muestras, monitoreo) al cambiar nombre o IP. Cada valor se revalida: si cambió desde la vista previa queda como **conflicto** y no se pisa;
   repetir la confirmación no duplica nada.
6. **Consultar resultados.** La confirmación actualiza el inventario y conserva la selección de monitoreo por defecto. Para volver a descubrir los nodos cuya **IP de gestión o credencial SNMP primaria** cambió, marca la casilla opcional antes de confirmar. Comienza por identificación y continúa con sus etapas dependientes. Si cambia el **acceso CLI**, la identidad SSH se verifica en la primera conexión.

**Campos personalizados:** el inventario todavía no los tiene (agregarlos requiere ampliar el modelo); una columna que no esté en la lista se ignora al no asignarla.

## Consolas SAFE de nodos que ya existen (ADR-100)

En **Importar → Actualizar nodos existentes**, botón «Plantilla de consolas SAFE». Columnas:

| Columna | Qué es |
|---|---|
| `ip_gestion` | Identifica el nodo. |
| `nodo` | Nombre exacto y único; se usa solo si `ip_gestion` está vacía. |
| `servidor_consola` | Nombre o IP del servidor de consolas ya registrado (no es la «IP safe»). |
| `puerto_linea` | Puerto TCP de la línea. |
| `credencial_safe` | Opcional: nombre de una credencial guardada. |
| `nombre_prompt` | Opcional, solo administradores: nombre exacto esperado en el prompt. |

Puede cargar primero direcciones y puertos: la línea queda «Pendiente de credencial SAFE». Una celda vacía conserva el
valor. Repetir una carga ya aplicada muestra «Sin cambios». Importar no abre sesiones de consola. Los servidores se
registran antes en **Credenciales → Consolas SAFE**. Al agregar un nodo, la sección «Consola SAFE» hace lo mismo.

Desde ADR-101 una línea es la **dirección del servidor más el puerto**: dos registros con la misma dirección no pueden dar
la misma línea a dos nodos. Si ya hay un conflicto, la ficha de cada nodo y «Consolas SAFE» lo muestran, la línea no se
abre y se resuelve quitándola en la ficha del nodo que no corresponda. Al **importar nodos nuevos** las mismas columnas
crean la asociación al confirmar; para un nodo que ya existe use «Actualizar nodos existentes».

