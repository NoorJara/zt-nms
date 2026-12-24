# 17 · Backups and restore

**Goal.** Be able to recover zt-nms if the server is lost or an upgrade goes wrong.
**Permissions.** Administrator (**Backups** screen); superuser access to the server to restore.
**Prerequisites.** A destination **inside your network** to copy backups to, and keeping the `.env` along with them.

> A backup holds the data and the `.env` holds **the key that decrypts it** (`ZTNMS_SECRET_KEY`). Without that key, the credentials
> in a backup cannot be read. Keep them together and off the server.

## Scheduled backups

The `zt-backup` service makes a daily `pg_dump` of the **whole database** (users, inventory, encrypted credentials, documents,
imported MIBs, audit) in `/opt/zt-nms/backups/` and keeps the last N successful ones. **System → Backups** shows the status and
allows **Back up now**.

| Variable | Default | What it does |
|---|---|---|
| `ZTNMS_BACKUP_TIME` | `02:30` | Time of the daily backup (HH:MM) |
| `ZTNMS_TZ` | `UTC` | Time zone of that time (for example `America/Santiago`) |
| `ZTNMS_BACKUP_KEEP` | `7` | Successful backups kept |
| `ZTNMS_BACKUP_DIR` | `./backups` | Directory on the server (writable by uid 1000) |

Apply changes with `docker compose -p zt-nms up -d`. The backups that `install.sh` makes before each upgrade
(`ztnms-<version>-<date>.dump`) are never deleted automatically.

![System → Backups](../../capturas/demo-presentacion/respaldos-en.png)
*Figure 1. System → Backups: schedule, last successful backup, **Back up now** and the latest runs with their status. This
screenshot is from 0.20.0 with the English interface; some values (run type and status) still appear in Spanish.*

## Restore

It replaces the current database with the backup's; it asks you to type `RESTAURAR`:

```bash
cd /opt/zt-nms
sudo ./packaging/zt-restore.sh backups/zt-backup-20261111-023000-12-scheduled.dump
```

It stops the application, recreates the database, restores and starts again. If the backup is from an earlier version, migrations
update it by themselves. It requires the **same** `ZTNMS_SECRET_KEY` the backup was made with.

## Recover on a new server

```bash
sudo mkdir -p /opt/zt-nms && sudo cp .env /opt/zt-nms/.env        # the original server's .env
tar xzf zt-nms-X.Y.Z-offline.tar.gz && cd zt-nms-X.Y.Z && sudo ./install.sh   # keeps that .env
cd /opt/zt-nms && sudo ./packaging/zt-restore.sh /path/to/backup.dump
```

## Expected result

After restoring, users, nodes, credentials and history are those of the backup, and services are healthy.

## Common errors

| Symptom | What to check |
|---|---|
| **Backups** says the service does not answer | `docker compose -p zt-nms ps zt-backup` and `logs zt-backup` |
| **Backups** says the directory is not writable | `sudo chown 1000:1000 /opt/zt-nms/backups` (or that of `ZTNMS_BACKUP_DIR`) |
| Credentials cannot be read after restoring | The `.env`'s `ZTNMS_SECRET_KEY` is not the backup's |
| The backup is only on the same disk | It does not protect against losing the server: copy it elsewhere |

## Links

- Previous: [16 · Health](16-salud.md) · Next: [18 · Troubleshooting](18-problemas.md) · Full detail: [INSTALL.md](../../INSTALL.md), section 6
