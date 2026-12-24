# 08 · Bulk import

**Goal.** Create, or **update in bulk**, many nodes from a spreadsheet.
**Permissions.** Operator (Zabbix: administrator). **Prerequisites.** The credentials you will use already created, referenced by
**name** ([04 · Credentials](04-credenciales.md)).

## The wizard

**Inventory → Import** (or **Import nodes** on the Nodes list). There are four steps, marked at the top: **1. Import**, **2.
Discover**, **3. Choose what to monitor** and **4. Verify samples**. In step 1 you choose between **Import new nodes** and **Update
existing nodes**.

![Import nodes](../../capturas/demo-presentacion/importar-en.png)
*Figure 1. Step 1, with the template's column table.*

## Procedure: import new nodes

1. Upload a **CSV or Excel** file, or **paste a list** in the box. **Download template** gives a CSV with only the header of the
   columns the system recognizes (comma, semicolon or tab; UTF-8; up to 5,000 rows). With an Excel file, columns are mapped in the
   next step and the file is not stored. Import from **Zabbix** (JSON file or API; administrators only) is also available.
2. Set what applies to rows that do not carry it: default role, SNMP and SSH/Telnet credentials (primary and backup), CLI access and
   monitoring policy. Options: "only create the nodes, without launching discovery" (not recommended) and "overwrite the
   coordinates of sites that already have them".
3. **Preview**: says which rows are imported and which are not, and why, and lets you fix the site before confirming.
4. **Confirm.** Progress, results and the **batch review** screens follow: what was found, what is missing and what to monitor. There
   you choose what to activate by capability and, at the end, **verify the samples**.

**Discovery is always the full one**, just like adding a node by hand: import only speeds up data entry.

## The template

Only **`ip_gestion`** (management IP) and **`sitio`** (site) are required when importing new nodes. The columns are described in
[IMPORTACION.md](../../IMPORTACION.md) (in Spanish); the main ones:

| Column | What it is |
|---|---|
| `ip_gestion` | IP used to monitor the node. It is the key and cannot be repeated |
| `sitio` | Site mnemonic; created if it does not exist |
| `nodo`, `tipo_nodo`, `rol`, `vendor`, `modelo` | Name, type (ATN, ACSR, R6K, PE, OTRO), role and verifiable hints |
| `credencial_snmp_primaria` / `_respaldo` | **Name** of an already saved SNMP credential |
| `credencial_cli_primaria` / `_respaldo`, `protocolo` | CLI credential name and method (ssh, telnet or ninguno) |
| `categorias_monitoreo` | Categories to monitor (separated by «;»); it does not trim discovery |
| `latitud`, `longitud`, `nombre_sitio`, `tipo_sitio`, `region`, `comuna`, `direccion_sitio` | Site data, if the site is new |
| `servidor_consola`, `puerto_linea`, `protocolo_consola`, `credencial_safe` | The node's SAFE console |

**A file never carries keys or communities**: a column that looks like it contains them is rejected. Column names stay in Spanish.

## Update existing nodes

**Update existing nodes** fixes in bulk the fields you choose (name, IP, site, role, type, credentials by name, access, hints, site
data), with a **preview for every change**, and preserves the node's identity. By default it **saves without rediscovering**; an
explicit option re-identifies the node if the IP or primary SNMP credential changed.

## When the vendor lacks the item: OID items

The preview shows a table of what is requested (CPU, RAM, interfaces, optics, OSPF, BGP, LLDP…) against the batch's vendors: "yes",
"NO", "by CLI" or "?" (no profile: it will be known when discovery ends). What is missing is covered with an **OID item**: name,
numeric OID, type, unit and interval, with **Test reading** (a read-only SNMP GET against one node of the batch). It applies only to
nodes whose catalog lacks that category; afterwards it is just another catalog item.

## Bulk credential assignment

**Inventory → Credentials → Assign to nodes** assigns a credential to many nodes: selection by page or by full filter, per-node
review, confirmation with revalidation and retry of the failed ones.

## Expected result

The nodes appear in **Inventory → Nodes**, discovered or queued for discovery, and the batch review shows coverage.

![Resulting list](../../capturas/demo-presentacion/nodos-en.png)
*Figure 2. The node list after the import.*

> **Validation.** Import was tested with synthetic spreadsheets of up to 10,000 rows in the lab. Testing with 100 real production
> devices is pending.

## Common errors

| Symptom | What to check |
|---|---|
| Rows are not imported | The preview says why: missing `sitio`, repeated or invalid IP, nonexistent credential |
| "A column seems to contain keys" | Credentials go by name, never by value |
| Excel does not recognize my columns | Map them by hand in the next step or download the template |
| Site coordinates did not change | Check "overwrite coordinates" (it only changes sites that already had them) |

## Links

- Previous: [07 · Monitoring](07-monitoreo.md) · Next: [09 · Charts](09-graficos.md) · Columns: [IMPORTACION.md](../../IMPORTACION.md)
