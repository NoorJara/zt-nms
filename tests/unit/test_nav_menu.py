"""The top menu in drop-down groups: presentation only (no URL changes, role filtering intact)."""

from ztnms.core.roles import UserRole
from ztnms.web.app import CORE_MENU, NAV_GROUPS, NavItem, nav_menu


def _all_paths(menu: list[dict]) -> list[str]:  # type: ignore[type-arg]
    out: list[str] = []
    for e in menu:
        out += [c["path"] for c in e["children"]] if "children" in e else [e["path"]]
    return out


def _items(role: UserRole) -> list[NavItem]:
    extra = [
        NavItem("Importar", "/m/discovery/bulk", UserRole.OPERATOR),
        NavItem("Alertas", "/m/alerting/", UserRole.VIEWER),
        NavItem("Acerca de", "/m/about/", UserRole.VIEWER),
        NavItem("Nuevo", "/m/newmod/", UserRole.VIEWER),
    ]
    return [i for i in CORE_MENU + extra if role.at_least(i.min_role)]


def test_every_entry_appears_once_and_none_is_lost() -> None:
    items = _items(UserRole.ADMIN)
    paths = _all_paths(nav_menu(items, "/"))
    assert sorted(paths) == sorted(i.path for i in items)  # same entries, no duplicates
    assert "/m/newmod/" in paths  # a module nobody mapped still shows


def test_groups_hide_what_the_role_cannot_see() -> None:
    menu = nav_menu(_items(UserRole.VIEWER), "/")
    labels = [e["label"] for e in menu]
    assert "Operación" in labels  # Documentos is visible to a viewer
    admin = next(e for e in menu if e["label"] == "Operación")
    assert [c["path"] for c in admin["children"]] == ["/documents"]
    assert "/inventory/credentials" not in _all_paths(menu)


def test_the_group_of_the_current_page_is_active_and_the_longest_match_wins() -> None:
    menu = nav_menu(_items(UserRole.ADMIN), "/inventory/pops/map")
    inv = next(e for e in menu if e["label"] == "Inventario")
    assert inv["active"]
    on = [c["label"] for c in inv["children"] if c["active"]]
    assert on == ["Mapa"]  # not «POPs» too
    assert next(e for e in menu if e["label"] == "Sistema")["children"][-1]["path"] == "/m/about/"


def test_group_names_and_paths_are_unique() -> None:
    flat = [p for _n, paths in NAV_GROUPS for p in paths]
    assert len(flat) == len(set(flat))
