# 03 · User interface

**Goal.** Know where everything is, what the states mean and what each role sees.
**Permissions.** Everyone. **Prerequisites.** Being logged in ([02 · Quick start](02-inicio-rapido.md)).

## The screen

On the left there is an icon bar that expands with the menu button (☰). Top right, a clock with the browser's local time. At the
bottom, the installed version and the language selector.

![Sidebar and Home](../../capturas/demo-presentacion/inicio-en.png)
*Figure 1. Icon sidebar, header with shortcuts and Home cards.*

## The menu

| Group | Entries (depending on your role) |
|---|---|
| *(standalone)* | **Home** |
| **Inventory** | Nodes · Map · Add node · Import · Credentials |
| **Monitoring** | How to collect · What to monitor · Alerts |
| **Transport** | Topology · Data sources |
| **AI / ML** | Operational assistant · Anomalies · Shift handover · Documents (RAG) · Assistant engine |
| **Operations** | Validator · MIBs · CLI · Events |
| **System** | Health · Users · Audit · Backups · About |

Active modules depend on how it was installed (`ZTNMS_MODULES`). **If you do not see an entry**, its module is not active or your
role does not allow it: a group with nothing visible for your role is not drawn.

## Roles

| Role | What it can do |
|---|---|
| **Read-only** | View only |
| **Operator** | Also adds and imports nodes, chooses what to monitor and uses the read-only CLI |
| **Administrator** | Also credentials, users, audit, backups, data sources and the AI engine |

## Home: network status

**Home** refreshes by itself every 30 seconds:

- **Node availability**: total, UP, DOWN, WARNING and not monitored, according to the last SNMP check.
- **Affected sites**: sites with at least one node down according to the last stored state.
- **Active alerts**: critical, warnings, informational and acknowledged, with links to **View alerts** and **received traps**.
- **Interfaces**: total, active, with errors and with degraded power levels. "no data" means there are no active items of that type yet.
- **Poller** and **zt-nms server**: whether collection is in service and how the server running the web is doing.
- **Network summary and assistant**: scope, available nodes, open and pending alerts, and access to **Ask the AI**.

At the top there are three shortcuts: **Import nodes**, **Add node** and **View topology**.

## What the states mean

| State | Meaning |
|---|---|
| **UP** | The last SNMP check answered and there is nothing to warn about |
| **WARNING** | It answered, or failed, in a way that deserves attention. The device page gives the reason: SNMP access rejected, query failed, no answer in consecutive queries, recent reboot or an onboarding stage that failed |
| **DOWN** | The node is down in the last stored state; the alert and the node's page explain what this is based on |
| **Not monitored** | There is no check yet (for example, a node just added) |

States reflect **the last stored check**, not a live read.

## Language

The interface is available in Spanish and English. Each user chooses theirs in **Password → Interface language** (it is saved in
their user and applies in any browser). With no saved choice, the browser's language is used. The selector is also in the footer of
every page («Español · English»).

## Common errors

| Symptom | What to check |
|---|---|
| A menu entry is missing | Your role does not allow it or the module is not active (`ZTNMS_MODULES`) |
| The interface is still in Spanish | Choose the language in **Password → Interface language**; reload with Ctrl+F5 |
| The footer shows an old version | That installation was not updated: repeat the installation with the new version ([INSTALL.md](../../INSTALL.md), section 4) |

## Links

- Previous: [02 · Quick start](02-inicio-rapido.md) · Next: [07 · Monitoring](07-monitoreo.md)
