# 18 · Troubleshooting

**Goal.** Find the cause of the most common problems quickly.
**Permissions.** Operator for the web; access to the server for the `docker compose` commands.

Commands run in `/opt/zt-nms` on the server.

## Installation and services

| Symptom | What to check |
|---|---|
| `install.sh` says the port is in use | Another service uses 8480: install with `--web-port 8580` |
| `zt-api` does not become healthy | `docker compose -p zt-nms logs zt-migrate zt-api`; `GET /health/ready` shows what fails |
| `zt-db` takes long to become healthy the first time | First initialization is slow: the system waits up to about 5 minutes before declaring it failed |
| "Module error" at startup | An invalid name in `ZTNMS_MODULES` in the `.env` |
| The web shows an old version | The installation was not updated: repeat the installation with the new version |
| I do not see the language selector | The installed version is older than 0.20.0 |

## Devices and data

| Symptom | What to check |
|---|---|
| A device is not identified | SNMP credential, network reach, SNMP allowed from the server's IP ([06](06-descubrimiento.md)) |
| No LLDP neighbors | They are read over the CLI: method, credential and accepted SSH identity ([04](04-credenciales.md)) |
| I checked items and there is no data | **Review selection** and **Activate monitoring of N items** are missing ([07](07-monitoreo.md)) |
| Empty charts | **System → Health**: last useful job and next expected poll |
| Traps "rejected" | Community not marked "for traps" or unknown source ([11](11-traps.md)) |
| An alert does not close | There is no evidence of recovery; silence does not close it ([10](10-alertas.md)) |

## Documents and MIBs

| Symptom | What to check |
|---|---|
| A document stays "extracting…" for a long time | Large or scanned PDFs take time (OCR, seconds per page): `docker compose -p zt-nms logs zt-worker` |
| A document is in "error" | The detail gives the reason (protected PDF, damaged file…): **Extract the text again** |
| A vendor MIB is "missing a dependency" | Import the indicated module; those that were waiting for it recompile |

## Backup

| Symptom | What to check |
|---|---|
| **Backups** says the service does not answer | `docker compose -p zt-nms ps zt-backup` and `logs zt-backup` |
| The directory is not writable | `sudo chown 1000:1000 /opt/zt-nms/backups` |

## Access

| Symptom | What to check |
|---|---|
| I forgot the administrator's password | Another administrator resets it; if there is none: `docker compose -p zt-nms run --rm --no-deps -T zt-migrate create-admin --username admin2` |
| My session closes | Behind an HTTPS proxy the cookie is `Secure`: access over HTTPS |

## If none of this solves it

Gather the version (footer or **System → About**), the reason shown on the node's device page and the service logs
(`docker compose -p zt-nms logs <service>`), and open an issue in the repository **without pasting keys, communities or data from
your network**.

## Links

- Previous: [17 · Backups](17-respaldos.md) · Next: [19 · Practical cases](19-casos.md) · Installation detail: [INSTALL.md](../../INSTALL.md)
