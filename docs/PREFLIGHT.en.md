# Pre-update check

Before touching anything, `install.sh` analyses which accesses of the current installation would stop working with the new
version (SSH identity rules, Telnet and SAFE console consent, per-node trap profile). On an update it is not optional: it runs
by itself, also unattended. It does not run on a fresh install or a restore.

```bash
sudo ./install.sh --preflight                 # analysis only; .env, database and containers are not changed
sudo ./install.sh --preflight --format json   # same, as JSON (no secrets)
sudo ./install.sh --ack-impact <ID>           # accept exactly that report and let the update continue
sudo ./install.sh --recheck                   # after updating: compare the real result with the prediction
```

## How it decides
It reads the old database in a read-only transaction (no Alembic, new app not started) and compares **per destination** (node,
purpose, address, port), never by totals. Each destination is one of:
- **LOSS**: worked before, will be pending with the new version.
- **RISK**: cannot be guaranteed (e.g. several trap profiles were admitted and which was used is unknown).
- **ALREADY PENDING**: already blocked in the installed version; not a new loss.
- No finding: unchanged (e.g. SSH with a verified fingerprint).

SSH by installed version (0.18.0 onwards already verifies keys): a verified fingerprint for that destination keeps working;
without one it only worked if a **live «report» transition** covered the node (that is a LOSS); under `enforce`, with an expired
transition, or for a node created after the transition was enabled it was already blocked (ALREADY PENDING); a changed or
revoked fingerprint already stopped the session and is reviewed separately. A previous login is **not** proof of identity. Telnet
and SAFE console need explicit per-destination consent (0048 voided earlier ones; they are not restored). Traps: before 0.19.1
any community of a profile flagged «for traps» was accepted; now only the one that applies to the node.

## Exit codes
| Code | Meaning |
|---|---|
| 0 | Compatible: continues on its own |
| 20 | Loss or risk: stops before modifying anything; continuing needs `--ack-impact` with the exact ID |
| 21 | Acknowledgement rejected (expired, for another report or another state) |
| 40 | Incomplete analysis (database unreachable, schema not understood): stops; a report from another run is never accepted |
| 50 | The update was already applied and there is an **unexpected** loss (the check should have foreseen it) |

Accepting **grants no access**: it only acknowledges what will be pending. It is valid 24 h, records who accepted and exactly
what it covered, and is revalidated against the database right before applying. Fingerprints are never auto-accepted, no
passwords are sent during analysis and there is no fallback to Telnet.

## Files (`/opt/zt-nms/preflight/`, mode 0400)
`report-<ID>.json`, `before-<ID>.json` (the «before» reference), `latest.json`, `ack-<ID>.json`, `post-<ID>.json`. The ID is a
hash of the content without timestamps. They hold no passwords, communities or private keys.

## After updating
The comparison separates **foreseen losses** (already warned), **unexpected losses** (a bug in the check; exit 50) and
**pending** (already were, or no evidence), and shows monitoring coverage apart from service health. A spontaneous trap can
take a while: none arriving yet proves nothing. `--recheck` re-evaluates without reinstalling.

## Tests
`pytest tests/unit/test_preflight.py tests/integration/test_preflight_db.py` and, on the isolated server,
`scripts/test_preflight_upgrade.sh loss|enforce|expired|compatible <old bundle> <new bundle>` (one folder per version and run;
the lab checks the analysis against what the old version's own code decides).
