# 05 · Inventory: nodes, sites and device pages

**Goal.** Add devices, find them and understand their page.
**Permissions.** Operator (add, edit, delete); read-only (view).
**Prerequisites.** At least one SNMP credential ([04 · Credentials](04-credenciales.md)).

## Concepts

- **Node**: a network device that zt-nms discovers and monitors.
- **Site** (POP): where the device is, with a **mnemonic**. **Every node belongs to a site.** The site is a node attribute: there is
  no separate site creation; if the mnemonic does not exist, it is created with the node (name, type, latitude and longitude).
- **Role and node type**: ATN, ACSR, R6K, PE or OTHER inform and filter; they give the default role (ATN/ACSR → access, R6K →
  aggregation, PE → PE).

## Procedure: add a node

**Inventory → Add node** (or the **Add node** button on Home and on the Nodes list).

| Field | What to enter |
|---|---|
| **Management IP** | The one SNMP and CLI use. It is the key: it cannot be repeated |
| **SAFE IP** | Optional; today informational only |
| **Site** | Site mnemonic |
| **Node name**, **Node type**, **Role** | Optional: discovery fills in whatever is missing |
| **Primary SNMP credential** | "inherit" or a saved profile; **+ New credential** creates one without leaving |
| **SSH/Telnet access** | Method (inherit, SSH or Telnet), credential, port and backup credentials |
| **SAFE console** | Optional: server, protocol, line port and credential |
| **Advanced** | Exact prompt name, backup SNMP credential, vendor and model hints |

**Test credentials** checks that the device answers. Under **What to monitor** there are three modes: **Discover and choose later**
(the default), **Automatically apply what is inherited** and **Automatically apply a saved policy**. Then **Add and onboard** creates
the node and launches its discovery.

![Node creation](../../capturas/demo-presentacion/agregar-nodo-en.png)
*Figure 1. Creation form.*

![Creation with the SAFE console section](../../capturas/consola-safe/agregar-nodo-en.png)
*Figure 2. The «SAFE console» section of the creation form, collapsed by default.*

## The node list

**Inventory → Nodes**.

- **Filters**: Search (IP, name, model), Site, Vendor, Role, Node type and Monitoring.
- **Columns**: node and IP, type, device (vendor and model), operating system, site, SNMP status, state (UP/DOWN), monitoring,
  onboarding and how many catalog items were detected (the «N items» link opens the catalog).
- **Export** the inventory to Excel or CSV (nodes, sites, components, interfaces).
- **Actions on the selected**: **Delete selected** (asks for confirmation and shows what is lost), **Change site**, **Apply policy to
  selected** and **Activate/deactivate an item**.

![Node list](../../capturas/demo-presentacion/nodos-en.png)
*Figure 3. Inventory → Nodes.*

## A node's device page

Opening a node shows its **device page**: inventory name, observed `sysName`, IP, site, role, vendor, family, model, operating
system, identification profile, `sysObjectID`, `sysDescr`, the SNMP credential used and its last query, the CLI (**Read-only CLI
access and console**, **LLDP neighbors**, **Impact if it goes down**) and the SAFE console.

From the page: **Edit name**, **Re-discover** (repeats the whole discovery) and **Ask about this device** (opens the assistant with
that context).

![A node's device page](../../capturas/demo-presentacion/ficha-atn-en.png)
*Figure 4. Device page of an already discovered node.*

| With a console line | Without a console |
|---|---|
| ![With console](../../capturas/consola-safe/ficha-nodo-consola-asignada-en.png) | ![Without console](../../capturas/consola-safe/ficha-nodo-sin-consola-en.png) |

*Figure 5. The line's identity shows as "pending verification" until an administrator confirms it.*

## Sites

**Inventory → Sites** (advanced) lists sites with type, status, coordinates and number of nodes. It helps clean up empty sites and
edit their data; a site's status comes from its nodes.

![Sites](../../capturas/demo-presentacion/sitio-en.png)
*Figure 6. Site list.*

## Expected result

The node appears in the list with its identification (vendor, family, model, operating system) and its catalog.

## Common errors

| Symptom | What to check |
|---|---|
| The IP is already in use when adding | The management IP is the key and cannot be repeated: look for the node in the list |
| The node was saved but not identified | The device page gives the reason (credential, network). Fix it and use **Re-discover** |
| I want to fix IP, site, role or credentials of many nodes | **Import → Update existing nodes** ([08 · Bulk import](08-importacion.md)): fixes the chosen fields in bulk, with a preview of each change |

## Links

- Previous: [04 · Credentials](04-credenciales.md) · Next: [06 · Discovery](06-descubrimiento.md)
