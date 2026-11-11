# zt-nms

NMS **zero-template** para redes de transporte multi-vendor (Cisco, Huawei, Ericsson, Raisecom, MPLS).
Agregas un nodo → se identifica solo → eliges qué monitorear desde un catálogo.

Estado: M0 terminado (esqueleto, BD, laboratorio snmpsim mínimo). Ver [docs/ROADMAP.md](docs/ROADMAP.md).

## Empezar (VM de desarrollo)
```bash
bash scripts/preparar_servidor.sh   # una vez; luego cerrar sesión y volver a entrar
cp .env.example .env                # completar ZTNMS_DB_PASSWORD y ZTNMS_SECRET_KEY
make setup                          # uv sync + pre-commit
make up && make migrate             # zt-db (127.0.0.1:5433) + migraciones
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
