# Vendored frontend assets

Served from the image. The web UI loads no script, style or font from the internet. The only external request is the OPTIONAL
map tiles of the POP map (`ZTNMS_MAP_TILE_URL`, OpenStreetMap by default; empty = none): they are images, allowed by the CSP only
for that host.

| File | Package | Version | License | sha256 |
|---|---|---|---|---|
| `htmx-2.0.11.min.js` | `htmx.org` (npm, `dist/htmx.min.js`) | 2.0.11 | 0BSD | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |
| `cytoscape-3.30.2.min.js` | `cytoscape` (npm, `dist/cytoscape.min.js`, served by jsDelivr from the npm package) | 3.30.2 | MIT | `83e8c54a6bec655bfd81df07df605649c268af69aeca67a5ea2da54ea42dac81` |
| `leaflet-1.9.4.min.js` | `leaflet` (npm, `dist/leaflet.js`, identical on jsDelivr and unpkg) | 1.9.4 | BSD-2-Clause | `db49d009c841f5ca34a888c96511ae936fd9f5533e90d8b2c4d57596f4e5641a` |
| `leaflet-1.9.4.css` | `leaflet` (npm, `dist/leaflet.css`) | 1.9.4 | BSD-2-Clause | `a7837102824184820dfa198d1ebcd109ff6d0ff9a2672a074b9a1b4d147d04c6` |

`tests/unit/test_web_static.py` verifies these hashes. To update: download the npm tarball, compare
with the CDN copy, update this table and the test.
Cytoscape.js arrived with M5b (topology graph, force-directed layout `cose` is part of the core library: no extension needed).
Alpine.js is added in the milestone that first needs it.

Leaflet arrived with the POP map. Its marker/layer images are NOT vendored: the map draws POPs as circle markers (vector), so
nothing references `images/`.
