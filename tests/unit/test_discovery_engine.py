"""Discovery engine pieces: templates, conditions, index decoding, sensor scaling, spec checks."""

import pytest

from ztnms.modules.discovery.engine import Reading, _scaled, check, index_text, render, with_index
from ztnms.modules.discovery.spec import Condition, SpecError, TableSpec, parse_tables


def test_templates_with_fallbacks_index_parts_and_lookups() -> None:
    row = {"name": "", "descr": "GE0/0/1"}
    lookups = {"lldp_port": {"7": "GigabitEthernet0/0/7"}, "entity": {"16908300": "GE0/2/0"}}
    assert render("{name|descr}", row, "3", lookups) == "GE0/0/1"
    assert render("{@lldp_port:1} > {sys}", {"sys": "pe1"}, "0.7.1", lookups) == (
        "GigabitEthernet0/0/7 > pe1"
    )
    assert render("{@entity|_index}", {}, "16908300", lookups) == "GE0/2/0"
    assert render("{@entity|_index}", {}, "99", lookups) == "99"
    assert render("cpu {_index.1}", {}, "3.0", lookups) == "cpu 0"
    assert render("{_index_str}", {}, "4.118.114.102.49", lookups) == "vrf1"


def test_index_text_only_decodes_printable_strings() -> None:
    assert index_text("4.118.114.102.49") == "vrf1"
    assert index_text("3.1.2.3") == "3.1.2.3"


@pytest.mark.parametrize(
    ("cond", "row", "expected"),
    [
        ({"column": "oper", "op": "eq", "value": 1}, {"oper": 1}, True),
        ({"column": "oper", "op": "eq", "value": 1}, {"oper": "1"}, True),
        ({"column": "tx", "op": "ne", "value": -1}, {"tx": -1}, False),
        ({"column": "type", "op": "in", "value": [6, 117]}, {"type": 117}, True),
        ({"column": "type", "op": "not_in", "value": [24]}, {"type": 24}, False),
        ({"column": "cpu", "op": "gt", "value": 0}, {"cpu": "abc"}, False),
        ({"column": "cpu", "op": "gt", "value": 0}, {}, False),
        ({"column": "x", "op": "absent"}, {"x": ""}, True),
        ({"column": "d", "op": "regex", "value": "^gi"}, {"d": "GigabitEthernet"}, True),
        ({"column": "_index.0", "op": "eq", "value": 3}, with_index({}, "3.0"), True),
    ],
)
def test_conditions(cond: dict[str, object], row: dict[str, object], expected: bool) -> None:
    assert check(Condition.model_validate(cond), row) is expected  # type: ignore[arg-type]


def test_entity_sensor_scaling() -> None:
    reading = Reading.model_validate(
        {
            "metric": "x.y",
            "column": "value",
            "type": "gauge",
            "category": "base",
            "scale_from": ["scale", "precision"],
        }
    )
    # milli (8) with precision 1: 2345 -> 0.2345 ; units (9) precision 0: 45 -> 45
    assert _scaled(2345, reading, {"scale": 8, "precision": 1}) == 0.2345
    assert _scaled(45, reading, {"scale": 9, "precision": 0}) == 45.0
    dbm = Reading.model_validate(
        {
            "metric": "o.rx",
            "column": "rx",
            "type": "gauge",
            "category": "optics",
            "scale": 0.01,
            "invalid": [2147483647],
        }
    )
    assert _scaled(-520, dbm, {}) == -5.2
    assert _scaled(2147483647, dbm, {}) is None


def test_spec_rejects_unknown_columns_and_bad_oids() -> None:
    base = {
        "id": "tt",
        "part": "base",
        "label": "x",
        "entry": "1.3.6.1.2.1.2.2.1",
        "columns": {"a": 1},
    }
    with pytest.raises(SpecError, match="unknown column"):
        parse_tables([{**base, "key": "{nope}", "publish": "xx"}], "test")
    with pytest.raises(SpecError, match="numeric OID"):
        parse_tables([{**base, "entry": "ifTable", "publish": "xx"}], "test")
    with pytest.raises(SpecError, match="needs readings"):
        parse_tables([base], "test")
    ok = parse_tables([{**base, "publish": "xx"}], "test")
    assert isinstance(ok[0], TableSpec)
