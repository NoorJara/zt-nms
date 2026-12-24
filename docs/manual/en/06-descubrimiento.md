# 06 · Discovery: how zt-nms learns about a device

**Goal.** Understand what discovery does, what it shows and what to do when something is not discovered.
**Permissions.** Operator to launch it; read-only to see the result.
**Prerequisites.** A node with a credential ([05 · Inventory](05-inventario.md)).

## What it does

When you add a node, and every time you press **Re-discover**, zt-nms:

1. **Identifies** the device: vendor, family, model, version and operating system, from what the device reports (`sysObjectID`,
   `sysDescr`). A **profile** describes how to understand each device family; there are no per-model templates.
2. **Discovers what it exposes**: interfaces, sensors, protocols and their status, over **SNMP**.
3. **Reads what SNMP does not provide**, over the **read-only CLI** (SSH/Telnet) with commands from an allowed list in the profile.
   **LLDP neighbors are discovered only over the CLI**, never over SNMP.
4. **Builds the catalog** of what was found, grouped by category, ready for you to choose ([07 · Monitoring](07-monitoreo.md)).

If the device does not answer, the node is saved anyway and its page explains the reason. A failing stage does not silently leave the
node half done: the page shows it and **Re-discover** repeats the whole process.

## When it is rediscovered

Besides on demand, each node is **rediscovered periodically** (every 24 hours by default, `ZTNMS_REDISCOVERY_INTERVAL_S`), with a
diff: new things appear, and what disappeared is marked «Not observed after completing discovery» instead of being deleted. A
policy can set another interval and a time window (**Monitoring → How to collect**).

![Catalog resulting from discovery](../../capturas/demo-presentacion/catalogo-en.png)
*Figure 1. The catalog is the result of discovery: only what the device really has.*

## Loading vendor MIBs

For zt-nms to explain a vendor's objects and traps by name, import its MIBs in **Operations → MIBs** (once per installation; see
[INSTALL.md](../../INSTALL.md), section 3.1). A MIB that is «missing a dependency» asks you to import the indicated module first;
those that were waiting for it recompile by themselves.

## Expected result

The device page shows the full identification and the catalog has items per category. **Operations → Events** records each discovery
and its changes.

## Common errors

| Symptom | What to check |
|---|---|
| The device is not identified | SNMP credential, network reach from the server, and that the device allows SNMP from that IP |
| The page says there are no LLDP neighbors | Neighbors are read over the CLI: the node needs an access method and CLI credential, and its SSH identity accepted |
| Categories are missing (optics, radio…) | The device profile does not describe them or the device does not expose them. An OID item covers what is missing (see [08](08-importacion.md)) |
| An item disappeared from the catalog | It was marked «Not observed after completing discovery»: it is not deleted; check whether the device still exposes it |
| The first discovery was not recorded | There is no automatic retry: use **Re-discover** on the device page |

## Links

- Previous: [05 · Inventory](05-inventario.md) · Next: [07 · Monitoring](07-monitoreo.md)
