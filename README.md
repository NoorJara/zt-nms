# zt-nms

NMS **zero-template** para redes de transporte multi-vendor (Cisco, Huawei, Ericsson, Raisecom, MPLS).
Agregas un nodo → se identifica solo → eliges qué monitorear desde un catálogo.

Estado: kit de arranque (hito M0 pendiente).

## Empezar (VM de desarrollo)
```bash
bash scripts/preparar_servidor.sh   # una vez; luego cerrar sesión y volver a entrar
cp .env.example .env                # completar contraseña y ZTNMS_SECRET_KEY
git init && git add -A && git commit -m "kit de arranque"
claude                              # Claude Code: leer CLAUDE.md y proponer plan de M0
```

## Documentación
- [CLAUDE.md](CLAUDE.md) — reglas para Claude Code (incluye reglas de seguridad)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — arquitectura y modelo de datos
- [docs/ROADMAP.md](docs/ROADMAP.md) — hitos y criterios de terminado
- [docs/LAB.md](docs/LAB.md) — laboratorio simulado
- [docs/DECISIONS.md](docs/DECISIONS.md) — decisiones (ADR)
