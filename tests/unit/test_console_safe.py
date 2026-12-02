"""SAFE console (ADR-094): what needs no infrastructure — identity of a line, the profile's
``live`` key and the question that triggers it."""

import pytest
from pydantic import ValidationError

from ztnms.core.cli_spec import AllowedCommand, CliRefusedError, CliSpec, ValueSpec
from ztnms.core.console import ConsoleError, normalize_host, parse_port
from ztnms.core.models import Node
from ztnms.modules.ai import live
from ztnms.modules.cli.console import expected_names, identity_check
from ztnms.modules.cli.errors import ConsoleIdentityError
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog

CATALOG = load_catalog(default_profiles_dir())


def _node(sys_name: str | None = None, display: str | None = None) -> Node:
    return Node(sys_name=sys_name, display_name=display)


@pytest.mark.parametrize(
    "prompt",
    ["<C1-24-XXX>", "\n\nC1-24-XXX#", "RP/0/RP0/CPU0:C1-24-XXX#", "\r\nlogin ok\r\n<C1-24-XXX>"],
)
def test_the_prompt_must_carry_the_node_name(prompt: str) -> None:
    identity_check(expected_names(_node("C1-24-XXX")))(prompt)


@pytest.mark.parametrize(
    "prompt", ["<C2-07-YYY>", "C1-24-XXX-2#", "xC1-24-XXX#", "<C1-24>", "", "Username:"]
)
def test_another_device_or_a_look_alike_is_refused(prompt: str) -> None:
    with pytest.raises(ConsoleIdentityError) as err:
        identity_check(expected_names(_node("C1-24-XXX")))(prompt)
    assert "no responde el equipo esperado" in str(err.value)


def test_a_node_without_a_name_cannot_prove_a_line() -> None:
    with pytest.raises(ConsoleIdentityError, match="nombre esperado"):
        identity_check(expected_names(_node()))("<anything>")
    assert expected_names(_node("ab")) == set()  # too short to prove anything


def test_the_inventory_name_comes_before_the_sysname_and_both_match_exactly() -> None:
    """ADR-102: the node's name in the inventory, else the discovered sysName; never a shortened
    or longer form."""
    names = expected_names(_node("c1-24-xxx.example.net", "C1-24-XXX"))
    assert names == {"C1-24-XXX"}
    identity_check(names)("<C1-24-XXX>")
    for other in ("c1-24-xxx#", "C1-24-XXX-2#", "<C1-24-XXX/2>", "c1-24-xxx.example.net#"):
        with pytest.raises(ConsoleIdentityError):
            identity_check(names)(other)
    assert expected_names(_node("c1-24-xxx.example.net")) == {"c1-24-xxx.example.net"}
    assert expected_names(_node(None, "C1-24-XXX")) == {"C1-24-XXX"}
    # a defined name that no prompt can show leaves the line pending: no silent fallback
    assert expected_names(_node("C1-24-XXX", "Router del centro")) == set()


def test_the_cpu_key_is_live_only() -> None:
    for pid in ("huawei-vrp", "cisco-iosxe", "cisco-iosxr"):
        spec = CATALOG.get(pid).cli  # type: ignore[union-attr]
        item = spec.allowed["cpu"]
        assert item.resolved_uses == {"live"}
        spec.check_use("cpu", "live")
        for other in ("console", "item", "discovery"):
            with pytest.raises(CliRefusedError):
                spec.check_use("cpu", other)
        assert item.command.startswith(spec.read_verb + " ")


def test_values_are_read_with_the_profile_regex() -> None:
    huawei = CATALOG.get("huawei-vrp").cli.allowed["cpu"].value  # type: ignore[union-attr]
    assert huawei.extract("CPU utilization for five seconds: 14%: one minute: 17%: five") == 17.0
    xe = CATALOG.get("cisco-iosxe").cli.allowed["cpu"].value  # type: ignore[union-attr]
    assert xe.extract("CPU utilization for five seconds: 5%/1%; one minute: 7%; five") == 7.0
    assert xe.extract("nothing here") is None


def test_live_and_value_go_together() -> None:
    base = {
        "read_verb": "show", "prompt_regex": r"\S+#\s*$", "config_prompt_regex": r"\(config\)#",
    }  # fmt: skip
    value = ValueSpec(metric="cpu", label="CPU", regex=r"(?P<value>\d+)%")
    with pytest.raises(ValidationError, match="go together"):
        CliSpec(**base, allowed={"cpu": AllowedCommand(command="show cpu", uses=["live"])})
    with pytest.raises(ValidationError, match="go together"):
        CliSpec(**base, allowed={"cpu": AllowedCommand(command="show cpu", value=value)})
    CliSpec(**base, allowed={"cpu": AllowedCommand(command="show cpu", uses=["live"], value=value)})
    with pytest.raises(ValidationError, match="group named"):
        ValueSpec(metric="cpu", label="CPU", regex=r"(\d+)%")
    with pytest.raises(ValidationError, match="only for the console"):
        CliSpec(
            **base,
            allowed={
                "cpu": AllowedCommand(
                    command="show cpu {x}", params={"x": "interface"}, uses=["live"], value=value
                )
            },
        )


