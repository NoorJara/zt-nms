# 01 · Introduction

**Goal.** Understand what zt-nms is and how it thinks, before touching the screen.
**Permissions.** None. **Prerequisites.** None.

## What it is

zt-nms is a network management system (NMS) for multi-vendor transport networks: Cisco, Huawei, Ericsson, Raisecom, optical and
microwave transport, MPLS. You add a device with its IP address and an SNMP profile (v2c or v3): the system **identifies it by
itself**, **discovers what it exposes** and shows the operator a **catalog** to choose what to monitor.

![Network status: the first thing you see on login](../../capturas/demo-presentacion/inicio-en.png)
*Figure 1. Home («Network status»): node availability, alerts, interfaces and the health of the system itself.*

## "No templates"

Other systems keep one template per device model. Here there are none:

- the **profile** describes *how to understand* a device (how to identify it, which tables to read);
- the **catalog** shows *what that device really has* (interfaces, sensors, protocols, neighbors);
- the **policy** only says *how and when* to collect, never a list of OIDs or metrics per device type.

What a device does not expose does not appear, and nothing is monitored until the operator confirms it.

## The flow, end to end

1. **Add the node** (by hand, from a spreadsheet, or imported from other systems): IP, site and credential.
2. **Automatic introspection**: identifies vendor, family, model and operating system; discovers interfaces, sensors, protocols and
   neighbors, over SNMP and, for what SNMP does not provide, over **read-only** commands (SSH/Telnet) from an allowed list.
3. **Catalog** grouped by category (system, interfaces, optics, protocols, environment…).
4. **The operator chooses what to monitor**, device by device or with bulk selection and reusable policies.
5. **Collection, alerts and events** on what was chosen: time series, rules, SNMP traps and notifications.

## System components

| Component | What it does |
|---|---|
| Web (`zt-api`) | The interface and the API this manual uses |
| Poller | Collects the metrics that were chosen |
| Worker | Discovery, alerts, topology, alarm diagnostics, synchronization with external sources and AI tasks |
| `zt-trapd` | Receives SNMP traps |
| Database | PostgreSQL with TimescaleDB: inventory, time series and audit |
| Backup (`zt-backup`) | Scheduled daily database backup |

## What zt-nms does not do

- **It changes nothing on the network.** The device CLI is read-only (`display`/`show` from an allowed list in the profile); there is
  never a configuration mode or free text.
- **It does not keep passwords in view.** SNMP and CLI credentials are stored encrypted and never shown again.
- **It does not claim what it cannot prove.** An alarm closes by itself only with evidence (for example, a later poll showing the
  port "up"), and the AI assistant answers only with data the system already stored.

## What is validated

Everything was tested in a **laboratory with simulated devices**. Validation with real devices in a production network is pending
and is stated as such in every chapter that depends on it.

**Next:** [02 · Quick start](02-inicio-rapido.md).
