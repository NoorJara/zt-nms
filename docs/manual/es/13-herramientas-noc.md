# 13 · Herramientas de operación: CLI, validador y eventos

**Objetivo.** Consultar un equipo en vivo, de forma segura, y seguir lo que pasó en la red.
**Permisos.** Operador (CLI y Validador); lectura (Eventos). **Requisitos.** Para la CLI, método de acceso y credencial en el nodo
con su identidad SSH aceptada ([04 · Credenciales](04-credenciales.md)).

## Operación → CLI (solo lectura)

Lista los nodos con su sitio, IP, vendor y un **estado de acceso**: **Listo**, **Aceptar** (falta aceptar su identidad), **Revisar
clave**, **Configurar** o **Sin acceso**. **Abrir consola** muestra un **menú** de comandos `display`/`show` de la lista permitida del
perfil del equipo: **no hay texto libre ni modo configuración**, y cada ejecución queda **auditada** con quién, qué y cuándo.

![CLI de solo lectura](../../capturas/demo-presentacion/cli.png)
*Figura 1. Operación → CLI: nodos y estado de acceso.*

Además, **Identidad SSH de los equipos** reúne las claves de los equipos: se acepta con «Confiar y continuar», uno a uno o en lote.
Una clave aceptada que cambia bloquea el acceso hasta revisarla.

## Operación → Validador

Lee **en vivo** interfaces, errores y potencias de un nodo o de un sitio. Es la lectura directa del equipo, a diferencia de **Inicio**,
que muestra las últimas lecturas guardadas del recolector.

![Validador](../../capturas/demo-presentacion/validador.png)
*Figura 2. Validador: lectura en vivo.*

## Operación → Eventos

Registro de lo que pasó en la red o en el alta: nodo agregado, descubrimientos, cambios de estado, con filtros por nodo, tipo y
fechas. Cada evento muestra el nombre del equipo **como era en ese momento**. **No es la auditoría** (quién hizo qué; ver
[15 · Administración](15-administracion.md)).

![Eventos](../../capturas/demo-presentacion/eventos.png)
*Figura 3. Operación → Eventos.*

## Operación → MIBs

**Base de MIBs**: busca un OID o un nombre y lo resuelve (OID, nombre y tipo, con **Ver detalle**), muestra cuántos módulos
estándar vienen incluidos y cuántos importó usted, y permite **Importar MIBs** (archivos `.mib`, `.my`, `.txt` o un `.zip`) con
**Ver módulos** para revisar el estado de cada una. Una MIB que «falta dependencia» pide importar primero el módulo indicado; las
que lo esperaban se recompilan solas.

![Base de MIBs: resolver un OID o nombre](../../capturas/demo-presentacion/mibs-busqueda.png)
*Figura 4. Operación → MIBs: `IF-MIB::ifDescr` resuelto a su OID.*

![Módulos MIB](../../capturas/demo-presentacion/mibs-modulos.png)
*Figura 5. Módulos MIB: incluidos con zt-nms e importados, con su estado («completo» o «parcial»).*

## Resultado esperado

La consola ejecuta solo comandos de la lista, la salida llega al navegador y la ejecución queda en la auditoría.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| El nodo aparece «Aceptar» o «Revisar clave» | Falta aceptar la identidad SSH, o la clave cambió: revísela antes de continuar |
| «Sin acceso» o «Configurar» | El nodo no tiene método CLI o credencial: configúrelos en su ficha |
| Quiero un comando que no está en el menú | Solo se ofrecen comandos de la lista permitida del perfil; no hay texto libre |

## Enlaces

- Anterior: [12 · Topología](12-topologia.md) · Siguiente: [14 · Inteligencia artificial](14-ia.md)
