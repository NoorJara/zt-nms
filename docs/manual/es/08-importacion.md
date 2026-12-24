# 08 · Importación masiva

**Objetivo.** Dar de alta, o **actualizar en bloque**, muchos nodos desde una planilla.
**Permisos.** Operador (Zabbix: administrador). **Requisitos.** Las credenciales que va a usar ya creadas por su **nombre**
([04 · Credenciales](04-credenciales.md)).

## El asistente

**Inventario → Importar** (o **Importar nodos** en la lista de Nodos). Son cuatro pasos, marcados arriba: **1. Importar**, **2.
Descubrir**, **3. Elegir qué monitorear** y **4. Verificar muestras**. En el paso 1 se elige entre **Importar nodos nuevos** y
**Actualizar nodos existentes**.

![Importar nodos](../../capturas/demo-presentacion/importar.png)
*Figura 1. Paso 1, con la tabla de columnas de la plantilla.*

## Procedimiento: importar nodos nuevos

1. Suba un **CSV o Excel**, o **pegue una lista** en el cuadro. **Descargar plantilla** entrega un CSV solo con el encabezado de las
   columnas que el sistema reconoce (coma, punto y coma o tabulador; UTF-8; hasta 5.000 filas). Con un Excel, las columnas se
   asignan en el paso siguiente y el archivo no se guarda. También hay importación desde **Zabbix** (archivo JSON o API; solo
   administradores).
2. Fije lo que vale para las filas que no lo traigan: rol por defecto, credenciales SNMP y SSH/Telnet (primaria y de respaldo),
   acceso CLI y política de monitoreo. Opciones: «solo crear los nodos, sin lanzar el discovery» (no recomendado) y «sobrescribir las
   coordenadas de los sitios que ya las tienen».
3. **Vista previa**: dice qué filas se importan y cuáles no, y por qué, y permite corregir el sitio antes de confirmar.
4. **Confirme.** Siguen las pantallas de progreso, resultados y la **revisión del lote**: qué se encontró, qué falta y qué
   monitorear. Allí se elige qué activar por capacidad y, al final, se **verifican las muestras**.

El **descubrimiento es siempre el completo**, igual que al agregar un nodo a mano: la importación solo acelera el ingreso de datos.

## La plantilla

Solo **`ip_gestion`** y **`sitio`** son obligatorias al importar nodos nuevos. Las columnas están descritas en
[IMPORTACION.md](../../IMPORTACION.md); las principales:

| Columna | Qué es |
|---|---|
| `ip_gestion` | IP con la que se monitorea el nodo. Es la clave y no puede repetirse |
| `sitio` | Nemónico del sitio; si no existe, se crea |
| `nodo`, `tipo_nodo`, `rol`, `vendor`, `modelo` | Nombre, tipo (ATN, ACSR, R6K, PE, OTRO), rol y pistas verificables |
| `credencial_snmp_primaria` / `_respaldo` | **Nombre** de una credencial SNMP ya guardada |
| `credencial_cli_primaria` / `_respaldo`, `protocolo` | Nombre de la credencial CLI y método (ssh, telnet o ninguno) |
| `categorias_monitoreo` | Categorías a monitorear (separadas por «;»); no recorta el descubrimiento |
| `latitud`, `longitud`, `nombre_sitio`, `tipo_sitio`, `region`, `comuna`, `direccion_sitio` | Datos del sitio, si es nuevo |
| `servidor_consola`, `puerto_linea`, `protocolo_consola`, `credencial_safe` | Consola SAFE del nodo |

**Un archivo nunca trae claves ni comunidades**: una columna que parezca contenerlas se rechaza.

## Actualizar nodos existentes

**Actualizar nodos existentes** corrige en bloque los campos que usted elija (nombre, IP, sitio, rol, tipo, credenciales por nombre,
acceso, pistas, datos del sitio), con **vista previa por cada cambio**, y conserva la identidad del nodo. Por defecto **guarda sin
redescubrir**; hay una opción explícita para identificar de nuevo si cambió la IP o la credencial SNMP primaria.

## Cuando el vendor no tiene el ítem: ítems por OID

La vista previa muestra una tabla de lo que se pide (CPU, RAM, interfaces, ópticas, OSPF, BGP, LLDP…) contra los vendors del lote:
«sí», «NO», «por CLI» o «?» (sin perfil: se sabrá al terminar el descubrimiento). Lo que falte se cubre con un **ítem por OID**:
nombre, OID numérico, tipo, unidad e intervalo, con **Probar lectura** (un SNMP GET de solo lectura contra un nodo del lote). Se
aplica solo a los nodos cuyo catálogo no tiene esa categoría; después es un ítem más del catálogo.

## Asignación masiva de credenciales

**Inventario → Credenciales → Asignar a nodos** asigna una credencial a muchos nodos: selección por página o por filtro completo,
revisión por nodo, confirmación con revalidación y reintento de los fallidos.

## Resultado esperado

Los nodos aparecen en **Inventario → Nodos**, descubiertos o en cola de descubrimiento, y la revisión del lote muestra la cobertura.

![Lista resultante](../../capturas/demo-presentacion/nodos.png)
*Figura 2. La lista de nodos tras la importación.*

> **Validación.** La importación se probó con planillas sintéticas de hasta 10.000 filas en laboratorio. La prueba con 100 equipos
> reales de una red de producción está pendiente.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| Filas que no se importan | La vista previa dice por qué: falta `sitio`, IP repetida o inválida, credencial inexistente |
| «Una columna parece contener claves» | Las credenciales van por nombre, nunca por valor |
| El Excel no reconoce mis columnas | Asígnelas a mano en el paso siguiente o descargue la plantilla |
| Las coordenadas del sitio no cambiaron | Marque «sobrescribir las coordenadas» (solo cambia sitios que ya las tenían) |

## Enlaces

- Anterior: [07 · Monitoreo](07-monitoreo.md) · Siguiente: [09 · Gráficos](09-graficos.md) · Columnas: [IMPORTACION.md](../../IMPORTACION.md)
