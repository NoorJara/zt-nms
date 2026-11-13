# Vendored frontend assets

Served from the image; the web UI never loads anything from the internet.

| File | Package | Version | License | sha256 |
|---|---|---|---|---|
| `htmx-2.0.11.min.js` | `htmx.org` (npm, `dist/htmx.min.js`) | 2.0.11 | 0BSD | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |
| `cytoscape-3.30.2.min.js` | `cytoscape` (npm, `dist/cytoscape.min.js`, served by jsDelivr from the npm package) | 3.30.2 | MIT | `83e8c54a6bec655bfd81df07df605649c268af69aeca67a5ea2da54ea42dac81` |

`tests/unit/test_web_static.py` verifies these hashes. To update: download the npm tarball, compare
with the CDN copy, update this table and the test.
Cytoscape.js arrived with M5b (topology graph, force-directed layout `cose` is part of the core library: no extension needed).
Alpine.js is added in the milestone that first needs it.
