# Cambios adicionales antes de M1 (parte B) — zt-nms

Complementa los 7 cambios ya aplicados (ADR-007 a ADR-013). Aplicar estos 4 cambios en orden,
**un commit por cambio, solo documentación**, con su ADR. Actualizar `docs/ARCHITECTURE.md`,
`docs/ROADMAP.md`, `docs/DECISIONS.md` y las instrucciones internas del proyecto donde corresponda. Al terminar, versionar este archivo
en `docs/history/` (no borrarlo) y mostrar el diff resumido.

---

## B1. Capas (overlays) de topología en el contrato de módulos
- El contrato de módulos (ARCHITECTURE §3.1, `manifest.py`) suma un punto de extensión: un módulo puede
  aportar **capas** de datos a nodos y enlaces del mapa de topología (ej. el poller aporta potencias y
  errores; los validadores aportan estado OK/ADV/FALLA).
- La vista de topología muestra solo las capas de los módulos activos; sin ellas funciona con lo básico (LLDP).
- Definirlo en el manifiesto desde M1 aunque ningún módulo lo use todavía.

## B2. Vista web de topología (parte de M5)
- Cytoscape.js vendorizado (offline, versión y sha256 anotados, como htmx/Alpine).
- Cada enlace muestra el **nombre de interfaz en ambos extremos** (ej. `Gi0/0/1 ↔ GE0/1/0`), normalizado.
- Clic en enlace → panel con **ambos extremos lado a lado**: nodo, interfaz, estado oper/admin,
  velocidad/dúplex, **potencia óptica Tx/Rx de cada lado y pérdida calculada del enlace**, errores
  entrada/salida y CRC, fuente del enlace (SNMP/CLI/importado) y última vez visto. Botón **"Validar enlace"**.
- Clic en nodo → resumen, interfaces con vecino LLDP y botón "Validar nodo".
- **Color por estado** (verde/amarillo/rojo/gris) según última validación o últimas métricas; gris = sin datos.
- Filtros por sitio, vendor y rol; búsqueda por nombre/IP; resaltar enlaces con problemas.
- En M5 se ve la topología LLDP con nombres de interfaz; potencias, errores y estado llegan después como
  capas (B1) de validadores y poller, sin rehacer la vista.
- **Principio**: zt-nms tiene su propio sistema LLDP y es autosuficiente; datos externos son solo
  respaldo/referencia opcional (B4).

## B3. Módulo de validadores (nuevo hito M6)
Objetivo: el operador (o la IA) pide "valida el sitio X", "valida MPLS del nodo Y" o "valida el enlace de
la interfaz Z" y el sistema reúne datos, evalúa reglas y entrega un diagnóstico con evidencia.
- **Determinísticos**: reglas fijas y verificables; funcionan desde web y API con la IA apagada. En el hito
  de IA, el agente los usa como herramientas y explica resultados; nunca inventa chequeos.
- **Definidos en YAML** (alcance + datos a reunir + reglas). Agregar una validación no toca el núcleo.
- **Validaciones iniciales**:
  - *Enlace P2P*: vecino por LLDP; Tx de A vs Rx de B y viceversa, pérdida del enlace; umbrales DOM que
    reporta el transceptor (si no hay, umbrales configurables por tipo de óptica); oper/admin de ambos
    extremos; errores/CRC; coherencia velocidad/dúplex.
  - *Nodo*: alcanzable, uptime (reinicios), CPU, memoria, temperatura, interfaces críticas, ópticas fuera
    de rango.
  - *Sitio*: todos los nodos del sitio + sus uplinks validados como P2P.
  - *MPLS*: vecinos LDP, sesiones BGP VPNv4/VPN, BFD, pseudowires/LSP, interfaces MPLS con vecino LLDP
    coherente.
- **Fuente de datos**: por defecto lo último almacenado; **modo en vivo** opcional (SNMP v2c o CLI según el
  nodo), solo lectura y con límites de concurrencia.
- **Resultado**: cada chequeo = OK / ADVERTENCIA / FALLA + evidencia (valor, umbral, fuente, timestamp).
  Historial en tablas `validation_run` / `validation_result` (antes/después; alimenta al RAG).
- **Interfaz**: botón "Validar" en vistas de nodo, sitio y enlace; endpoint API; reporte exportable.
- Aporta capa de estado a la topología (B1).

## B4. Conectores de datos externos (nuevo hito, opcional)
Principio: **zt-nms es autosuficiente**. Descubre y recolecta todo por sí mismo, como si no existiera nada
afuera. Las bases externas son solo **respaldo o referencia opcional**, nunca una dependencia: si un dato
útil existe en otro lado, se trae, se evalúa si aplica y recién ahí entra a la BD.
- Fuentes: MySQL, PostgreSQL, SQLite, CSV/Excel subidos. **Solo lectura** sobre la fuente; credenciales
  cifradas (Fernet).
- Flujo web: conectar → explorar tablas con vista previa → mapear columnas a entidades (sitio, nodo, enlace,
  inventario) → simular → importar. Mapeos guardados; importación única o programada.
- **Lo importado entra como "no verificado"** y se contrasta con lo descubierto:
  coincide → confirmado; aporta algo que zt-nms no ve → se agrega marcado "importado, no verificado";
  contradice → **gana lo descubierto** y la diferencia queda para revisión.
- Precedencia general: descubierto por zt-nms (SNMP > CLI) > importado.
- Trazabilidad (fuente, mapeo, fecha); columnas sin destino → atributos JSONB.
- Servidor sin acceso a la fuente: exportar paquete (CSV/JSON + mapeo) e importarlo allá.
- Alcance acotado: no es un ETL general. Tablas `external_source`, `import_mapping`, `import_run`.

## Roadmap resultante (actualizar ROADMAP.md con criterios de terminado)

| Hito | Contenido |
|---|---|
| M0 | ✅ Esqueleto + BD + laboratorio |
| M1 | Instalable mínimo (plan ya propuesto) + punto de extensión de capas en el manifiesto (B1) |
| M2 | SNMP v2c + fingerprint (alta de nodo en la web) |
| M3 | Base de MIBs |
| M4 | Discovery + catálogo en la web |
| M5 | CLI (SSH/Telnet) + topología LLDP/CDP propia + sugerencias de alta + vista web de topología (B2) |
| M6 | Validadores (B3) |
| M7 | Poller (aporta capa de potencias/errores) |
| M8 | Alertas + traps v1/v2c |
| M9 | Topología multi-fuente (IGP/BGP/LDP/MPLS) |
| M10 | Conectores de datos externos (B4), opcional |
| M11 | IA + RAG (agente usa validadores como herramientas) |
| Backlog | SNMPv3; transporte de microondas (Huawei RTN 950/980, gama microondas Ericsson) |
