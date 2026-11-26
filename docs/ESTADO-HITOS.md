# Estado de los hitos de zt-nms (M0–M18)

Fotografía del 2026-11-26 tras la ronda de cierre. Se deriva de `ROADMAP.md`, `HANDOFF.md`, `DECISIONS.md` (ADR-042, 043,
081, 082 y sus adendas) y `BLOQUEOS.md`. Si algo difiere, mandan esos documentos.

## Resumen general

- **Aceptación (2026-11-26):** el usuario aceptó `v0.15.4` para la POC tras revisar la demo. Fuera de la POC: PRTG; Zabbix opcional; M11 en pausa.
- **Versión vigente:** `v0.15.4` (clave del asistente por destino efectivo y log de ntfy con código HTTP; PRTG queda fuera de la POC y su hallazgo pendiente; ADR-082, adenda final). Bundle `v0.15.4`: SHA-256 `86939e58c8d5f3b013a8f439b5e13bdd65edb1530d0ab49901167bcf30652947`; instalación limpia y actualización desde 0.15.3 PASS; desplegada en dev y demo con la imagen del propio bundle. Antes: `v0.15.3` (la lectura Zabbix/PRTG valida la IP a la que resuelve un nombre y fija la conexión a ella; hallazgo alto de la revisión de Antigravity). Bundle `v0.15.3`: SHA-256 `4d9de853713419b1656167fc1bfb269b5646aca4d52a21e18c125227ec79920c`; instalación limpia y actualización desde 0.15.2 y 0.14.0 PASS; dev y demo ejecutan la imagen del propio bundle. Antes: `v0.15.2` (las llamadas salientes con credencial —Zabbix/PRTG, motor del asistente y ntfy— no siguen redirecciones; ADR-082, adendas finales). `v0.15.0` y `v0.15.1` (certificadas) conservan el defecto en lo que no corrigieron. Bundle `v0.15.1`: SHA-256 `d7e216fb…2b27dc`. Bundle `v0.15.2`: SHA-256 `24c21b9f42c42438e3d659551bf376b33efdfe73deb26acb9e16046e1cb9ca80`; instalación limpia y actualización desde 0.15.1 y 0.14.0 PASS; dev y demo desplegados con ella. `v0.14.0` queda intacto sobre `730c19e` (su bundle tiene
  SHA-256 registrado y no se mueve).
- **Certificado en `v0.15.0`:** bundle offline (1,1 GB) con instalación limpia sin internet, respaldo programado y
  restauración sobre un servidor borrado, y actualización desde `0.13.0-rc.2` y desde `0.14.0`, con `ai` activo de fábrica y
  el asistente, el resumen de inicio y la pantalla del motor ejercitados **dentro del producto instalado**.
- **No certificado:** actualización desde 0.12.0 (falta el entorno histórico y su clave), rollback de versión e
  interrupción abrupta durante la restauración.
- **Entornos:** dev (:8480) y demo (:8496) con lo más reciente.
- **Lo que depende de datos tuyos** (M12, M13, M14, M17, M18, validación externa de M15, alcance de M7b): ver
  [BLOQUEOS.md](BLOQUEOS.md).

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
| M7b Alcance V1 operativa | Sin construir (adenda, no hito) |
| M8 Sitios e importación masiva | Terminado (`v0.9.0`) |
| M9 Salud del NMS | Cerrado: cola NOTIFY medida; recursos por contenedor, excepción permanente (ADR-042) |
| M10 Discovery por perfil | Alcance V1 reducido (ADR-043); recomendación por flota hecha; tablas Huawei resueltas desde el texto de la MIB |
| M11 Perfiles de transporte | En pausa por decisión de alcance |
| M12 Fuentes externas / Neo4j | Terminado contra el lab ficticio; **bloqueado** para el grafo real |
| M13 Ruta IP/MPLS y TX con impacto | OSPF interárea y trazado de LSP contra fixtures; BGP/VRF no construidos; **bloqueado** para lo real |
| M14 Migración Zabbix/PRTG | API de ambos, tablas `legacy_*`, equivalencia por OID y activación; **bloqueada** la prueba con 100 hosts |
| M15 Anomalías, RAG y agente | Completo contra el laboratorio: MCP (6 herramientas), detectores, resumen de inicio, motor configurable; falta validación con corpus real y API de Anthropic en vivo |
| M16 Escala 1.000 nodos | Cerrado a 50 destinos; 1.000 y 24 h abiertos |
| M17 Loops L2 por traps | Mecanismo validado con fixtures; **bloqueada** la validación real |
| M18 Afectación por tecnología | Sin empezar; **bloqueado** (el modelo de cobertura no existe) |

No existen M19 ni sufijos como M0b–M4b, M6b o M7a. Solo hay M5b (topología web, absorbido por M7) y M7b.

## Salud de las pruebas

- Pasan las pruebas de unidad (640) y las de integración que se corrieron por archivo, entre ellas IA, auditoría,
  base de datos, migraciones, catálogo, formularios, resumen de inicio, flota y migración de Zabbix/PRTG.
- **Corregidos esta ronda** (eran fallos previos): `test_audit` (vistas previas de M14), `test_db` (índices ORM de M17),
  `test_inventory_db`, `test_migration_0031` (cabeza de Alembic fija), `test_web_simplified_forms`, `test_web_static` (panel
  de topología con scroll), `test_zero_template` (excepción justificada de `loop_trap_profiles`), `test_web_auth` (versión de
  los módulos en «Acerca de») y los 27 errores de `test_datasources_*` y `test_lab_neo4j` (solo faltaba el Neo4j del laboratorio).
- **Sin reproducir:** el cuelgue de `test_discovery_catalog` (pasa solo, 6 de 6 en 32 s); sospecha: carrera con el worker de
  desarrollo sobre la misma base y el `_clean` global de políticas.
- **Sin causa raíz:** `test_cli_collect[ssh]` («the device closed the connection»; Telnet sí pasa). Usa el cliente `ssh`
  del sistema bajo un pty; el entorno no permitió ejecutar `ssh` a mano para depurar.
