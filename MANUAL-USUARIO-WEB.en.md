# User manual: the zt-nms web platform

How to use zt-nms from the browser once it is installed: sign in, add devices, choose what to monitor, check the health of the system itself and handle alerts and traps.

> This is the English edition of [`MANUAL-USUARIO-WEB.md`](MANUAL-USUARIO-WEB.md) (Spanish). Menu and button names are written as they appear in the English interface (**Account → Interface language** or the language selector at the bottom of every page).

**About the screenshots.** Each section says which image illustrates that screen, so a visual presentation can be put together later. Almost all of them come from zt-nms **0.19.0 on the synthetic laboratory** (devices `172.31.10.x`, fictitious sites); the 0.19.2 interface may differ in details. The screenshots are in Spanish. Where there is no screenshot, the text says «no screenshot».

All image paths are relative to the root of the repository (`docs/capturas/...`).

## Contents

1. [Signing in and changing the password](#1-signing-in-and-changing-the-password)
2. [Tour of the screen and the menu](#2-tour-of-the-screen-and-the-menu)
3. [Home: the state of the network](#3-home-the-state-of-the-network)
4. [Adding a node](#4-adding-a-node)
5. [Importing many nodes](#5-importing-many-nodes)
6. [The node list and the node detail page](#6-the-node-list-and-the-node-detail-page)
7. [Catalog: choosing what to monitor](#7-catalog-choosing-what-to-monitor)
8. [Data: time series](#8-data-time-series)
9. [System → Health](#9-system--health)
10. [Alerts](#10-alerts)
11. [SNMP traps](#11-snmp-traps)
12. [Topology, map, sites and data sources](#12-topology-map-sites-and-data-sources)
13. [Operational assistant (AI)](#13-operational-assistant-ai)
14. [Operation and administration](#14-operation-and-administration)
15. [Table of screenshots](#15-table-of-screenshots)

---

## 1. Signing in and changing the password

1. Open `http://<server>:8480` (the port is chosen at installation; 8480 by default). If the administrator published zt-nms behind an HTTPS proxy, use the address they give you.
2. On the **zt-nms · “Sign in with your local user”** screen, type your user name and password and press **Sign in**.
3. The installer creates the initial administrator and shows a *temporary password* **only once**. The first time, zt-nms asks you to change it before going on: **Current password**, **New password** and **Repeat new password** (at least 10 characters and different from the user name). You can change it again later from your account.

**Roles.** What you see depends on your role: *viewer* (view only), *operator* (also adds and imports nodes and uses the read-only CLI) and *administrator* (also credentials, users, audit, backups, data sources and the AI engine). A menu group with nothing visible for your role is not drawn.

**Interface language.** English and Spanish are included. The language selector is at the bottom of every page, and **Account → Change password** has an **Interface language** card: the choice is saved to your user and applies in any browser you sign in from. Without a saved choice, the language comes from the browser.

**Screenshots:** `docs/capturas/demo-presentacion/ingreso.png` (sign-in screen) and `docs/capturas/demo-presentacion/cambiar-contrasena.png` (password change).

<!-- galeria -->
**Screenshots for this section**

![ingreso](docs/capturas/demo-presentacion/ingreso.png)

![cambiar contrasena](docs/capturas/demo-presentacion/cambiar-contrasena.png)
<!-- /galeria -->

## 2. Tour of the screen and the menu

On the left there is an icon bar that expands with the menu button (☰). The groups and their entries are:

| Group | Entries (depending on your role) |
|---|---|
| *(loose)* | **Home** |
| **Inventory** | Nodes · Map · Add node · Import · Credentials |
| **Monitoring** | How to collect · What to monitor · Alerts |
| **Transport** | Topology · Data sources |
| **AI / ML** | Operational assistant · Anomalies · Shift handover · Documents (RAG) · Assistant engine |
| **Operations** | Validator · MIBs · CLI · Events |
| **System** | Health · Users · Audit · Backups · About |

Top right there is a clock with the local time. The active modules depend on how it was installed (`ZTNMS_MODULES`); if you do not see an entry, its module is not active or your role does not allow it.

**Screenshots:** `docs/capturas/demo-presentacion/inicio.png` (icon sidebar and header) and `docs/capturas/ronda-web/inicio-escritorio.png` (later version of Home).

<!-- galeria -->
**Screenshots for this section**

![inicio](docs/capturas/demo-presentacion/inicio.png)

![inicio escritorio](docs/capturas/ronda-web/inicio-escritorio.png)
<!-- /galeria -->

## 3. Home: the state of the network

**Home** («Network status») refreshes by itself every 30 seconds and summarizes, in cards:

- **Node availability**: total, UP, DOWN, WARNING and not monitored, according to the last SNMP check.
- **Affected sites**: sites with at least one node down.
- **Active alerts**: critical, warnings, info and acknowledged, with links to **View alerts** and **received traps**.
- **Interfaces**: total, active, with errors and with degraded power levels.
- **Poller**: whether it is in service and when it last did a round with work.
- **zt-nms server**: CPU, RAM, disk and uptime of the server where the web runs.
- **Network summary and assistant**: scope, available nodes, open and pending alerts, with access to **Ask the AI** (see §13).

At the top, three shortcuts: **Import nodes**, **Add node** and **View topology**.

**Screenshots:** `docs/capturas/demo-presentacion/inicio.png`; later versions of Home in `docs/capturas/ronda-web/inicio-escritorio.png` and `docs/capturas/inicio-preguntar/clic-383.png`.

<!-- galeria -->
**Screenshots for this section**

![inicio](docs/capturas/demo-presentacion/inicio.png)

![inicio escritorio](docs/capturas/ronda-web/inicio-escritorio.png)

![clic 383](docs/capturas/inicio-preguntar/clic-383.png)
<!-- /galeria -->

## 4. Adding a node

*Role required: operator.* **Inventory → Add node** (or the **Add node** button on Home and on the Nodes list). A node is a network device that zt-nms will discover and monitor. There are no per-model templates: the system identifies the device by itself.

Main fields:

- **Management IP** (the one SNMP and CLI use) and **SAFE IP** (optional, informational).
- **Site**: mnemonic of the POP or site where the device is. Every node belongs to a site. If the site does not exist, **Site details if it is new** appears (name, type, latitude and longitude) and the site is created automatically.
- **Node name**, **Node type** (ATN, ACSR, R6K, PE, OTHER) and **Role**: optional; whatever is missing is filled in by discovery.
- **Primary SNMP credential**: «inherit from the site / default» or a saved profile; **+ New credential** lets you create one without leaving the form.
- **SSH/Telnet access**: **Access method** (inherit, SSH or Telnet), **SSH/Telnet credential**, **CLI port** and **Fallback credentials**. SSH requires accepting the device's identity before authenticating; Telnet sends credentials in clear text (only for an isolated management network).
- **SAFE console** (optional): console server, protocol, TCP port of the line and SAFE credential, to read the device through its console if its usual management does not respond. Saving the node **does not open sessions**. Screenshot of the collapsed «SAFE console» section: `docs/capturas/consola-safe/agregar-nodo.png`.
- **Advanced**: exact prompt name; fallback SNMP credential; vendor and model hints.

Before saving, **Test credentials** checks that the device answers with the chosen credentials. The **What to monitor** section offers three modes: **Discover and choose later** (the default: the device is discovered and no metrics are collected until you confirm; the availability check every 5 minutes, the full rediscovery every 24 hours and the LLDP re-read every 12 hours still run, see INSTALL.md section 3), **Apply what is inherited automatically** or **Apply a saved policy automatically**. Then **Add and onboard** creates the node and starts its discovery (identity, interfaces, neighbors and a catalog of what it exposes). SNMP and CLI credentials are chosen among those already saved in **Inventory → Credentials**; an administrator creates them there (they are never written in import files).

**Screenshots:** `docs/capturas/demo-presentacion/agregar-nodo.png` (full form); the result of adding, with the detail page already discovered, in `docs/capturas/demo-presentacion/ficha-atn.png`.

<!-- galeria -->
**Screenshots for this section**

![agregar nodo](docs/capturas/consola-safe/agregar-nodo.png)

![agregar nodo](docs/capturas/demo-presentacion/agregar-nodo.png)

![ficha atn](docs/capturas/demo-presentacion/ficha-atn.png)
<!-- /galeria -->

## 5. Importing many nodes

*Role required: operator.* **Inventory → Import** (or **Import nodes** on the Nodes list). It is used to add nodes or to **update existing nodes in bulk**:

The wizard has four steps, marked at the top: **1. Import**, **2. Discover**, **3. Choose what to monitor** and **4. Verify samples**. Inside step 1 you choose between **Import new nodes** and **Update existing nodes** (fixes chosen fields in bulk, with a preview of each change).

1. Upload a CSV or Excel file, or **paste a list** into the box. **Download template** gives a CSV with only the header of the columns the system recognizes (comma, semicolon or tab; UTF-8; up to 5,000 rows). With an Excel file, the columns are assigned in the next step and the file is not saved. There is also an import from Zabbix (JSON file or API, administrators only).
2. Set what applies to the rows that do not bring it: default role, SNMP and SSH/Telnet credentials (primary and fallback), CLI access and saved policy. Options: «only create the nodes, without starting discovery» (not recommended) and «overwrite the coordinates of sites that already have them».
3. **Preview**: says which rows are imported and which are not, and why, and lets you fix the site before confirming.
4. Confirm. The progress and results screens follow, and then the review of the batch (what was found, what is missing, what to monitor).

When adding, only **`ip_gestion`** and **`sitio`** are mandatory. Credentials are given by the **name** of one already saved; a file never carries passwords or communities. The full description of the columns is in `docs/IMPORTACION.md`.

**Screenshots:** `docs/capturas/demo-presentacion/importar.png` (step 1 with the table of template columns, tall image); the resulting list in `docs/capturas/demo-presentacion/nodos.png`.

<!-- galeria -->
**Screenshots for this section**

![importar](docs/capturas/demo-presentacion/importar.png)

![nodos](docs/capturas/demo-presentacion/nodos.png)
<!-- /galeria -->

## 6. The node list and the node detail page

**Inventory → Nodes** (`docs/capturas/demo-presentacion/nodos.png`):

- Filters by **Search** (IP, name, model), **Site**, **Vendor**, **Role**, **Node type** and **Monitoring**.
- The table shows node and IP, type, device (vendor and model), operating system, site, SNMP status, state (UP/DOWN), monitoring, onboarding and how many **catalog items** were detected.
- Export of the inventory to Excel or CSV (nodes, sites, components, interfaces).
- Actions on the selected ones: **Delete the selected** (asks for confirmation and shows what is lost), **Change site**, **Apply policy to the selected** and **Enable/disable an item**.

Opening a node shows its **detail page** (`docs/capturas/demo-presentacion/ficha-atn.png`): inventory name, observed sysName, IP, site, role, vendor, family, model, operating system, identification profile, sysObjectID, sysDescr, the SNMP credential used and its last query, CLI (**Read-only CLI access and console**, **LLDP neighbors**, **Impact if it goes down**), management and SAFE console (`docs/capturas/consola-safe/ficha-nodo-consola-asignada.png` with an assigned line, `docs/capturas/consola-safe/ficha-nodo-sin-consola.png` without one: the line's identity shows as «pending verification» until an administrator confirms it). From the detail page: **Edit name**, **Re-discover** and **Ask about this device** (see §13).

<!-- galeria -->
**Screenshots for this section**

![nodos](docs/capturas/demo-presentacion/nodos.png)

![ficha atn](docs/capturas/demo-presentacion/ficha-atn.png)

![ficha nodo consola asignada](docs/capturas/consola-safe/ficha-nodo-consola-asignada.png)

![ficha nodo sin consola](docs/capturas/consola-safe/ficha-nodo-sin-consola.png)
<!-- /galeria -->

## 7. Catalog: choosing what to monitor

zt-nms uses no templates: after discovery it shows **what the device really has**, grouped by category (system, interfaces, optics, protocols, environment...). On the Nodes list, the **“N items”** link on each row opens that node's catalog.

In the catalog (`docs/capturas/demo-presentacion/catalogo.png`):

- Each item has a checkbox, a ★ mark if it is **recommended**, its current reading and a proposed polling **interval** (seconds).
- Buttons per category: **Check recommended**, **Check recommended for the fleet**, **Check the whole category**, **Uncheck the category**.
- **Checking does not activate anything.** Below, the bar «Found · chosen · to activate» and **Review selection** lead to a final review; monitoring is activated only when you confirm it.

**Monitoring → What to monitor** (`docs/capturas/demo-presentacion/que-monitorear.png`) stores **policies**: what to activate from each device's catalog (by category and with selectors such as «only UP»), never lists of OIDs. They apply to one node, a selection, a vendor, a site or a role, and also to whatever is discovered later. **Monitoring → How to collect** (administrator, `docs/capturas/demo-presentacion/como-recolectar.png`) sets the weekly monitoring and rediscovery windows, the intervals and the discovery budget; values are inherited global → site → role → node.

<!-- galeria -->
**Screenshots for this section**

![catalogo](docs/capturas/demo-presentacion/catalogo.png)

![que monitorear](docs/capturas/demo-presentacion/que-monitorear.png)

![como recolectar](docs/capturas/demo-presentacion/como-recolectar.png)
<!-- /galeria -->

## 8. Data: time series

From a node, **Data** shows charts of what is being monitored (sensor temperature, CPU, memory, traffic...) with a **Period** selector (24 hours and others) and the **View** button. At the top it says how many items are active and the time of the last reading. Links: **Back to the node** and **Catalog (what to monitor)**.

**Screenshot:** `docs/capturas/demo-presentacion/datos.png`.

<!-- galeria -->
**Screenshots for this section**

![datos](docs/capturas/demo-presentacion/datos.png)
<!-- /galeria -->

## 9. System → Health

*Menu System → Health; the screen is titled «System».* It shows the health **of zt-nms itself** (not of the devices), measured by an internal collector every minute; the screen refreshes every 30 s.

- **Overall state**: Healthy / Degraded, with the time of the collector's last reading.
- **Collection work**: per collector and lane (SNMP, SSH/Telnet), state, number of items, **last useful work** (the last valid sample saved from a device) and **next expected poll**.
- **Poller**: cycles per minute, average time per cycle, nodes per cycle, nodes with a timeout or unreachable, maximum lag.
- **Database**: size of the database and of the series, samples per minute, connections, slow queries.
- Links: **State by module**, **Check the collector quotas** and **API JSON** (to integrate it with other tools).

Health also warns about the **purge of old data**: if there is expired data that has not been deleted, or the retention policies are missing or were altered, a notice appears. A collector with no work still reports every minute; not recording cycles is not a failure.

**Screenshots:** `docs/capturas/demo-presentacion/salud.png`; later version in `docs/capturas/ronda-web/sistema-abierto-escritorio.png`. **About** (installed version): `docs/capturas/version-dev/dev-escritorio-acerca.png`.

<!-- galeria -->
**Screenshots for this section**

![salud](docs/capturas/demo-presentacion/salud.png)

![sistema abierto escritorio](docs/capturas/ronda-web/sistema-abierto-escritorio.png)

![dev escritorio acerca](docs/capturas/version-dev/dev-escritorio-acerca.png)
<!-- /galeria -->

## 10. Alerts

**Monitoring → Alerts** has four tabs: **Active**, **History**, **Trap events and rules** and **Metric rules**.

**Active** (`docs/capturas/demo-presentacion/alertas.png`): counters by severity (critical, warnings, info, acknowledged) and filters by **Status**, **Severity**, **Site**, **Type**, **Node** and dates. Each row shows severity, alert (with a link to the detail), node, site, since when and status, and the **Acknowledge** button (the operator takes note of the alert without closing it).

**Alert detail** (`docs/capturas/demo-presentacion/alerta-trap.png`): severity and status, node, origin (SNMP trap or metric rule), when it was opened and, if it was closed, **when and why**. An alert closes by itself **only with evidence**: for example, a later poll that shows the port «up». Below is the **Timeline**, an append-only record (nothing is edited or deleted). The **Ask about this alarm** button opens the assistant with that context (see §13).

**Alarm of a node with no management** (`docs/capturas/consola-safe/alarma-nodo-sin-gestion.png`): when it opens, the alert brings a **transport and evidence report** (`docs/capturas/consola-safe/informe-alarma.png`): the probable segment, what allows pointing at it, what happened, the probable cause, what to check first, the evidence for and against, the missing data, the cited guide and the audits of the last 24 h. It distinguishes what was observed from what is recorded on the map and does not declare a cause the evidence does not support; the report is written by zt-nms with rules, without a language model.

**Metric rules**: thresholds per rule; the editor has a preview. Screenshot: `docs/capturas/ronda-3/regla-editor-vista-previa.png`. Complete life cycle of an alarm (opens, worsens, improves, recovers, node with no response): `docs/capturas/ciclo-alarmas/` (`1-abre.png` to `10-puerto-caido.png`).

<!-- galeria -->
**Screenshots for this section**

![alertas](docs/capturas/demo-presentacion/alertas.png)

![alerta trap](docs/capturas/demo-presentacion/alerta-trap.png)

![alarma nodo sin gestion](docs/capturas/consola-safe/alarma-nodo-sin-gestion.png)

![informe alarma](docs/capturas/consola-safe/informe-alarma.png)

![regla editor vista previa](docs/capturas/ronda-3/regla-editor-vista-previa.png)

![1 abre](docs/capturas/ciclo-alarmas/1-abre.png)

![10 puerto caido](docs/capturas/ciclo-alarmas/10-puerto-caido.png)
<!-- /galeria -->

## 11. SNMP traps

**Alerts → Trap events and rules** has three sub-tabs: **Received traps**, **Trap rules** and **L2 loop correlation**.

**Received traps** (`docs/capturas/demo-presentacion/traps.png`): the SNMP v2c traps that `zt-trapd` receives, explained with the loaded MIBs. Filters by **Type**, **OID**, **Node or source** and **Last hours**.

- **received**: it came from a known device with an accepted community. It is linked to the node and to the exact interface (e.g. `linkDown` with its `ifIndex`), and an **Open** link leads to the alert it opened. The full variables are seen under «N variables».
- **rejected**: it came from an unknown source or with a community that is not accepted. Only communities of profiles marked «for traps» are accepted. The community is never stored.

**Trap rules**: the operator defines which trap opens a failure that is visible on Home and in the chat. The life cycle of an alert opened by a trap and resolved by polling is seen in `docs/capturas/ciclo-alarmas/8-trap-abre.png` and `docs/capturas/ciclo-alarmas/9-trap-cerrada.png`; an already interpreted trap in `docs/capturas/tuning/trap-interpretado.png`.

<!-- galeria -->
**Screenshots for this section**

![traps](docs/capturas/demo-presentacion/traps.png)

![8 trap abre](docs/capturas/ciclo-alarmas/8-trap-abre.png)

![9 trap cerrada](docs/capturas/ciclo-alarmas/9-trap-cerrada.png)

![trap interpretado](docs/capturas/tuning/trap-interpretado.png)
<!-- /galeria -->

## 12. Topology, map, sites and data sources

- **Transport → Topology** (`docs/capturas/demo-presentacion/topologia.png`): graph of the network with sites as containers and devices with their type. Links are **discovered by LLDP** (read through CLI); the legend distinguishes «Site membership», «LLDP observed», «Inferred» and «Summarized links». There is a search box, zoom and filters; **Compare OSPF routes** is at the top right.
- **Inventory → Map** (`docs/capturas/demo-presentacion/mapa.png`): the POPs on a map, with the fiber, microwave and E-band links that the external graph brings, and the site type on the edge of the point. The base map is downloaded by the browser (OpenStreetMap tiles); if the administrator left `ZTNMS_MAP_TILE_URL` empty, there is no base map.
- **Sites** (advanced, `docs/capturas/demo-presentacion/sitio.png`): list of sites with type, status, coordinates and number of nodes. The site is a node attribute; this screen is for cleaning up empty sites and editing their data.
- **Transport → Data sources** (administrator, `docs/capturas/demo-presentacion/fuentes.png`): connects external systems **read-only** (today Neo4j, with the transport graph). **Test connection**, **Sync now**, **Edit** and **Add source**. If the source does not respond, the rest of zt-nms keeps working. What comes from the graph appears on the site and node detail pages: `docs/capturas/demo-presentacion/neo4j-agg.png`, `neo4j-nodo.png` and `neo4j-radio.png`.

<!-- galeria -->
**Screenshots for this section**

![topologia](docs/capturas/demo-presentacion/topologia.png)

![mapa](docs/capturas/demo-presentacion/mapa.png)

![sitio](docs/capturas/demo-presentacion/sitio.png)

![fuentes](docs/capturas/demo-presentacion/fuentes.png)

![neo4j agg](docs/capturas/demo-presentacion/neo4j-agg.png)

![neo4j nodo](docs/capturas/demo-presentacion/neo4j-nodo.png)

![neo4j radio](docs/capturas/demo-presentacion/neo4j-radio.png)
<!-- /galeria -->

## 13. Operational assistant (AI)

**AI / ML → Operational assistant** (`docs/capturas/demo-presentacion/ia-nodo.png`). You ask «as on shift»: it answers with data zt-nms already saved and with the loaded guides. **Typing does not connect to any device**: a live diagnosis (read-only) is run only when you confirm the button that names the device.

- You can narrow the context to a device or an alarm (**Asking about: Device X**, **Change device**, **Choose an alarm**, **Remove the context**). The **Ask about this device** (detail page) and **Ask about this alarm** (detail) buttons open it already narrowed.
- The answer brings **References** and, under **How this answer was obtained**, where each piece of data came from. If a language model is configured, its **Model observations** are shown separately; without a model, it answers only with the saved data.
- **Anomalies** and **Shift handover** (`docs/capturas/ai-briefing/briefing-escritorio.png`) summarize what changed.
- **Assistant engine** (administrator): chooses the engine, for example your own Ollama, without the data leaving the server. Screenshot: `docs/capturas/ai-motor/motor-escritorio-entorno.png`; answer with a model: `docs/capturas/ai-modelo/modelo-escritorio-respuesta.png`.
- **Documents (RAG)**: loaded guides and manuals that the assistant cites. Screenshot: `docs/capturas/diagnostico-documental/cita-abierta.png`.

The «Network summary and assistant» on Home uses the same assistant: `docs/capturas/inicio-preguntar/clic-383.png`.

**Language of the assistant.** When a language model is configured, it is told to write in the interface language, and the checks that police its sentences (figures, causes, steps outside the guide, statements about the present) know both English and Spanish. Understanding the *question* is more limited in English: the shortcuts that recognize frequent questions («failures of the last 24 h», «CPU of node X», «diagnose X now») are written for Spanish. In English, a question those shortcuts do not recognize goes to the model's general path (if there is one configured) instead of a shortcut; with no model it may be answered less precisely. Data already stored in the database (alert titles, events, audit records) stays in the language it was written in.

<!-- galeria -->
**Screenshots for this section**

![ia nodo](docs/capturas/demo-presentacion/ia-nodo.png)

![briefing escritorio](docs/capturas/ai-briefing/briefing-escritorio.png)

![motor escritorio entorno](docs/capturas/ai-motor/motor-escritorio-entorno.png)

![modelo escritorio respuesta](docs/capturas/ai-modelo/modelo-escritorio-respuesta.png)

![cita abierta](docs/capturas/diagnostico-documental/cita-abierta.png)

![clic 383](docs/capturas/inicio-preguntar/clic-383.png)
<!-- /galeria -->

## 14. Operation and administration

- **Operations → CLI** (operator, `docs/capturas/demo-presentacion/cli.png`): «Read-only CLI». Lists the nodes with their site, IP, vendor and an access status (**Ready** or **No access**); **Open console** opens only `display`/`show` commands from the profile's allowed list, and every execution is audited. There is never free text or configuration mode.
- **Operations → Validator** (`docs/capturas/demo-presentacion/validador.png`): reads interfaces, errors and power levels of a node or site live.
- **Operations → Events** (`docs/capturas/demo-presentacion/eventos.png`): what happened in the network or when adding (node added, discovery, state changes), with filters by node, type and dates. It is not the audit.
- **Inventory → Credentials** (administrator, `docs/capturas/demo-presentacion/credenciales.png`): tabs **SNMP**, **SSH/Telnet**, **SAFE consoles** and **Assign to nodes**. In **SAFE consoles** (`docs/capturas/consola-safe/credenciales-consolas-safe.png`) the console servers are registered (one TCP port per serial line), their assigned lines and, for each line, the device expected at the prompt and whether it matches its sysName. Reusable v2c (community) or v3 profiles; inheritance is node → site → default profile. Secrets are stored encrypted and never shown.
- **System → Users** (administrator, `docs/capturas/demo-presentacion/usuarios.png`): **New user** with role *admin* (users and configuration), *operator* (nodes, documents) or *viewer* (view only); a temporary password is generated. On each row: change role, enable or disable, and **Reset password**.
- **System → Audit** (administrator, `docs/capturas/demo-presentacion/auditoria.png`): read-only record of who did what, with filters and **Export CSV**; nobody can edit or delete it from the web. In that screenshot the client addresses were replaced by a documentation address (`198.18.0.10`).
- **System → Backups** (administrator): schedule of the daily backup, how many are kept, directory, **Back up now** and the latest runs. Restoring is done from the server with `./packaging/zt-restore.sh`. **No screenshot** (see below).
- **System → About** (`docs/capturas/demo-presentacion/acerca-de.png`): installed version, Python, PostgreSQL, migration status, active modules and version history.
- **Operations → MIBs**: catalog of loaded MIBs. No screenshot.

<!-- galeria -->
**Screenshots for this section**

![cli](docs/capturas/demo-presentacion/cli.png)

![validador](docs/capturas/demo-presentacion/validador.png)

![eventos](docs/capturas/demo-presentacion/eventos.png)

![credenciales](docs/capturas/demo-presentacion/credenciales.png)

![credenciales consolas safe](docs/capturas/consola-safe/credenciales-consolas-safe.png)

![usuarios](docs/capturas/demo-presentacion/usuarios.png)

![auditoria](docs/capturas/demo-presentacion/auditoria.png)

![acerca de](docs/capturas/demo-presentacion/acerca-de.png)
<!-- /galeria -->

## 15. Table of screenshots

| Section | Main screenshot | Others |
|---|---|---|
| 1. Signing in | `docs/capturas/demo-presentacion/ingreso.png` | `docs/capturas/demo-presentacion/cambiar-contrasena.png` |
| 2. Menu | `docs/capturas/demo-presentacion/inicio.png` | `docs/capturas/ronda-web/inicio-escritorio.png` |
| 3. Home | `docs/capturas/demo-presentacion/inicio.png` | `docs/capturas/inicio-preguntar/clic-383.png` |
| 4. Adding a node | `docs/capturas/demo-presentacion/agregar-nodo.png` | `docs/capturas/demo-presentacion/ficha-atn.png` |
| 5. Import | `docs/capturas/demo-presentacion/importar.png` | `docs/capturas/demo-presentacion/nodos.png` |
| 6. Nodes and detail page | `docs/capturas/demo-presentacion/nodos.png`, `ficha-atn.png` | — |
| 7. Catalog | `docs/capturas/demo-presentacion/catalogo.png` | `docs/capturas/demo-presentacion/que-monitorear.png`, `como-recolectar.png` |
| 8. Data | `docs/capturas/demo-presentacion/datos.png` | — |
| 9. Health | `docs/capturas/demo-presentacion/salud.png` | `docs/capturas/ronda-web/sistema-abierto-escritorio.png`, `version-dev/dev-escritorio-acerca.png` |
| 10. Alerts | `docs/capturas/demo-presentacion/alertas.png`, `alerta-trap.png` | `docs/capturas/ronda-3/regla-editor-vista-previa.png`, `docs/capturas/ciclo-alarmas/` |
| 11. Traps | `docs/capturas/demo-presentacion/traps.png` | `docs/capturas/tuning/trap-interpretado.png`, `ciclo-alarmas/8-trap-abre.png`, `9-trap-cerrada.png` |
| 12. Transport | `docs/capturas/demo-presentacion/topologia.png`, `mapa.png`, `sitio.png`, `fuentes.png` | `neo4j-agg.png`, `neo4j-nodo.png`, `neo4j-radio.png` |
| 13. Assistant | `docs/capturas/demo-presentacion/ia-nodo.png` | `docs/capturas/ai-motor/motor-escritorio-entorno.png`, `ai-briefing/briefing-escritorio.png`, `diagnostico-documental/cita-abierta.png` |
| 4, 6, 10 and 14. SAFE console and alarm report | `docs/capturas/consola-safe/agregar-nodo.png`, `ficha-nodo-consola-asignada.png`, `ficha-nodo-sin-consola.png` | `informe-alarma.png`, `alarma-nodo-sin-gestion.png`, `credenciales-consolas-safe.png` |
| 14. Administration | `docs/capturas/demo-presentacion/cli.png`, `credenciales.png`, `usuarios.png`, `auditoria.png` | `validador.png`, `eventos.png`, `acerca-de.png` |

**Screens without a screenshot:** **System → Backups** and **Operations → MIBs**. Backups was captured, but the backup service was not running in the demonstration environment and the screen showed the notice «The zt-backup service is not responding», which would be confusing; it is better to take it on an installation with the service active.
