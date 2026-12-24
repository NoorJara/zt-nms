# zt-nms

Plataforma de monitoreo de red **sin templates rígidos** para entornos multi-vendor. Se agrega un equipo y el sistema
lo identifica, descubre lo que expone y le muestra al operador un catálogo de lo detectado para que elija qué monitorear.

## Qué es y para qué sirve

zt-nms está pensado para redes con equipos de distintos fabricantes (Cisco, Huawei, Ericsson, Raisecom y cualquier equipo que hable
SNMP, con MIBs estándar o propietarias) donde mantener plantillas por modelo no escala. En lugar de plantillas, usa:

- **Perfiles**, que describen *cómo entender* una familia de equipos (cómo se identifica, qué tablas expone, qué comandos de solo
  lectura admite). No contienen listas de métricas por tipo de equipo.
- **Un catálogo** construido a partir de lo que cada equipo realmente tiene.
- **Políticas**, que solo dicen *cómo y cuándo* recolectar.

Cubre **nodos, sitios, enlaces de datos y MPLS**; no se limita al transporte.

### El flujo

1. **Alta de un nodo** (a mano, por planilla o importando desde otros sistemas): IP y perfil de credenciales SNMP v2c/v3.
2. **Introspección automática:** el sistema identifica el equipo (fabricante, familia, modelo, sistema operativo) y descubre
   interfaces, sensores, protocolos y vecinos, por SNMP y, para lo que SNMP no entrega, por comandos de solo lectura (SSH/Telnet)
   de una lista permitida.
3. **Catálogo de métricas detectadas**, agrupado por categoría (interfaces, óptica, radio, enrutamiento, salud del equipo, etc.).
4. **El operador elige qué monitorear**, equipo por equipo o con selección masiva y políticas reutilizables.
5. **Recolección, alertas y eventos** sobre lo elegido, con series de tiempo, reglas, traps SNMP y notificaciones.

### Topologías automáticas

A partir de lo recolectado, zt-nms construye la topología: enlaces entre equipos descubiertos por vecinos LLDP, sitios con su
estado y su ubicación en un mapa, e impacto de un nodo sobre sus vecinos. Opcionalmente puede consultar un grafo externo (Neo4j,
solo lectura) para complementar el transporte, y analizar rutas OSPF y LSP MPLS a partir de capturas de los equipos (la cobertura con datos de una red real está pendiente).

### Extensible por módulos

El núcleo (inventario, descubrimiento, recolección, alertas, topología) funciona por sí solo. Todo lo demás se suma como módulo,
sin rehacer lo existente: fuentes de datos externas, importadores desde otros sistemas de monitoreo y, de forma opcional, **IA,
recuperación de documentos (RAG) y detección de anomalías**. Con esos módulos desactivados el producto funciona igual; el
asistente solo lee datos que el sistema ya guardó y nunca escribe en un equipo.

Estado: versión **v0.19.2** (laboratorio aprobado; lo que depende de datos de una red real sigue pendiente). Hitos y su estado: [docs/ROADMAP.md](docs/ROADMAP.md). Instalación en un servidor: [docs/INSTALL.md](docs/INSTALL.md).

## Empezar (VM de desarrollo)
```bash
bash scripts/preparar_servidor.sh   # una vez; luego cerrar sesión y volver a entrar
cp .env.example .env                # completar ZTNMS_DB_PASSWORD y ZTNMS_SECRET_KEY
make setup                          # uv sync + pre-commit
make up                             # zt-db + zt-migrate + zt-api → http://<vm>:8480/
make create-admin                   # primer admin (contraseña temporal, se muestra una vez)
make lab-up                         # laboratorio snmpsim (3 nodos, ver docs/LAB.md)
make lint && make test
```
`make help` lista todos los comandos.

## Documentación
- [MANUAL-USUARIO-WEB.md](MANUAL-USUARIO-WEB.md) — manual de usuario de la web, con capturas
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — arquitectura y modelo de datos
- [docs/ROADMAP.md](docs/ROADMAP.md) — hitos, qué significa completo y estado
- [docs/LAB.md](docs/LAB.md) — laboratorio simulado
- [docs/DECISIONS.md](docs/DECISIONS.md) — decisiones (ADR)
- [docs/INSTALL.md](docs/INSTALL.md) — instalación, actualización, respaldo
- [docs/CHANGELOG.md](docs/CHANGELOG.md) — notas de actualización por versión

## Idiomas
La interfaz viene en español (idioma fuente) e inglés; cada usuario elige el suyo (**Cuenta → Cambiar contraseña**) y, con un modelo configurado, el asistente
de IA responde en ese idioma. Un idioma nuevo es solo un archivo `src/ztnms/locale/<código>/LC_MESSAGES/messages.po`:
`make i18n-new LANG=pt` lo crea con todos los textos, se traduce y se vuelve a ejecutar `make i18n-extract` cuando cambian los
textos. El texto de las plantillas se marca con `{% trans %}` / `_()`; los textos que arma el código se recogen solos
(`scripts/i18n_extract.py`) y se traducen al mostrarlos, así que ningún texto del código pasa por `_()` salvo los de plantillas.
`scripts/i18n_crawl.py --lang en` recorre la interfaz y lista lo que sigue en español. Manual en inglés:
[MANUAL-USUARIO-WEB.en.md](MANUAL-USUARIO-WEB.en.md).

## Licencia
MIT. Ver [LICENSE](LICENSE). © 2026 Marcel Jara C.
