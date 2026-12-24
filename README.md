# zt-nms

**Zero-Template Network Monitoring System — Discover. Select. Monitor.**

![Versión](https://img.shields.io/badge/versi%C3%B3n-0.21.0-blue)
![Licencia](https://img.shields.io/badge/licencia-MIT-green)
![Imagen](https://img.shields.io/badge/imagen-ghcr.io%2Fnoorjara%2Fzt--nms-informational)
![Idiomas](https://img.shields.io/badge/interfaz-espa%C3%B1ol%20%7C%20English-lightgrey)

Plataforma de monitoreo de red **sin templates rígidos** para entornos multi-vendor. Se agrega un equipo y el sistema
lo identifica, descubre lo que expone y le muestra al operador un catálogo de lo detectado para que elija qué monitorear.

| Estado de la red | Topología automática | Catálogo del equipo |
|---|---|---|
| ![Estado de la red](docs/capturas/demo-presentacion/inicio.png) | ![Topología](docs/capturas/demo-presentacion/topologia.png) | ![Catálogo](docs/capturas/demo-presentacion/catalogo.png) |

*Capturas de zt-nms 0.19.0 sobre un laboratorio sintético (sin datos de una red real). Más en el [manual](docs/manual/es/index.md).*

## Probarlo en 15 minutos

Para evaluar el producto no hace falta clonar el repositorio ni instalar herramientas de desarrollo: se instala desde la imagen
publicada. Necesita un servidor **Linux x86_64** con **Docker ≥ 24 y docker compose v2** (4 vCPU, 4 GB de RAM, 40 GB de disco) y
salida a internet.

```bash
VERSION=0.21.0
sudo docker run --rm --pull always --entrypoint cat ghcr.io/noorjara/zt-nms:$VERSION /opt/ztnms/kit.tar | tar x
cd zt-nms-$VERSION
sudo ./install.sh --non-interactive --web-port 8480 --admin-user admin
```

El instalador muestra **una sola vez** la contraseña temporal del administrador. Abra `http://<servidor>:8480`, cámbiela y siga el
[Inicio rápido](docs/manual/es/02-inicio-rapido.md): credencial SNMP, alta de un equipo, catálogo y primeros gráficos.

![Demo: agregar un equipo, de la lista de nodos a la selección de métricas (interfaz en inglés)](docs/capturas/demo-presentacion/demo-agregar-nodo-en.gif)

*Demo (interfaz en inglés, laboratorio sintético): agregar un nodo, probar la credencial SNMP, descubrimiento y elección de métricas.*

- **Sin internet en el servidor:** paquete sin conexión, [docs/INSTALL.md](docs/INSTALL.md), sección 2.3.
- **Sin equipos a mano:** el laboratorio simulado (`docs/LAB.md`) trae equipos SNMP de mentira para ver el flujo completo.
- **Antes de cargar datos reales,** lea en INSTALL.md «Acceso web: red de gestión o proxy HTTPS»: sin HTTPS las contraseñas
  viajan en claro.
- **Estado honesto:** todo está probado en laboratorio; la validación con equipos de una red real de producción está pendiente.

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

Estado: versión **v0.21.0** (laboratorio aprobado; lo que depende de datos de una red real sigue pendiente). Hitos y su estado: [docs/ROADMAP.md](docs/ROADMAP.md). Instalación en un servidor: [docs/INSTALL.md](docs/INSTALL.md).

## Para desarrolladores: empezar (VM de desarrollo)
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
- [Manual de usuario](docs/manual/es/index.md) — 20 capítulos con capturas ([English edition](docs/manual/en/index.md)); el [manual anterior](MANUAL-USUARIO-WEB.md) sigue disponible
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

## Contribuir y seguridad
- [CONTRIBUTING.md](CONTRIBUTING.md) — cómo proponer cambios.
- [SECURITY.md](SECURITY.md) — cómo reportar una vulnerabilidad (no use una incidencia pública).
- Errores y funciones nuevas: [incidencias](../../issues/new/choose).

## Licencia
MIT. Ver [LICENSE](LICENSE). © 2026 Marcel Jara C.
