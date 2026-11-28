# zt-nms

NMS **zero-template** para redes de transporte multi-vendor (Cisco, Huawei, Ericsson, Raisecom, MPLS).
Agregas un nodo → se identifica solo → eliges qué monitorear desde un catálogo.

Estado: versión **v0.18.0** (M0–M10 y M12–M15 construidos; lo que depende de datos reales está bloqueado, ver
[docs/BLOQUEOS.md](docs/BLOQUEOS.md)). Estado por hito: [docs/ESTADO-HITOS.md](docs/ESTADO-HITOS.md). Hitos: [docs/ROADMAP.md](docs/ROADMAP.md). Instalación en un servidor: [docs/INSTALL.md](docs/INSTALL.md).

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
- [CLAUDE.md](CLAUDE.md) — reglas para Claude Code (incluye reglas de seguridad)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — arquitectura y modelo de datos
- [docs/ROADMAP.md](docs/ROADMAP.md) — hitos y criterios de terminado
- [docs/LAB.md](docs/LAB.md) — laboratorio simulado
- [docs/DECISIONS.md](docs/DECISIONS.md) — decisiones (ADR)
- [docs/ESTADO-HITOS.md](docs/ESTADO-HITOS.md) — estado de cada hito · [docs/BLOQUEOS.md](docs/BLOQUEOS.md) — lo que espera datos del usuario
- [docs/HANDOFF.md](docs/HANDOFF.md) — traspaso: entornos, política de colaboración · [docs/REVISION-v0.15.0.md](docs/REVISION-v0.15.0.md) — puertas de revisión
- [docs/INSTALL.md](docs/INSTALL.md) — instalación, actualización, respaldo
