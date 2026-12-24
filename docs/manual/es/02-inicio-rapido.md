# 02 · Inicio rápido: su primer equipo monitoreado

**Objetivo.** Dejar un equipo identificado, con sus datos a la vista y alertas, en unos 15 minutos.
**Permisos.** Un administrador para crear la credencial; un operador alcanza para agregar el nodo y elegir qué monitorear.
**Requisitos.** zt-nms instalado ([INSTALL.md](../../INSTALL.md)); la IP de gestión de un equipo con SNMP habilitado y su
comunidad v2c (o usuario v3); acceso de red desde el servidor de zt-nms a ese equipo.

> **Antes de cargar datos reales**, lea en INSTALL.md «Acceso web: red de gestión o proxy HTTPS» (sección 2.6): sin HTTPS, las
> contraseñas viajan en claro por la red.

## Paso 1. Ingresar y cambiar la contraseña

Abra `http://<servidor>:8480` (el puerto lo elige la instalación). El instalador mostró **una sola vez** una *contraseña
temporal* para el administrador `admin`.

![Pantalla de ingreso](../../capturas/demo-presentacion/ingreso.png)
*Figura 1. Pantalla de ingreso.*

La primera vez zt-nms le pide cambiarla antes de seguir: **Contraseña actual**, **Contraseña nueva** y **Repetir contraseña nueva**
(mínimo 10 caracteres y distinta del nombre de usuario).

![Cambio de contraseña](../../capturas/demo-presentacion/cambiar-contrasena.png)
*Figura 2. Cambio de contraseña obligatorio en el primer ingreso.*

## Paso 2. Crear una credencial SNMP

*Rol: administrador.* **Inventario → Credenciales → SNMP**: cree un perfil v2c (comunidad) o v3 y elíjalo en **Perfil por
defecto** si quiere que lo usen todos los nodos. Los secretos se guardan cifrados y no se vuelven a mostrar. **Probar
credenciales** comprueba el perfil contra una IP antes de usarlo.

![Credenciales](../../capturas/demo-presentacion/credenciales.png)
*Figura 3. Inventario → Credenciales.*

## Paso 3. Agregar el nodo

**Inventario → Agregar nodo**:

1. **IP de gestión**: la que usarán SNMP y CLI.
2. **Sitio**: el nemónico del sitio donde está el equipo. Si no existe, se crea junto con el nodo (aparece **Datos del sitio si es
   nuevo**).
3. **Credencial SNMP**: «heredar» (usa el perfil por defecto) o elija un perfil guardado.
4. En **Qué monitorear** deje **Descubrir y elegir después** para los primeros equipos.
5. **Probar credenciales** (opcional pero recomendado) y luego **Agregar e incorporar**.

![Formulario de alta de nodo](../../capturas/demo-presentacion/agregar-nodo.png)
*Figura 4. Formulario de alta. Los campos avanzados (prompt, credencial de respaldo, pistas de fabricante) están plegados.*

Al guardar, zt-nms identifica el equipo y descubre sus interfaces, vecinos y el catálogo de lo que expone. Si el equipo no
responde, el nodo se guarda igual y la ficha dice el motivo.

## Paso 4. Revisar la ficha

**Inventario → Nodos →** el nodo. La **ficha** muestra el nombre, el fabricante, la familia, el modelo, el sistema operativo y la
credencial usada. Si una etapa del descubrimiento falló, indica el motivo; **Re-descubrir** repite todo el descubrimiento.

![Ficha de un nodo](../../capturas/demo-presentacion/ficha-atn.png)
*Figura 5. Ficha de un nodo ya descubierto.*

## Paso 5. Elegir qué monitorear

Desde la ficha, **Abrir catálogo**. Marque lo que quiere recolectar, pulse **Revisar selección** y confirme con **Activar monitoreo de N ítems**. El detalle está en [07 · Monitoreo](07-monitoreo.md).

![Catálogo del nodo](../../capturas/demo-presentacion/catalogo.png)
*Figura 6. Catálogo con los ítems recomendados marcados (★).*

## Paso 6. Ver los primeros datos

Después de la primera ronda de recolección (de unos segundos a unos minutos, según el intervalo), **Datos** en el nodo muestra los
gráficos de lo que activó, con un selector de **Período**.

![Series de tiempo de un nodo](../../capturas/demo-presentacion/datos.png)
*Figura 7. Gráficos de lo que se está monitoreando.*

![Demo: el flujo completo, de Inventario → Nodos hasta el monitoreo activado](../../capturas/demo-presentacion/demo-agregar-nodo-en.gif)
*Figura 8. El flujo completo en una animación (interfaz en inglés, equipo simulado del laboratorio).*

## Resultado esperado

- El nodo aparece en **Inventario → Nodos** con su identificación completa.
- **Inicio** cuenta el nodo en «Disponibilidad de nodos».
- Los ítems que usted confirmó muestran datos en **Datos**.

## Qué tráfico genera zt-nms hacia un equipo

Con **Descubrir y elegir después** no se recolectan métricas hasta que usted las confirme, **pero el equipo no queda sin
consultas**. Mientras tanto zt-nms:

- comprueba que responda por SNMP **cada 5 minutos** si tiene un perfil SNMP aplicable y el recolector todavía no lo cubre
  (`ZTNMS_STATUS_CHECK_S`);
- lo **redescubre** completo **cada 24 horas** de fábrica (`ZTNMS_REDISCOVERY_INTERVAL_S`; una política puede cambiarlo y fijar una
  ventana horaria);
- con acceso CLI y si la política lo permite, vuelve a leer los **vecinos LLDP cada 12 horas**.

Una vez activados los ítems, se suman las lecturas a los intervalos que usted eligió.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| El nodo queda «sin monitorear» y sin identificar | La IP de gestión, el perfil SNMP elegido (¿comunidad o usuario v3 correctos?) y que el equipo permita SNMP desde la IP del servidor |
| La ficha dice «CLI pendiente de verificar» | zt-nms no envía credenciales a un equipo cuya identidad SSH no haya aceptado un administrador: acéptela en **Operación → CLI → Identidad SSH de los equipos** |
| El catálogo está vacío | El descubrimiento no terminó o falló: mire el motivo en la ficha y use **Re-descubrir** |
| No aparecen datos en **Datos** | ¿Confirmó la selección? Marcar no activa nada. Revise **Sistema → Salud** (último trabajo útil y próximo sondeo previsto) |

## Enlaces

- Siguiente: [03 · Interfaz de usuario](03-interfaz.md)
- Instalación y primeros pasos del administrador: [INSTALL.md](../../INSTALL.md)
