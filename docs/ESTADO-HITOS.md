# Estado de los hitos de zt-nms (M0–M18)

Fotografía del 2026-11-26 tras la ronda de cierre. Se deriva de `ROADMAP.md`, el registro interno de desarrollo, `DECISIONS.md` (ADR-042, 043,
081, 082 y sus adendas) y la lista de pendientes de datos reales. Si algo difiere, mandan esos documentos.

**Porcentajes vigentes (2026-12-08): `ROADMAP.md`, «Estado vigente».**

## Resumen general

- **En desarrollo, para revisión (2026-11-30, `82bbc27`):** corregidos A a D del informe de revisión; `make test` 1449 pasadas y recorrido en verde; sin versión.
- **Antes (2026-11-29, ADR-091, `54b580b`):** corregidos los hallazgos 1 a 7 del informe de revisión.
- **Antes (2026-11-28, ADR-090, `9caf10a`):** M5/M15, ciclo de apertura, reevaluación y recuperación de alarmas; `make test` y recorrido aislado en verde; sin versión.
- **Certificada (2026-11-28):** `v0.18.0` (`4549364`), traps con MIB, «por qué se abrió» y «Revisa primero» (ADR-086/087); bundle SHA-256 `b97e8a66…fe76`; suite, instalación limpia, actualización desde 0.17.0 y retorno, proxy, dirección de gestión y caso MAC flapping desde Inicio en verde; **candidato para revisión, sin desplegar**.
- **Antes (2026-11-27, ADR-086), ahora incluido en `v0.18.0`:** traps explicados con las MIB cargadas, regla desde el trap, «por qué se abrió» y diagnóstico de la alarma de trap con sus fuentes; verificado en laboratorio, **sin versión**.
- **Certificada (2026-11-27):** `v0.17.0` (`c302507`), con el diagnóstico de la alerta con documentación citada en el chat de Inicio (ADR-085, M15), aceptado por el usuario en dev; bundle SHA-256 `765280f7…1c0a`; instalación limpia, actualización desde 0.16.0 y desde 0.15.4 con sus retornos, y diagnóstico en la instalación del bundle en verde; **sin desplegar**; sin documentos reales probados.
- **Certificada (2026-11-27):** `v0.16.0` (`ba8f3ca`), bundle SHA-256 `b125385d…47c9`; instalación limpia, actualización desde 0.15.4 y retorno a 0.15.4 en verde; **sin desplegar**, se conserva como referencia. Detalle en el registro interno de desarrollo.
- **Aceptación (2026-11-27):** el usuario aceptó la demo **ronda4** (`zt-nms:ronda4-472e247`, sin tag ni bundle).
- **Aceptación (2026-11-26):** el usuario aceptó `v0.15.4` para la POC tras revisar la demo. Fuera de la POC: PRTG; Zabbix opcional; M11 en pausa.
- **Versión vigente:** `v0.15.4` (clave del asistente por destino efectivo y log de ntfy con código HTTP; PRTG queda fuera de la POC y su hallazgo pendiente; ADR-082, adenda final). Bundle `v0.15.4`: SHA-256 `86939e58c8d5f3b013a8f439b5e13bdd65edb1530d0ab49901167bcf30652947`; instalación limpia y actualización desde 0.15.3 PASS; desplegada en dev y demo con la imagen del propio bundle. Antes: `v0.15.3` (la lectura Zabbix/PRTG valida la IP a la que resuelve un nombre y fija la conexión a ella; hallazgo alto de la revisión de Antigravity). Bundle `v0.15.3`: SHA-256 `4d9de853713419b1656167fc1bfb269b5646aca4d52a21e18c125227ec79920c`; instalación limpia y actualización desde 0.15.2 y 0.14.0 PASS; dev y demo ejecutan la imagen del propio bundle. Antes: `v0.15.2` (las llamadas salientes con credencial —Zabbix/PRTG, motor del asistente y ntfy— no siguen redirecciones; ADR-082, adendas finales). `v0.15.0` y `v0.15.1` (certificadas) conservan el defecto en lo que no corrigieron. Bundle `v0.15.1`: SHA-256 `d7e216fb…2b27dc`. Bundle `v0.15.2`: SHA-256 `24c21b9f42c42438e3d659551bf376b33efdfe73deb26acb9e16046e1cb9ca80`; instalación limpia y actualización desde 0.15.1 y 0.14.0 PASS; dev y demo desplegados con ella. `v0.14.0` queda intacto sobre `730c19e` (su bundle tiene
  SHA-256 registrado y no se mueve).
