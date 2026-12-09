# Lo que está bloqueado por datos o decisiones tuyas (2026-11-26)

Todo lo demás del ROADMAP se resolvió o tiene una decisión documentada (ver ADR-042, 043, 081 y sus adendas, y
`ESTADO-HITOS.md`). Esto es lo que **no se puede avanzar sin material que solo tú tienes**. Para cada punto: qué falta,
en qué forma resolverlo y qué se desbloquea. Los datos reales de la empresa no entran al repo ni a git (CLAUDE.md,
«Datos de empresa»). **Ninguna muestra de la red se entrega, tampoco anonimizada: se revisa dentro de tu red** (`LAB.md`,
«Datos de la red real»).

## M12 · Neo4j real
Código terminado contra el grafo ficticio (`zt-lab-neo4j`). Necesito:
1. **Versión de Neo4j** y si es Community o Enterprise.
2. **Esquema (solo nombres, sin valores)**: etiquetas de nodo, tipos de relación y nombres de propiedades de Lugar, Host, enlace y servicio (el mapa
   de esquema de la pestaña «Fuentes de datos» se llena con eso; hoy trae un mapa por defecto del grafo ficticio).
3. **Una cuenta de solo lectura** (usuario y contraseña, que se cargan en la web, nunca en el repo).
4. **Índices y orden de magnitud** (qué propiedades tienen índice; decenas, miles) para medir `shortestPath`.
5. **Contraste con caminos TX conocidos**, hecho dentro de tu red: nos dices si coinciden y qué falló, sin sitios ni caminos.
Desbloquea: correspondencias, exactitud y coste en el grafo real; M13 con transporte real.

## M13 · Ruta IP/MPLS
Hecho contra fixtures: OSPF de área única e **interárea** (`lab/import/ospf-m13-interarea.json`), trazado de LSP desde una
captura de LFIB (`lab/import/lsp-m13.json`, `topology/lsp.py`; biblioteca lista, **sin pantalla** porque no hay datos).
**BGP y VRF no se construyeron:** su semántica (sesiones, route-targets, importación/exportación) no se puede validar sin
datos reales y un modelo inventado engañaría. Necesito:
1. **Contraste OSPF dentro de tu red**: con un par de routers del backbone, comparar camino y coste calculados con los
   reales. La base de estados (formato de `ospf-m13.json`) se carga allí; no se entrega.
2. **El incidente real** (§M13 del ROADMAP): contrastarlo allí; fuera solo va si el SPF coincidió con el reenvío.
3. **MPLS**: contrastar allí la LFIB, FEC y sesiones LDP de una ruta conocida; ninguna tabla se entrega.
4. **BGP/VRF** (solo si los quieres): decirnos qué debe mostrar y responder; sesiones, VRF y route-targets no se entregan.
Desbloquea: contraste OSPF real, la pantalla de LSP, impacto combinado IP + transporte.

## M14 · Migración Zabbix/PRTG
Hecho sin decidir el origen: lectura por API de **ambos** (Zabbix `host.get`/`item.get`, PRTG `table.json`), tablas
`legacy_*`, equivalencia por OID y activación (modo migración, pantalla `/m/discovery/legacy`). Necesito:
1. **Cuál es el origen** (Zabbix o PRTG) y su **versión**.
2. **La prueba con unos 100 hosts**, importados por tu instalación dentro de tu red (archivo o API con un token que no
   sale de ella). Es la prueba de cierre del hito; fuera solo va el resultado.
3. **Las equivalencias que quieres conservar**: ítems sin OID SNMP (agente, PRTG sensores no SNMP), unidades y la
   traducción de condiciones (triggers de Zabbix → reglas de alerta de zt-nms; hoy solo se muestran como referencia).
Desbloquea: cerrar M14 («un Zabbix con 100 hosts se importa y los mismos ítems quedan activos»).

## M17 · Loops L2
Hecho y validado con fixtures y UDP en loopback. Lo que falta es **validación real**; los mapeos propietarios de OID
(`ZTNMS_LOOP_TRAP_PROFILES`) deben escribirse con OID exactos de cada modelo y versión, nunca adivinados:
1. **Capturas de traps** de un incidente de loop, revisadas dentro de tu red (no se entregan), y el modelo y versión del emisor.
2. La misma revisión **del control normal** (tráfico de broadcast ordinario) y de la **recuperación**.
3. Para cada trap propietario: el OID exacto de definición (no el de instancia del trap) y qué varbind lleva el puerto, la VLAN y la MAC.
Hoy solo hay mapeos de protección, movimiento MAC, tormenta y recuperación como **mecanismo**; ningún modelo concreto
está mapeado. Desbloquea: validar las señales fuertes por modelo.

## M18 · Afectación por tecnología (3G/4G/5G)
Sin avanzar, a propósito. El modelo de cobertura **no existe** y no se inventa. Necesito:
1. **La forma de las asociaciones nodo ↔ sector ↔ tecnología**, con ejemplos inventados.
2. **Cómo describes la cobertura** (azimut y alcance por sector, o polígonos), sin geometrías reales.
3. **El criterio de solapamiento** («caído / afectado parcialmente / cubierto por…»). Las asociaciones, geometrías y casos
   reales se cargan y validan dentro de tu red; fuera solo va el resultado.

## M16 · Ensayo de 1.000 nodos durante 24 h
No lo bloquean datos de la red, sino una decisión: ocupa esta VM (compartida) un día entero. Necesito que **autorices el ensayo**
y digas la ventana, y con qué hardware representativo se contrasta la guía de dimensionamiento (el procedimiento está en
`docs/bench/poller-m6.md`).

## Otros
- **M15 · validación con datos reales:** evaluar dentro de tu red con tus manuales, runbooks y eventos (no se entregan; fuera va el resultado); confirmar si el Ollama local
  basta como backend o fijar presupuesto de una API externa, **que solo se prueba con datos sintéticos: con datos reales, la pregunta y la evidencia saldrían de tu red** (la API de Anthropic está implementada y sin probar en vivo:
  `tests/integration/test_ai_anthropic_live.py` corre con `ZTNMS_TEST_ANTHROPIC_KEY` y `..._MODEL`).
- **M7b (V1 operativa):** decidido el 2026-11-26, opción A: **diferidos** canales adicionales, mantenimiento, disponibilidad y traps v1/v3 (`CIERRE-V1.md`). La conexión a equipos reales espera tu autorización aparte.
- **M10 · Huawei:** el resumen sin valores (`tools/summarize_walk.py`, `LAB.md`) de un equipo con las 7 tablas en SKIP resueltas por texto (ver ADR-043, adenda). El walk no se entrega, tampoco anonimizado.
- **M11:** retomar solo por decisión tuya.
- **PRTG:** fuera de la POC (decisión del 2026-11-26); su hallazgo de seguridad sigue pendiente (`REVISION-v0.15.0.md` §8). Zabbix queda opcional.
- **Certificación desde 0.12.0:** el entorno histórico y su clave no existen.
- **El «Manual de zt-nms»:** no está en el repo; no pude corregir su sección de transporte/M11. Dime dónde está (o pégalo)
  y lo ajusto; en `ARCHITECTURE.md` ya añadí la nota de que M11 no aplica.
