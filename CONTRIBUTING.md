# Cómo contribuir a zt-nms

Gracias por interesarse. zt-nms es un sistema de monitoreo de red **sin plantillas**; antes de proponer un cambio conviene
entender esa idea (ver el [README](README.md) y [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

## Antes de empezar

1. **Abra una incidencia** describiendo el problema o la idea, antes de escribir código grande. Así se evita trabajo duplicado o
   fuera de la dirección del proyecto.
2. Un cambio de diseño (algo que afecte la arquitectura, el modelo de datos o un principio) se registra como decisión en
   [docs/DECISIONS.md](docs/DECISIONS.md).
3. Para reportar un fallo de seguridad **no use una incidencia pública**: lea [SECURITY.md](SECURITY.md).

## Principios que un cambio no puede romper

- **Sin plantillas.** Ninguna política ni configuración contiene listas de OIDs o de métricas por tipo de equipo. Los perfiles
  describen *cómo entender* un equipo; el catálogo muestra lo que el equipo tiene; las políticas dicen *cómo y cuándo* recolectar.
  Una prueba (`tests/unit/test_zero_template.py`) lo verifica.
- **Solo lectura hacia la red.** La CLI de los equipos usa únicamente comandos de la lista permitida del perfil; no hay modo de
  configuración ni texto libre. El asistente de IA y el servidor MCP solo leen.
- **Secretos cifrados.** Las credenciales SNMP y CLI se guardan cifradas y nunca van a logs ni al repositorio.
- **Nada de datos reales.** No incluya en el repositorio ni en las pruebas datos de una red real (IPs, nombres de equipos,
  comunidades, planillas, capturas). Las pruebas usan datos sintéticos; las IPs de ejemplo, del rango `198.18.0.0/15` o del
  laboratorio.
- **Contenido de terceros.** No copie código, perfiles ni YAML de otros sistemas de monitoreo, y no suba MIBs ni imágenes de
  fabricantes al repositorio.
- **Pruebas solo contra el laboratorio.** SNMP, SSH, Telnet y traps de las pruebas van solo a los contenedores del laboratorio
  (`docs/LAB.md`) o a `127.0.0.1`; nunca escanee ni consulte redes reales.

## Preparar el entorno

Necesita Docker con compose v2, `uv` y Python 3.12. Los pasos están en la sección «Para desarrolladores» del [README](README.md):

```bash
cp .env.example .env     # complete ZTNMS_DB_PASSWORD y ZTNMS_SECRET_KEY
make setup               # uv sync + pre-commit
make up                  # base, migraciones y web en http://localhost:8480/
make lab-up              # laboratorio simulado
make lint && make test
```

`make help` lista todos los comandos. `make test-unit` corre las pruebas que no necesitan infraestructura.

## Convenciones

- **Código, nombres, comentarios y docstrings en inglés.** La documentación en `docs/` está en español (el manual tiene edición en
  inglés en `docs/manual/en/`).
- Python 3.12, código asíncrono, tipado estático (`mypy --strict` en el núcleo) y formato con `ruff` (líneas de 100 columnas).
- Configuración solo por variables de entorno `ZTNMS_*` (ver `.env.example`); nada de IPs o rutas fijas.
- **Interfaz bilingüe.** Los textos de las plantillas se marcan con `{% trans %}` o `_()`, y el catálogo inglés
  (`src/ztnms/locale/en`) se actualiza con `make i18n-extract`. Una prueba falla si queda texto en español sin marcar.
- Una migración de base de datos nueva (Alembic) va en su propio archivo, con retorno (`downgrade`) cuando sea posible, y se
  menciona en `docs/CHANGELOG.md`.

## Enviar el cambio

1. Cree una rama desde `main` y haga **commits pequeños y descriptivos**.
2. Cada cambio con su prueba (`pytest`). Antes de enviar: `make lint` y `make test-unit`; si toca la base de datos o el
   laboratorio, también `make test`.
3. Actualice la documentación afectada (manual, `docs/INSTALL.md`, `docs/CHANGELOG.md`).
4. Abra la solicitud de cambios (pull request) enlazando la incidencia y explicando **qué cambia, por qué y cómo lo probó**.

## Licencia

Al contribuir acepta que su aporte se publique bajo la licencia MIT del proyecto ([LICENSE](LICENSE)).
