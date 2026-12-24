# 19 · Casos prácticos

Cuatro escenarios completos, con los pasos reales de la interfaz. Los nombres de equipos y sitios son del laboratorio sintético.

## Caso 1 · Incorporar un Huawei ATN (equipo de acceso) y monitorear lo importante

**Meta.** Dejar un equipo Huawei ATN identificado, con interfaces, ópticas y sensores a la vista, y alertas.

1. **Inventario → Credenciales → SNMP**: cree o confirme la credencial del equipo y compruébela con **Probar credenciales**.
2. **Inventario → Agregar nodo**: IP de gestión, sitio, **Tipo de nodo: ATN** (da el rol de acceso por defecto), credencial SNMP y, si quiere vecinos LLDP, acceso CLI con su credencial.
   Deje **Descubrir y elegir después**. **Agregar e incorporar**.
3. Si usó SSH, acepte la identidad del equipo en **Operación → CLI → Identidad SSH de los equipos**.
4. Abra la ficha: compruebe que el vendor sea Huawei y revise familia, modelo y sistema operativo (zt-nms lo deduce de `sysObjectID` y `sysDescr`; la pista de vendor del alta solo se verifica contra eso). Si algo falló, lea el motivo y use **Re-descubrir**.
5. **Abrir catálogo**: marque los ítems recomendados (★) de **Sistema** e **Interfaces** y los de **Ópticas** si el equipo los tiene;
   **Revisar selección → Activar monitoreo de N ítems**.
6. Pasados unos minutos, **Datos** muestra los gráficos; las reglas de métricas ya vigilan lo activado.

![Ficha de un equipo de acceso](../../capturas/demo-presentacion/ficha-atn.png)

**Resultado.** Equipo identificado, métricas activas y alertas vigilando.

## Caso 2 · Diagnosticar un `linkDown`

**Meta.** Entender por qué se abrió una alerta de interfaz caída.

1. En **Inicio**, pulse el contador de alertas críticas o abra **Monitoreo → Alertas → Activas**.
2. Abra la alerta: origen (trap o métrica), nodo, interfaz y la **evidencia**. En **Traps recibidos** el trap `linkDown` aparece
   asociado a su nodo e interfaz.
3. Compruebe el estado en vivo: **Operación → Validador** sobre ese nodo, o la consola de **CLI** con el comando de interfaces.
4. Mire **Impacto si cae** en la ficha para saber qué vecinos dependen del equipo.
5. Si necesita ayuda, **Preguntar por esta alarma** abre el asistente acotado a esa alerta.
6. **Reconozca** la alerta. Se cerrará sola cuando un sondeo posterior muestre la interfaz «up».

![Una alerta abierta por un trap](../../capturas/demo-presentacion/alerta-trap.png)

**Resultado.** Causa y alcance conocidos, alerta reconocida y cierre con evidencia.

## Caso 3 · Importar 100 equipos

**Meta.** Cargar una planilla completa sin hacerlo uno por uno.

1. Cree antes las credenciales SNMP y CLI que va a usar, con nombres claros.
2. **Inventario → Importar → Descargar plantilla**. Complete al menos `ip_gestion` y `sitio`; use `credencial_snmp_primaria` con el
   **nombre** de una credencial guardada. Nunca ponga claves en el archivo.
3. Suba el archivo. Fije la política del lote, o deje «elegir después».
4. Revise la **vista previa**: qué filas se importan, cuáles no y por qué. Corrija el archivo o los sitios y confirme.
5. Siga el progreso y la **revisión del lote**. Elija qué monitorear por capacidad y, al final, **verifique las muestras**.
6. Para corregir algo después en bloque (sitio, rol, credenciales), use **Actualizar nodos existentes**, con vista previa por cambio.

> El volumen se probó con planillas sintéticas de hasta 10.000 filas; con 100 equipos reales de producción está pendiente.

**Resultado.** Los nodos quedan descubiertos y con la política aplicada.

## Caso 4 · Diagnóstico con el asistente de IA

**Meta.** Saber qué revisar primero ante un equipo que no responde.

1. Abra la alerta «nodo sin respuesta». Verá el **informe de transporte y evidencia** y los intentos de diagnóstico (ICMP, SNMP, CLI y,
   si fallan, la consola SAFE).
2. **Preguntar por esta alarma** y escriba «¿qué reviso primero?».
3. Lea la respuesta con sus **Referencias** y **Cómo se obtuvo esta respuesta**. Si pide un diagnóstico en vivo, confirme el botón
   que nombra el equipo: escribir no conecta.
4. Cierre con la **Entrega de turno** para dejar el resumen al próximo turno.

![El asistente con un equipo](../../capturas/demo-presentacion/ia-nodo.png)

**Resultado.** Una lista de revisión con evidencia y lo que falta por establecer, sin acciones automáticas sobre la red.

## Enlaces

- Anterior: [18 · Problemas](18-problemas.md) · Siguiente: [20 · Glosario](20-glosario.md)
