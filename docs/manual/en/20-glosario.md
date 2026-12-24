# 20 · Glossary

| Term | Meaning in zt-nms |
|---|---|
| **Alert** | Open condition on a node or interface, from a metric rule or a trap. It closes with evidence |
| **Audit** | Append-only record of who did what and when |
| **Catalog** | What a device really exposes after discovery, by category |
| **CLI (read-only)** | `display`/`show` commands from a list allowed by the profile, with no free text or configuration mode |
| **SAFE console** | Access through the serial port, via a console server, to read a device whose management does not answer |
| **Discovery** | Identify the device and read what it exposes (SNMP and CLI) |
| **DDM** | Digital diagnostics of optics (power levels, temperature) |
| **Event** | Record of something that happened (creation, state change, discovery). It is not the audit |
| **External graph** | Transport data source (Neo4j) read in read-only mode |
| **OID item** | Operator-defined metric with its OID, when no profile covers it |
| **LLDP** | Neighbor protocol; zt-nms reads it only over the CLI |
| **MIB** | Description of a vendor's SNMP objects; used to name and explain |
| **Mnemonic** | Short code of a site (for example ZZ902) |
| **Node** | Network device that zt-nms monitors |
| **OID** | Numeric identifier of an SNMP object |
| **Profile** | Description of *how to understand* a device family; it is not a metrics template |
| **Poller** | Service that collects what was activated |
| **Policy** | Says *how and when* to collect and what to activate from the catalog; never lists OIDs |
| **RAG** | Search in loaded guides that the assistant cites |
| **Acknowledge** | Note that an alert was seen; it does not close it |
| **Role** | Function of the node (PE, P, aggregation, access, transport, other) |
| **Site (POP)** | Place where devices are; every node belongs to one |
| **SNMP v2c / v3** | Query protocol; v2c with community, v3 with user and keys |
| **Trap** | Notice a device sends over SNMP; v2c is received |
| **`zt-trapd`** | Service that receives traps |
| **`ZTNMS_*`** | Server configuration variables, in the `.env` |

## Links

- Previous: [19 · Practical cases](19-casos.md) · Index: [Manual](index.md)