- **Certificado en `v0.15.0`:** bundle offline (1,1 GB) con instalación limpia sin internet, respaldo programado y
  restauración sobre un servidor borrado, y actualización desde `0.13.0-rc.2` y desde `0.14.0`, con `ai` activo de fábrica y
  el asistente, el resumen de inicio y la pantalla del motor ejercitados **dentro del producto instalado**.
- **No certificado:** actualización desde 0.12.0 (falta el entorno histórico y su clave), rollback de versión e
  interrupción abrupta durante la restauración.
- **Entornos:** dev (:8480) y demo (:8496) con lo más reciente.
- **Lo que depende de datos tuyos** (M12, M13, M14, M17, M18, validación de M15 con datos reales (dentro de tu red), alcance de M7b): ver
  la lista de pendientes de datos reales.

| Hito | Estado |
|---|---|
| M0 Esqueleto y laboratorio | Terminado |
| M1 SNMP e identificación | Terminado (lab) |
| M2 Base de MIB | Terminado |
| M3 Discovery y catálogo | Terminado (lab) |
| M4 Poller y series | Terminado |
| M5 Alertas y traps | Terminado (traps v2c, solo simulados) |
| M6 UI de operación | Terminado |
| M7 Topología, lab y empaquetado | Terminado |
| M7b Alcance V1 operativa | Decidido (2026-11-26): opción A para la POC; canales, mantenimiento, disponibilidad y traps v1/v3 diferidos |
| M8 Sitios e importación masiva | Terminado (`v0.9.0`) |
| M9 Salud del NMS | Cerrado: cola NOTIFY medida; recursos por contenedor, excepción permanente (ADR-042) |
| M10 Discovery por perfil | Alcance V1 reducido (ADR-043); recomendación por flota hecha; tablas Huawei resueltas desde el texto de la MIB |
| M11 Perfiles de transporte | En pausa por decisión de alcance |
| M12 Fuentes externas / Neo4j | Terminado contra el lab ficticio; **bloqueado** para el grafo real |
| M13 Ruta IP/MPLS y TX con impacto | OSPF interárea y trazado de LSP contra fixtures; BGP/VRF no construidos; **bloqueado** para lo real |
| M14 Migración Zabbix/PRTG | API de ambos, tablas `legacy_*`, equivalencia por OID y activación; **bloqueada** la prueba con 100 hosts |
| M15 Anomalías, RAG y agente | Completo contra el laboratorio: MCP (6 herramientas), detectores, resumen de inicio, motor configurable; falta validación con corpus real y API de Anthropic en vivo |
| M16 Escala 1.000 nodos | Cerrado a 50 destinos; 1.000 y 24 h abiertos (necesita tu autorización y hardware reservado) |
| M17 Loops L2 por traps | Mecanismo validado con fixtures; **bloqueada** la validación real |
| M18 Afectación por tecnología | Sin empezar; **bloqueado** (el modelo de cobertura no existe) |

No existen M19 ni sufijos como M0b–M4b, M6b o M7a. Solo hay M5b (topología web, absorbido por M7) y M7b.

## Ronda web (2026-11-26, ADR-083) — incluida en ronda4, aceptado en la demo el 2026-11-27

Inicio como estado de la red (fallas, pregunta a la IA, resumen), menú persistente y grupo «IA / ML». En `main` y en dev (:8480),
**sin versión ni bundle**; la demo sigue en `v0.15.4`. Chromium sobre un escenario aislado con datos sintéticos
(`tests/browser/web_round_flow.py`, escritorio 1440×900 y móvil 390 px): 51 comprobaciones, 0 fallos; capturas en
`docs/capturas/ronda-web/`. No probado: el chat con un modelo real, ni con datos reales. `make test` sobre `4138f18`: 1290
pasadas, 7 omitidas, 6 excluidas (`e2e`), 26 min 36 s. Desplegada en dev el 2026-11-26.

