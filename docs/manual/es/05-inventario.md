# 05 · Inventario: nodos, sitios y fichas

**Objetivo.** Dar de alta equipos, encontrarlos y entender su ficha.
**Permisos.** Operador (agregar, editar, borrar); lectura (ver).
**Requisitos.** Al menos una credencial SNMP ([04 · Credenciales](04-credenciales.md)).

## Conceptos

- **Nodo**: un equipo de red que zt-nms descubre y monitorea.
- **Sitio** (POP): donde está el equipo, con un **nemónico**. **Todo nodo pertenece a un sitio.** El sitio es un dato del nodo: no
  hay un alta de sitios aparte; si el nemónico no existe, se crea junto con el nodo (nombre, tipo, latitud y longitud).
- **Rol y tipo de nodo**: ATN, ACSR, R6K, PE u OTRO informan y filtran; dan el rol por defecto (ATN/ACSR → acceso, R6K →
  agregación, PE → PE).

## Procedimiento: agregar un nodo

**Inventario → Agregar nodo** (o el botón **Agregar nodo** de Inicio y de la lista de Nodos).

| Campo | Qué poner |
|---|---|
| **IP de gestión** | La que usan SNMP y CLI. Es la clave: no puede repetirse |
| **IP safe** | Opcional; hoy es solo informativa |
| **Sitio** | Nemónico del sitio |
| **Nombre del nodo**, **Tipo de nodo**, **Rol** | Opcionales: lo que falte lo completa el descubrimiento |
| **Credencial SNMP primaria** | «heredar» o un perfil guardado; **+ Nueva credencial** crea uno sin salir |
| **Acceso SSH/Telnet** | Método (heredar, SSH o Telnet), credencial, puerto y credenciales de respaldo |
| **Consola SAFE** | Opcional: servidor, protocolo, puerto de la línea y credencial |
| **Avanzado** | Nombre exacto del prompt, credencial SNMP de respaldo, pistas de fabricante y modelo |

**Probar credenciales** comprueba que el equipo responde. En **Qué monitorear** hay tres modos: **Descubrir y elegir después**
(el predeterminado), **Aplicar automáticamente lo heredado** y **Aplicar automáticamente una política guardada**. Luego **Agregar e
incorporar** crea el nodo y lanza su descubrimiento.

![Alta de nodo](../../capturas/demo-presentacion/agregar-nodo.png)
*Figura 1. Formulario de alta.*

![Alta con la sección Consola SAFE](../../capturas/consola-safe/agregar-nodo.png)
*Figura 2. La sección «Consola SAFE» del alta, plegada por defecto.*

## La lista de nodos

**Inventario → Nodos**.

- **Filtros**: Buscar (IP, nombre, modelo), Sitio, Vendor, Rol, Tipo de nodo y Monitoreo.
- **Columnas**: nodo e IP, tipo, equipo (vendor y modelo), sistema operativo, sitio, estado SNMP, estado (UP/DOWN), monitoreo,
  incorporación y cuántos ítems de catálogo se detectaron (el enlace «N ítems» abre el catálogo).
- **Exportar** el inventario a Excel o CSV (nodos, sitios, componentes, interfaces).
- **Acciones sobre los seleccionados**: **Borrar los seleccionados** (pide confirmación y muestra qué se pierde), **Cambiar de
  sitio**, **Aplicar política a los seleccionados** y **Activar/desactivar un ítem**.

![Lista de nodos](../../capturas/demo-presentacion/nodos.png)
*Figura 3. Inventario → Nodos.*

## La ficha de un nodo

Al abrir un nodo se ve su **ficha**: nombre de inventario, `sysName` observado, IP, sitio, rol, vendor, familia, modelo, sistema
operativo, perfil de identificación, `sysObjectID`, `sysDescr`, la credencial SNMP usada y su última consulta, la CLI (**Acceso CLI
y consola de solo lectura**, **Vecinos LLDP**, **Impacto si cae**) y la consola SAFE.

Desde la ficha: **Editar nombre**, **Re-descubrir** (repite todo el descubrimiento) y **Preguntar por este equipo** (abre el
asistente con ese contexto).

![Ficha de un nodo](../../capturas/demo-presentacion/ficha-atn.png)
*Figura 4. Ficha de un nodo ya descubierto.*

| Con una línea de consola | Sin consola |
|---|---|
| ![Con consola](../../capturas/consola-safe/ficha-nodo-consola-asignada.png) | ![Sin consola](../../capturas/consola-safe/ficha-nodo-sin-consola.png) |

*Figura 5. La identidad de la línea aparece «pendiente de verificación» hasta que un administrador la confirma.*

## Sitios

**Inventario → Sitios** (avanzado) lista los sitios con tipo, estado, coordenadas y cantidad de nodos. Sirve para limpiar sitios
vacíos y editar sus datos; el estado de un sitio sale de sus nodos.

![Sitios](../../capturas/demo-presentacion/sitio.png)
*Figura 6. Lista de sitios.*

## Resultado esperado

El nodo aparece en la lista con su identificación (vendor, familia, modelo, sistema operativo) y su catálogo.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| La IP ya está en uso al agregar | La IP de gestión es la clave y no puede repetirse: busque el nodo en la lista |
| El nodo se guardó pero no se identificó | La ficha dice el motivo (credencial, red). Corrija y use **Re-descubrir** |
| Quiero corregir IP, sitio, rol o credenciales de muchos nodos | **Importar → Actualizar nodos existentes** ([08 · Importación masiva](08-importacion.md)): corrige en bloque los campos elegidos, con vista previa de cada cambio |

## Enlaces

- Anterior: [04 · Credenciales](04-credenciales.md) · Siguiente: [06 · Descubrimiento](06-descubrimiento.md)
