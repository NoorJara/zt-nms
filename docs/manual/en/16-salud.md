# 16 · System health

**Goal.** Know whether zt-nms itself is working well: collector, database, disk and backup.
**Permissions.** Read-only. **Prerequisites.** None.

## System → Health

Shows the status of each component (poller, trap receiver, worker, database) with its recent reading and the **overdue work**: not
only whether the service is up, but whether it **did useful work** on time.

![System health](../../capturas/demo-presentacion/salud-en.png)
*Figure 1. System → Health.*

- **Poller**: last useful job and next expected poll. "Degraded" is declared from overdue work and the collector's signal, not from
  a single slow reading.
- **The system's own alerts**: one notice per incident and a recovery when there is a valid sample.
- **Disk and backup**: warns with **less than 10 % free disk**, and if the **backup fails, does not answer or is over 26 hours old**.
- **Retention**: how much is kept and whether there is expired data not yet purged (raw 30 days and hourly aggregate 365 by default).
- **Upgrade evidence**: which version is running and the result of the last upgrade.

## About

**System → About** shows the installed version and the status of each module.

![About](../../capturas/demo-presentacion/acerca-de-en.png)
*Figure 2. System → About.*

The version is also in the footer of every page. If you see an old version, that installation was not updated.

## Health for scripts

`GET /health/ready` answers whether the server is ready and, if something fails, what.

## Expected result

All components "healthy", a recent backup and disk with margin.

## Common errors

| Symptom | What to check |
|---|---|
| Poller "Degraded" | Look at the last useful job; if it is old, check `docker compose -p zt-nms logs zt-poller` |
| "Backup over 26 h old" | See [17 · Backups](17-respaldos.md): the `zt-backup` service or the directory |
| Low disk | The Docker disk and the backups disk are measured; a database volume on another disk is not |

## Links

- Previous: [15 · Administration](15-administracion.md) · Next: [17 · Backups](17-respaldos.md)
