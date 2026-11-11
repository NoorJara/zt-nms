# Vendored frontend assets

Served from the image; the web UI never loads anything from the internet.

| File | Package | Version | License | sha256 |
|---|---|---|---|---|
| `htmx-2.0.11.min.js` | `htmx.org` (npm, `dist/htmx.min.js`) | 2.0.11 | 0BSD | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |

`tests/unit/test_web_static.py` verifies these hashes. To update: download the npm tarball, compare
with the CDN copy, update this table and the test.
Alpine.js and Cytoscape.js are added in the milestone that first needs them.
