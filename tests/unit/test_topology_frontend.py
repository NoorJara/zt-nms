"""No JS runtime is available here, so check the wiring of topology.js statically: every element id
it looks up exists in the page, and only server-rendered detail is inserted as HTML."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "ztnms"
JS = (ROOT / "web" / "static" / "js" / "topology.js").read_text()
PAGE = (ROOT / "modules" / "topology" / "templates" / "_map.html").read_text()
ASSETS = (ROOT / "modules" / "topology" / "templates" / "_assets.html").read_text()
ROUTES = (ROOT / "modules" / "topology" / "routes.py").read_text()


def test_every_element_id_used_by_the_script_exists_in_the_page() -> None:
    ids = set(re.findall(r'getElementById\("([^"]+)"\)', JS))
    assert {"topo-filters", "detail", "topo-status", "cy", "topo-empty"} <= ids
    for i in ids:
        assert f'id="{i}"' in PAGE, i


def test_form_fields_used_by_the_script_exist() -> None:
    for name in re.findall(r"form\.elements\.(\w+)", JS):
        assert f'name="{name}"' in PAGE, name


def test_urls_called_by_the_script_are_routes() -> None:
    assert "/api/v1/topology/graph" in JS
    assert '@api.get("/graph")' in ROUTES
    assert "/m/topology/panel/node/" in JS
    assert '@pages.get("/panel/node/{node_id}")' in ROUTES
    assert "/m/topology/panel/link/" in JS
    assert '@pages.get("/panel/link/{neighbour_id}")' in ROUTES


def test_html_insertion_is_limited_to_the_server_detail_fragment() -> None:
    sinks = re.findall(r"\b\w+\.(?:inner|outer)HTML\s*=[^;]*;", JS)
    assert sinks == ["detail.innerHTML = html;"]
    ajax = JS[JS.index("function ajax(") : JS.index("function wireControls(")]
    assert 'fetch(url, { redirect: "error" })' in ajax
    assert "return response.text();" in ajax
    assert "if (version !== detailVersion) { return; }" in ajax
    assert "detail.innerHTML = html;" in ajax
    assert re.findall(r'ajax\("([^"]+)"', JS) == [
        "/m/topology/panel/node/",
        "/m/topology/panel/descriptor/",
        "/m/topology/panel/link/",
    ]
    assert "insertAdjacentHTML" not in JS
    assert "document.write" not in JS


def test_the_page_loads_only_local_files() -> None:
    srcs = re.findall(r'src="([^"]+)"', ASSETS)
    assert srcs
    assert all(s.startswith("/static/") for s in srcs)