@pytest.mark.parametrize(
    ("question", "metric"),
    [
        ("CPU del nodo C1-24-XXX", "cpu"),
        ("¿cuánto procesador usa C1-24-XXX?", "cpu"),
        ("cpu de C1-24-XXX y sus alarmas", None),  # an alarm question stays with the alarm flow
        ("estado de la interfaz Gi0/0/1 con cpu", None),
        ("¿qué fallas hay?", None),
    ],
)
def test_only_a_plain_question_for_a_value_triggers_it(question: str, metric: str | None) -> None:
    assert live.metric_asked(question) == metric


def test_form_checks() -> None:
    assert normalize_host(" 10.0.0.5 ") == "10.0.0.5"
    assert normalize_host("Console-1.Lab") == "console-1.lab"
    for bad in ("", "a b", "-x", "x;y"):
        with pytest.raises(ConsoleError):
            normalize_host(bad)
    assert parse_port("7001") == 7001
    for bad in ("0", "70000", "abc", ""):
        with pytest.raises(ConsoleError):
            parse_port(bad)


# --- ADR-095: the diagnosis ----------------------------------------------------------------------

from datetime import UTC, datetime  # noqa: E402

from ztnms.core import diagnosis as store  # noqa: E402
from ztnms.modules.cli import diagnosis as dx  # noqa: E402


def _attempt(route: str, outcome: str, detail: str = "") -> dx.Attempt:
    return dx.Attempt(route, outcome, detail, datetime.now(UTC), 0.1, "vía")


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        ("autenticación rechazada con 2 credencial(es): a, b", "auth_rejected"),
        ("no answer within 10 s", "timeout"),
        ("TimeoutError", "timeout"),
        ("no se pudo leer la clave del equipo: TimeoutError", "timeout"),
        ("no se pudo leer la clave del equipo: OSError", "unreachable"),
        ("[Errno 111] Connect call failed", "unreachable"),
        ("algo raro", "error"),
    ],
)
def test_failures_are_told_apart(error: str, kind: str) -> None:
    assert dx.classify_text(error) == kind


def test_the_origin_of_an_alarm_is_what_the_detector_recorded() -> None:
    assert (
        store.trigger_of(Node(mon_detail="SNMP sin respuesta en consultas consecutivas"))[0]
        == "snmp"
    )
    assert store.trigger_of(Node(mon_detail="acceso SNMP rechazado"))[0] == "snmp"
    assert store.trigger_of(Node(mon_detail="ICMP sin respuesta"))[0] == "icmp"
    assert store.trigger_of(Node(mon_detail=None))[0] == "snmp"


def test_a_conclusion_says_the_way_and_when_only_the_console_answered() -> None:
    node = Node(mgmt_ip="198.18.0.1", display_name="C1-24-XXX")
    res = dx.Result(
        attempts=[_attempt("icmp", "timeout"), _attempt("snmp", "timeout"), _attempt("safe", "ok")],
        reached_by="safe",
        via="consola SAFE «srv» · línea 2001 (ssh)",
    )
    state, text = dx.conclude(node, "full", res, datetime(2026, 12, 2, 4, 0, 0, tzinfo=UTC))
    assert state == "operational"
    assert "2026-12-02 04:00:00 UTC" in text
    assert "consola SAFE «srv» · línea 2001 (ssh)" in text
    assert "Solo se comprobó que el equipo respondió por esa vía" in text  # no check came back
    assert "Solo se comprobó el equipo por la consola serie" in text
    assert "ICMP: sin respuesta" in text
    assert "SNMP: sin respuesta" in text


def test_nothing_answering_leaves_the_state_unknown_and_lists_why() -> None:
    node = Node(mgmt_ip="198.18.0.1", display_name="C1-24-XXX")
    res = dx.Result(
        attempts=[
            _attempt("snmp", "timeout"),
            _attempt("safe", "identity_mismatch", "la línea no responde el equipo esperado"),
        ]
    )
    state, text = dx.conclude(node, "full", res, datetime.now(UTC))
    assert state == "unknown"
    assert "Estado actual del nodo: desconocido" in text
    assert "identidad incorrecta" in text
    assert "la línea no responde el equipo esperado" in text


def test_the_goal_of_a_question() -> None:
    assert live.goal_of("Diagnostica C1-24-XXX ahora") == "full"
    assert live.goal_of("CPU actual de C1-24-XXX") == "cpu"
    assert live.goal_of("¿qué fallas hay ahora?") is None
    assert live.goal_of("diagnóstico de las alarmas") is None


def test_a_configured_name_replaces_the_sys_name_exactly() -> None:
    node = _node("device.example.net")
    node.console_expected_name = "device"
    assert expected_names(node) == {"device"}
    identity_check(expected_names(node))("<device>")
    for other in ("<device.example.net>", "<Device>", "<device-2>"):
        with pytest.raises(ConsoleIdentityError):
            identity_check(expected_names(node))(other)
    assert expected_names(_node("unknown")) == set()  # a placeholder is not a name
