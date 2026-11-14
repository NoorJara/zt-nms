"""POP map (M12 follow-up): fallback coordinates from an external source never replace an
operator's own, are tolerant of what the graph holds, and the CSP lets tiles load only from the
configured host."""

import pytest

from ztnms.core import pops
from ztnms.core.models import Site
from ztnms.modules.datasources import queries as q
from ztnms.web.app import content_security_policy, tile_origin


def site(lat: float | None = None, lon: float | None = None, **attrs: object) -> Site:
    s = Site(name="x", attrs=dict(attrs))
    s.lat, s.lon = lat, lon
    return s


def test_empty_coordinates_take_the_external_ones_and_say_where_from() -> None:
    s = site()
    assert pops.inherit_coords(s, -33.45, -70.66, "grafo") == "set"
    assert (s.lat, s.lon) == (-33.45, -70.66)
    assert s.attrs[pops.COORDS_SOURCE_KEY] == "datasource:grafo"
    assert pops.coords_are_inherited(s)


def test_an_operators_coordinates_are_never_replaced() -> None:
    s = site(-30.0, -71.0)  # typed by hand: no marker
    assert pops.inherit_coords(s, -33.45, -70.66, "grafo") == "manual"
    assert (s.lat, s.lon) == (-30.0, -71.0)
    assert not pops.coords_are_inherited(s)


def test_inherited_coordinates_follow_the_source_and_nothing_else_changes() -> None:
    s = site()
    pops.inherit_coords(s, -33.45, -70.66, "grafo")
    assert pops.inherit_coords(s, -33.45, -70.66, "grafo") == "same"
    assert pops.inherit_coords(s, -33.50, -70.70, "grafo") == "updated"
    assert (s.lat, s.lon) == (-33.50, -70.70)
    assert pops.inherit_coords(s, None, None, "grafo") == "none"  # the source lost them: kept
    assert (s.lat, s.lon) == (-33.50, -70.70)


@pytest.mark.parametrize(
    ("lat", "lon"), [(None, -70.0), (-33.0, None), (95.0, -70.0), (-33.0, 200.0)]
)
def test_unusable_coordinates_are_not_copied(lat: float | None, lon: float | None) -> None:
    s = site()
    assert pops.inherit_coords(s, lat, lon, "grafo") == "none"
    assert s.lat is None
    assert not s.attrs


async def test_typing_other_coordinates_makes_them_the_operators() -> None:
    class Db:
        async def flush(self) -> None: ...

    s = site()
    pops.inherit_coords(s, -33.45, -70.66, "grafo")
    await pops.apply_fields(Db(), s, lat=-33.45, lon=-70.66)  # type: ignore[arg-type]
    assert pops.coords_are_inherited(s)  # saved unchanged: still inherited
    await pops.apply_fields(Db(), s, comuna="Santiago")  # type: ignore[arg-type]
    assert pops.coords_are_inherited(s)
    await pops.apply_fields(Db(), s, lat=-33.0, lon=-70.0)  # type: ignore[arg-type]
    assert not pops.coords_are_inherited(s)  # changed by hand: theirs from now on
    assert pops.inherit_coords(s, -10.0, -60.0, "grafo") == "manual"


def test_the_graph_may_hold_coordinates_in_odd_shapes() -> None:
    assert q.usable_coords(-33.45, -70.66) == (-33.45, -70.66)
    assert q.usable_coords("-33,45", "-70,66") == (-33.45, -70.66)  # text with a decimal comma
    assert q.usable_coords(None, -70.0) == (None, None)
    assert q.usable_coords("abc", "def") == (None, None)
    assert q.usable_coords(0, 0) == (None, None)  # (0, 0) is a missing value in disguise
    assert q.usable_coords(120.0, -70.0) == (None, None)
    assert q.usable_coords(float("nan"), 1.0) == (None, None)
    assert q.usable_coords(True, False) == (None, None)


def test_the_csp_allows_tile_images_only_from_the_configured_host() -> None:
    default = content_security_policy("https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    assert "img-src 'self' data: https://tile.openstreetmap.org;" in default
    assert "script-src 'self';" in default  # nothing else opens up
    assert "style-src 'self';" in default
    none = content_security_policy("")
    assert "img-src 'self' data:;" in none
    assert "http" not in none.split("img-src")[1].split(";")[0]
    assert (
        tile_origin("https://{s}.tile.example.org/{z}/{x}/{y}.png") == "https://*.tile.example.org"
    )
    assert tile_origin("javascript:alert(1)") is None
    assert tile_origin("ftp://x/{z}") is None
    assert tile_origin("   ") is None


# --- the topology the map draws ------------------------------------------------------------------

from ztnms.modules.datasources.schema import Schema  # noqa: E402


def _row(a: str | None, b: str | None, **props: object) -> dict[str, object]:
    return {"a": a, "b": b, "rel": "TOPOLOGY_LINK", "props": props, "ha": f"h-{a}", "hb": f"h-{b}"}


def test_links_are_grouped_per_pair_of_places_and_technology() -> None:
    s = Schema.from_map(None)
    raw = [
        _row("ZL010", "ZL011", techs=["MMOO"], link_types=["RADIO"], source_ports=["C2"],
             target_ports=["C1"], line_count=1),
        _row("ZL010", "ZL011", techs=["MMOO_BE"], link_types=["RADIO"]),  # the other band
        _row("ZL011", "ZL010", techs=["MMOO"], link_types=["RADIO"], source_ports=["C9"]),
        _row("ZL001", "ZL004", techs=["FO"], link_types=["SERVICE_VLAN"]),  # logical
        _row("ZL001", "ZL001", techs=["FO"], link_types=["FO"]),  # inside one place: not drawable
        _row("ZL001", None, techs=["FO"], link_types=["FO"]),  # an end without a place
    ]  # fmt: skip
    out = q.aggregate_site_links(raw, s)
    keys = [(g["a"], g["b"], g["kind"], tuple(g["techs"]), g["count"]) for g in out]
    assert keys == [
        ("ZL001", "ZL004", "logical", ("FO",), 1),
        ("ZL010", "ZL011", "physical", ("MMOO",), 2),  # both directions of the same medium
        ("ZL010", "ZL011", "physical", ("MMOO_BE",), 1),  # the dual band stays a second link
    ]
    mw = out[1]["links"]
    assert (mw[0]["from"], mw[0]["to"]) == ("h-ZL010", "h-ZL011")
    assert (mw[0]["ports_from"], mw[0]["ports_to"]) == (["C2"], ["C1"])
    # a reversed row is turned around: "from" is always the end at the first place (ZL010), and its
    # ports stay on the side they belong to (C9 was the source port at ZL011)
    assert (mw[1]["from"], mw[1]["to"]) == ("h-ZL010", "h-ZL011")
    assert (mw[1]["ports_from"], mw[1]["ports_to"]) == ([], ["C9"])


def test_a_direct_radio_relation_is_a_radio_link_with_the_hosts_technology() -> None:
    s = Schema.from_map(None)
    row = {"a": "ZL012", "b": "ZL013", "rel": "RadioLink", "props": {}, "ha": "a", "hb": "b",
           "tech": "MMOO"}  # fmt: skip
    (g,) = q.aggregate_site_links([row], s)
    assert (g["kind"], g["techs"], g["link_types"]) == ("physical", ["MMOO"], ["RADIO"])
