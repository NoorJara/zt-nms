# 13 · Operations tools: CLI, validator and events

**Goal.** Query a device live, safely, and follow what happened on the network.
**Permissions.** Operator (CLI and Validator); read-only (Events). **Prerequisites.** For the CLI, an access method and credential on
the node with its SSH identity accepted ([04 · Credentials](04-credenciales.md)).

## Operations → CLI (read-only)

Lists nodes with their site, IP, vendor and an **access status**: **Ready**, **Accept** (its identity must be accepted), **Review
key**, **Configure** or **No access**. **Open console** shows a **menu** of `display`/`show` commands from the allowed list in the
device profile: **there is no free text and no configuration mode**, and every execution is **audited** with who, what and when.

![Read-only CLI](../../capturas/demo-presentacion/cli-en.png)
*Figure 1. Operations → CLI: nodes and access status.*

Also, **Device SSH identity** gathers the devices' keys: they are accepted with «Trust and continue», one by one or in bulk. An
accepted key that changes blocks access until reviewed.

## Operations → Validator

Reads **live** the interfaces, errors and power levels of a node or site. It is the direct read of the device, unlike **Home**, which
shows the collector's last stored readings.

![Validator](../../capturas/demo-presentacion/validador-en.png)
*Figure 2. Validator: live reading.*

## Operations → Events

Record of what happened on the network or at onboarding: node added, discoveries, state changes, with filters by node, type and
dates. Each event shows the device name **as it was at that moment**. **It is not the audit** (who did what; see
[15 · Administration](15-administracion.md)).

![Events](../../capturas/demo-presentacion/eventos-en.png)
*Figure 3. Operations → Events.*

## Operations → MIBs

**MIB database**: search an OID or a name and it resolves it (OID, name and type, with **View detail**), shows how many standard
modules ship with zt-nms and how many you imported, and lets you **Import MIBs** (`.mib`, `.my`, `.txt` files or a `.zip`), with
**View modules** to check the status of each one. A MIB that is «missing a dependency» asks you to import the indicated module
first; those that were waiting for it recompile by themselves.

![MIB database: resolving an OID or name](../../capturas/demo-presentacion/mibs-busqueda-en.png)
*Figure 4. Operations → MIBs: `IF-MIB::ifDescr` resolved to its OID.*

![MIB modules](../../capturas/demo-presentacion/mibs-modulos-en.png)
*Figure 5. MIB modules: shipped with zt-nms and imported, with their status ("complete" or "partial").*

## Expected result

The console runs only commands from the list, the output reaches the browser and the execution stays in the audit.

## Common errors

| Symptom | What to check |
|---|---|
| The node shows "Accept" or "Review key" | Its SSH identity must be accepted, or the key changed: review it before continuing |
| "No access" or "Configure" | The node has no CLI method or credential: configure them on its device page |
| I want a command that is not in the menu | Only commands from the profile's allowed list are offered; there is no free text |

## Links

- Previous: [12 · Topology](12-topologia.md) · Next: [14 · Artificial intelligence](14-ia.md)
