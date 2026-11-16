"""The closed vocabulary of options (core/expected.py) and how a rule uses it."""

from types import SimpleNamespace

from ztnms.core import expected, monpolicy
from ztnms.modules.discovery import capabilities
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
from ztnms.modules.discovery.spec import load_base


def _item(metric: str, rec: bool = False) -> SimpleNamespace:
    return SimpleNamespace(metric_key=metric, recommended=rec, attrs={})


def test_every_category_exists_and_every_cited_metric_is_in_some_profile() -> None:
    from ztnms.core.policy import Category

    assert set(expected.EXPECTED) <= {c.value for c in Category}
    catalog, base = load_catalog(default_profiles_dir()), load_base(default_profiles_dir())
    known = {m for _c, m in capabilities._readings(base)}
    for p in catalog.profiles:
        known |= {m for _c, m in capabilities._readings(list(p.discover))}
    known.add("sys.uptime")  # read with every poll
    missing = {m for caps in expected.EXPECTED.values() for c in caps for m in c.metrics} - known
    assert not missing, f"metrics no profile produces: {sorted(missing)}"


def test_the_approved_base_list() -> None:
    labels = [c.label for c in expected.of("base")]
    assert labels == [
        "CPU", "RAM", "Temperatura", "Voltaje", "Velocidad de ventiladores", "Uptime",
    ]  # fmt: skip
    assert expected.default_picks("base") == ["cpu", "ram", "uptime"]
    assert expected.capability_of("base", "sensor.power") is None  # «otros de esta categoría»
    assert expected.capability_of("environment", "env.hw_fan_state") == "ventilador_estado"


def test_a_rule_with_options_matches_only_those_and_optionally_the_others() -> None:
    rule = monpolicy.RuleView("base", monpolicy.parse_match({"only": ["cpu"]}), None)
    assert monpolicy._item_matches(rule, _item("cpu.usage"), None, None)  # type: ignore[arg-type]
    assert not monpolicy._item_matches(rule, _item("mem.used", True), None, None)  # type: ignore[arg-type]
    assert not monpolicy._item_matches(rule, _item("sensor.power", True), None, None)  # type: ignore[arg-type]
    with_others = monpolicy.RuleView(
        "base", monpolicy.parse_match({"only": ["cpu"], "select": "all"}), None
    )
    assert monpolicy._item_matches(with_others, _item("sensor.power"), None, None)  # type: ignore[arg-type]
    assert not monpolicy._item_matches(with_others, _item("mem.used"), None, None)  # type: ignore[arg-type]
    legacy = monpolicy.RuleView("base", monpolicy.parse_match({}), None)  # no options: ★ decide
    assert monpolicy._item_matches(legacy, _item("mem.used", True), None, None)  # type: ignore[arg-type]
    assert not monpolicy._item_matches(legacy, _item("mem.used", False), None, None)  # type: ignore[arg-type]


def test_form_with_the_options_table_means_none_when_nothing_is_ticked() -> None:
    rules = monpolicy.rules_from_form({"use_base": "1", "picks_base": "1"})
    assert rules[0]["match"]["only"] == []
    rules = monpolicy.rules_from_form(
        {"use_base": "1", "picks_base": "1", "pick_base_cpu": "1", "pick_base_ram": "1"}
    )
    assert rules[0]["match"]["only"] == ["cpu", "ram"]
    legacy = monpolicy.rules_from_form({"use_base": "1"})  # an older form: no options table
    assert "only" not in legacy[0]["match"]


def test_node_states_say_what_was_found_and_what_is_missing() -> None:
    rows = [
        ("base", "cpu.usage", "%", {"value_at_discovery": 23}, None),
        ("base", "sensor.temperature", "C", {"value_at_discovery": 40}, 41.0),
        ("base", "sensor.temperature", "C", {"value_at_discovery": 38}, None),
    ]
    st = capabilities.node_states(rows)
    assert st[("base", "cpu")].state == "found"
    assert "ahora 23 %" in st[("base", "cpu")].text
    assert "2 ítem(s)" in st[("base", "temperatura")].text
    assert st[("base", "voltaje")].state == "missing"
    assert st[("lldp", "lldp")].state == "cli"
