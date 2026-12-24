# 12 · Topology, map and data sources

**Goal.** See how devices connect, where they are and what happens if one goes down.
**Permissions.** Read-only to view; administrator for data sources. **Prerequisites.** Discovered nodes with CLI access (LLDP
neighbors are read over the CLI).

## Topology

**Transport → Topology**: graph of the network with **sites as containers** and devices with their type.

- Links are **discovered through LLDP** (read over the CLI). The legend distinguishes **Site membership**, **Observed LLDP**,
  **Inferred** (from interface description, not LLDP) and **Summarized links**.
- There is a search box, zoom and filters; **Compare OSPF routes** is at the top right.
- Choosing a site, node or link shows its evidence below the graph.

![Topology](../../capturas/demo-presentacion/topologia-en.png)
*Figure 1. Network graph with sites and links.*

## Impact of a node

A node's device page shows **Impact if it goes down**: which neighbors are affected, computed over the known active LLDP links. If
the node has no active neighbors, the impact cannot be computed. **There is no impact analysis for a transport link yet** (it waits
for real data).

## Map

**Inventory → Map**: sites on a map, with the fiber, microwave and E-band links that the external graph provides, and the site type
on the edge of the point. The base map is downloaded by the browser (OpenStreetMap tiles); if the administrator left
`ZTNMS_MAP_TILE_URL` empty, only points and links are shown. An operator's coordinates are **not overwritten** on synchronization.

![Site map](../../capturas/demo-presentacion/mapa-en.png)
*Figure 2. Map of sites and links.*

## Site status

A site's status comes from its nodes' (down, warning, up, not monitored) and its open alerts; it shows in the site list and on the map.

## Data sources: an external graph, read-only

**Transport → Data sources** (administrator) connects external systems **read-only**; today, **Neo4j** with the transport graph.
Actions: **Test connection**, **Sync now**, **Edit** and **Add source**. If the source does not answer, the rest of zt-nms keeps
working. What comes from the graph appears on the site and node pages («Transport (external graph)» and «In the external graph»),
and what is imported enters as **unverified**: it never overwrites what was discovered.

![Data sources](../../capturas/demo-presentacion/fuentes-en.png)
*Figure 3. Data sources.*

![The external graph on a site page](../../capturas/demo-presentacion/neo4j-agg-en.png)
*Figure 4. «Transport (external graph)» on a site page.*

> **Validation.** Only tested against a fictitious lab graph. Coverage with the graph and MPLS/OSPF data of a real network is pending.

## Expected result

The graph shows devices grouped by site and their links; the map places sites that have coordinates.

## Common errors

| Symptom | What to check |
|---|---|
| There are no links in the graph | Links come from LLDP over the CLI: the node needs accepted CLI access |
| A site does not appear on the map | It has no coordinates |
| The base map is blank | `ZTNMS_MAP_TILE_URL` is empty, or the browser cannot reach the tiles |
| The external source "does not answer" | **Test connection**; the last stored data is shown in the meantime |

## Links

- Previous: [11 · Traps](11-traps.md) · Next: [13 · Operations tools](13-herramientas-noc.md)
