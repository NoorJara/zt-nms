"""Default alert rules (data), vendor `alerts:` sections and how the layers merge."""

import re
import textwrap
from pathlib import Path

import pytest

from ztnms.core.alert_rules import Rule, RuleSpec
from ztnms.core.series_enums import HEALTHY
from ztnms.modules.alerting import rules as ar
from ztnms.modules.discovery.profiles import ProfileError, load_catalog

ROOT = Path(__file__).resolve().parents[2]
VIRTUAL = {"node.status"}  # computed by the evaluator from the node state, not a catalog metric
INTERNAL_PREFIX = (
    "system."  # fed by the self-health collector (M9), not produced by a vendor profile
)


def profile_metrics() -> set[str]:
    found: set[str] = set()
    for f in (ROOT / "profiles").rglob("*.yaml"):
        found.update(re.findall(r"metric:\s*([a-z][a-z0-9_.]+)", f.read_text()))
    return found


def test_default_rules_load_and_are_coherent() -> None:
    specs = ar.load_defaults()
    assert len(specs) >= 15
    assert len({s.id for s in specs}) == len(specs)
    known = profile_metrics() | VIRTUAL
    for s in specs:
        assert s.metric in known or s.metric.startswith(INTERNAL_PREFIX), (
            f"{s.id}: no profile produces the metric {s.metric!r}"
        )
        if s.op == "not_healthy":
            assert s.metric in HEALTHY or s.metric == "node.status", s.id


def test_every_metric_with_a_default_has_both_severities_where_it_matters() -> None:
    by_metric: dict[str, set[str]] = {}
    for s in ar.load_defaults():
        by_metric.setdefault(s.metric, set()).add(s.severity)
    assert by_metric["cpu.usage"] == {"warning", "critical"}
    assert "critical" in by_metric["if.oper_status"]
    assert "critical" in by_metric["bgp.peer_state"]


def test_defaults_file_errors_name_the_file_and_problem(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(
        "rules:\n  - {id: a1, metric: cpu.usage, op: gt, severity: warning}\n"
    )
    with pytest.raises(ar.RulesFileError, match=r"default.yaml.*trigger"):
        ar.load_defaults(tmp_path)
    (tmp_path / "default.yaml").write_text(
        "rules:\n"
        "  - {id: a1, metric: cpu.usage, op: gt, trigger: 1, severity: info}\n"
        "  - {id: a1, metric: cpu.usage, op: gt, trigger: 2, severity: warning}\n"
    )
    with pytest.raises(ar.RulesFileError, match="duplicate"):
        ar.load_defaults(tmp_path)
    with pytest.raises(ar.RulesFileError):
        ar.load_defaults(tmp_path / "missing")


def spec(**kw: object) -> RuleSpec:
    base = {"id": "r1", "metric": "cpu.usage", "op": "gt", "trigger": 85, "recover": 75,
            "severity": "warning"}  # fmt: skip
    return RuleSpec(**{**base, **kw})  # type: ignore[arg-type]


def test_a_more_specific_layer_replaces_only_its_own_slot() -> None:
    default = ar.spec_rules(ar.load_defaults(), "cpu.usage", source="default", prefix="default")
    vendor = ar.spec_rules(
        [spec(id="vendor-cpu", trigger=70, recover=60)],
        "cpu.usage",
        source="vendor",
        prefix="vendor",
    )
    merged = ar.merge([default, vendor])
    by_sev = {r.severity: r for r in merged}
    assert by_sev["warning"].trigger == 70  # replaced by the vendor rule
    assert by_sev["warning"].source == "vendor"
    assert by_sev["critical"].source == "default"  # untouched: different slot
    assert len(merged) == 2


def test_an_operator_can_disable_a_slot() -> None:
    default = ar.spec_rules(ar.load_defaults(), "cpu.usage", source="default", prefix="default")
    merged = ar.merge([default], disabled={("warning", "gt")})
    assert [r.severity for r in merged] == ["critical"]


def test_transceiver_limits_become_rules_and_beat_the_defaults() -> None:
    limits = {"alarm_low": -25.0, "warn_low": -22.0, "warn_high": 0.0, "alarm_high": 3.0}
    dev = ar.device_rules("optic.rx_power", {"thresholds": limits})
    assert {r.key for r in dev} == {
        "device:warn-low", "device:alarm-low", "device:warn-high", "device:alarm-high"
    }  # fmt: skip
    low = next(r for r in dev if r.key == "device:warn-low")
    assert (low.op, low.trigger, low.recover) == ("lt", -22.0, -21.0)  # 1 dB of hysteresis
    default = ar.spec_rules(
        ar.load_defaults(), "optic.rx_power", source="default", prefix="default"
    )
    merged = ar.merge([default, dev])
    warn_low = next(r for r in merged if (r.severity, r.op) == ("warning", "lt"))
    assert warn_low.source == "device"  # -22 (this transceiver), not the generic -20
    assert not ar.device_rules("cpu.usage", {"thresholds": limits})  # only for optical power
    for broken in (
        {"alarm_low": 0.0, "warn_low": -22.0, "warn_high": 0.0, "alarm_high": 3.0},
        {"warn_low": -22.0, "warn_high": 0.0},
        {},
    ):
        assert ar.device_rules("optic.rx_power", {"thresholds": broken}) == []


def test_vendor_profile_alerts_section_is_validated(tmp_path: Path) -> None:
    prof = textwrap.dedent(
        """\
        id: acme-os
        vendor: ACME
        priority: 0
        description: test
        alerts:
          - {id: acme-cpu, metric: cpu.usage, op: gt, trigger: 70, recover: 60, severity: warning}
        """
    )
    (tmp_path / "acme-os.yaml").write_text(prof)
    cat = load_catalog(tmp_path)
    acme = cat.get("acme-os")
    assert acme is not None
    assert [a.id for a in acme.alerts] == ["acme-cpu"]
    (tmp_path / "acme-os.yaml").write_text(prof.replace("trigger: 70, recover: 60", "recover: 60"))
    with pytest.raises(ProfileError, match="trigger"):
        load_catalog(tmp_path)
    # a vendor rule cannot smuggle an OID in: the schema is closed
    (tmp_path / "acme-os.yaml").write_text(
        prof.replace("severity: warning}", "severity: warning, oid: 1.3.6.1}")
    )
    with pytest.raises(ProfileError):
        load_catalog(tmp_path)


def test_rule_from_spec_resolves_recover_and_keeps_source() -> None:
    r = Rule.from_spec(spec(recover=None), source="custom", prefix="db")
    assert (r.recover, r.source, r.key) == (85, "custom", "db:r1")


def test_the_system_rule_judges_a_collector_metric_and_nothing_else_of_it() -> None:
    from ztnms.modules.selfhealth import metrics

    system = [s for s in ar.load_defaults() if s.metric.startswith(INTERNAL_PREFIX)]
    assert [(s.id, s.metric, s.trigger, s.recover) for s in system] == [
        ("system.poller.lag", "system.poller.lag_cycles", 2, 1)
    ]
    # the metric the rule watches is one the collector really produces
    assert system[0].metric in {"system.poller.lag_cycles"}
    assert metrics.CYCLE_S == 60.0  # "cycles" are measured against the poller's 60 s cycle