**Corrección (2026-11-26, `093d0b3`; en dev y demo; incluida en la ronda4 aceptada):** panel único al final de Inicio y recuento de
fallas hecho por el servidor (ADR-083, adenda). `make test` completo sobre `086fcdc` (incluye todo el código que corre en dev y demo): **1295 pasadas, 7 omitidas, 6 `e2e`
excluidas, código 0**, 26 min 55 s; Chromium 61/61. En la demo, con el modelo: chat = pantalla de Alertas en toda la red (61) y en dos sitios
(6 y 52). Capturas en `docs/capturas/ronda-web-2/`. Punto de retorno: `v0.15.4`.

## Fallas, chat y reglas de traps (2026-11-26, ADR-084) — en dev y demo (Inicio y chat aceptados con ronda4)

Chat de alarmas filtrado por tipo, alcance, estado y ventana (cero verificado, datos insuficientes y error se distinguen); Inicio con un
panel único; reglas de traps del operador con vista previa, activación auditada, alarma con evidencia, recuperación y preguntas desde el
chat. Amplía M5 (alertas y traps), M15 (asistente) y deja M17 dentro de «Eventos y reglas de traps». Probado con fixtures sintéticos y,
en solo lectura, contra los datos de la demo (LLDP). **No probado con equipos ni traps reales** (faltan OID Huawei con capturas
autorizadas). Migración 0038. Sin versión ni bundle. **Desplegada en la demo el 2026-11-27 con sus datos conservados**. La demo no tiene traps: la
validación con traps reales sigue pendiente.
`make test` completo sobre `70d5aed`: **1319 pasadas, 7 omitidas, 6 `e2e` excluidas, código 0**, 27 min 29 s.

## Ajuste de Inicio y respuesta LLDP (2026-11-27) — aceptado en la demo el 2026-11-27

**El usuario aceptó la demo ronda4 el 2026-11-27.**

Encabezado único, tabla de cinco filas (fallas abiertas o actividad reciente), alerta elegida como contexto del chat y «0 alertas LLDP
abiertas registradas» seguido de la limitación de cobertura. `make test` sobre `472e247`: 1321 pasadas, 7 omitidas. Demo en
`zt-nms:ronda4-472e247` con sus datos. Sin versión ni bundle.

## Salud de las pruebas (medida el 2026-11-26 sobre `64c9b08`)

- **`make test` completo pasa:** 1284 pasadas, 7 omitidas, 6 excluidas (`e2e`, que corren con el bundle instalado), 26 min 24 s,
  sin cuelgues. Omitidas: 4 de Anthropic en vivo (falta clave real), `test_real_walks` (faltan grabaciones reales), la de
  10.000 filas (se corre aparte) y una de `test_deletion` (esa base de pruebas no tiene nodo interno). La corrida incluye la
  prueba de extremo a extremo del agente contra el Ollama ya configurado en esta VM.
- **`make test-volume` pasa** (3 de 3, 6 min): 10.000 filas, 3.334 sitios, creación 171 s, 46 MB de pico de Python; en línea
  con `bench/import-m8.md`.
- **Causas encontradas y corregidas hoy:**
  - Los 27 errores de `test_datasources_*` y `test_lab_neo4j`: un `zt-lab-bulk` huérfano ocupaba `172.31.10.30`, la IP fija de
    `zt-lab-neo4j` (Neo4j «healthy» pero inalcanzable). La explicación anterior («solo faltaba el Neo4j») era incompleta. Rango de
    nodos masivos movido a `.40–.89` con una prueba que impide el solapamiento (`92f7c14`).
  - `test_cli_collect[ssh]`: clave de host antigua en `~/.zt-nms-collect_known_hosts` frente a un simulador que genera una nueva en
    cada arranque. El colector hacía bien en rechazarla; ahora lo dice, y las pruebas usan un `HOME` propio (`64c9b08`). La entrada
    antigua sigue en tu archivo: bórrala solo si usas el colector contra el laboratorio.
- **No reproducido:** el cuelgue de `test_discovery_catalog` (3 de 3 aislado y dentro de la suite completa). No se halló la causa.
