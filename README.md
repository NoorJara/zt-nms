# zt-nms

NMS **zero-template** para redes de transporte multi-vendor (Cisco, Huawei, Ericsson, Raisecom, MPLS).
Agregas un nodo → se identifica solo → eliges qué monitorear desde un catálogo.

Estado: M2 terminado (SNMP v2c/v3, perfiles de credencial, alta de nodos con fingerprint por perfiles YAML).
Ver [docs/ROADMAP.md](docs/ROADMAP.md). Instalación en un servidor: [docs/INSTALL.md](docs/INSTALL.md).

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
- [docs/INSTALL.md](docs/INSTALL.md) — instalación, actualización, respaldo
