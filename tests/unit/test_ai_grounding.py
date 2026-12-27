"""The guard of a model's claims against the evidence they cite (pure)."""

from __future__ import annotations

import pytest

from ztnms.modules.ai.grounding import check
from ztnms.modules.ai.model import OBSERVED, PROBABLE, Claim, Evidence


def ev(i: int, text: str) -> Evidence:
    return Evidence(f"E{i}", "t", OBSERVED, text, "src", None, 5)


def claim(text: str, *refs: str) -> Claim:
    return Claim(text, OBSERVED, PROBABLE, refs)


UP = ev(2, "Chequeo de alcanzabilidad: up.")
DOWN = ev(2, "Chequeo de alcanzabilidad: down, 3 fallos consecutivos.")
IFACE = ev(5, "Alerta critical «Interfaz caída — PE-1 GigabitEthernet0/8/3» (active) abierta.")


def test_the_real_error_a_node_down_citing_an_up_check_and_interface_alerts() -> None:
    reason = check(claim("El nodo está caído", "E2", "E5"), [UP, IFACE])
    assert reason is not None
    assert "caído" in reason


def test_a_node_down_is_backed_by_a_down_check() -> None:
    assert check(claim("El nodo PE-1 está caído.", "E2"), [DOWN]) is None


def test_up_needs_an_up_check_and_no_down_check() -> None:
    assert check(claim("El nodo está en estado up.", "E2"), [UP]) is None
    assert check(claim("El nodo está en estado up.", "E2"), [DOWN]) is not None
    assert check(claim("El nodo está en estado up.", "E5"), [IFACE]) is not None  # no check cited


@pytest.mark.parametrize(
    "text",
    [
        "El nodo tiene la interfaz GigabitEthernet0/8/3 caída.",
        "Hay una alerta de interfaz caída en el equipo.",
        "El enlace del nodo está caído.",
    ],
)
def test_a_part_of_the_node_being_down_is_not_the_node(text: str) -> None:
    assert check(claim(text, "E5"), [IFACE]) is None


def test_numbers_must_come_from_the_cited_evidence_or_be_a_count_of_it() -> None:
    sources = [ev(3, "Recolección: 80 ítems activos, 0 con error de lectura.")]
    assert check(claim("Hay 80 ítems activos.", "E3"), sources) is None
    assert check(claim("Hay 85 ítems activos.", "E3"), sources) is not None
    two = [ev(4, "Alerta critical «A»."), ev(5, "Alerta critical «B».")]
    assert check(claim("Hay 2 alertas críticas.", "E4", "E5"), two) is None  # a count of citations
    assert check(claim("Hay 3 alertas críticas.", "E4", "E5"), two) is not None
    # names and addresses are read the same way on both sides
    host = [ev(1, "PE-RAN-LAB1 (172.31.10.110): Huawei ne8000 8.200")]
    assert check(claim("PE-RAN-LAB1 (172.31.10.110) es un ne8000.", "E1"), host) is None


def test_a_severity_needs_evidence_of_that_severity() -> None:
    assert check(claim("Hay una alerta crítica.", "E5"), [IFACE]) is None
    assert check(claim("Hay una advertencia abierta.", "E5"), [IFACE]) is not None


def test_what_the_guard_cannot_check_passes() -> None:
    assert (
        check(claim("Hay recopilación de datos.", "E3"), [ev(3, "Recolección: 80 ítems")]) is None
    )


def test_the_guards_also_read_english_claims() -> None:
    """A model told to answer in English is held to the same rules (the words are known to them)."""
    from ztnms import i18n
    from ztnms.modules.ai import analysis

    ev = [
        Evidence("E1", "t", OBSERVED, "SNMP sin respuesta 2026-12-02 04:50:00 UTC", "poll.failed")
    ]
    claim = Claim("The node is down.", OBSERVED, PROBABLE, ("E1",))
    assert check(claim, ev) is not None  # «down» needs reachability evidence that says so
    said = lambda text: analysis.refusal(text, ev, shows=True)  # noqa: E731
    assert said("You should restart the device.") is not None
    assert said("The outage was caused by a fiber cut.") is not None
    assert said("It is still unreachable now.") is not None  # a statement about the present
    assert said("The poll at 2026-12-02 04:50:00 UTC had no response.") is None
    token = i18n._current.set("en")
    try:
        assert "English" in i18n.model_language_directive()
    finally:
        i18n._current.reset(token)
    assert i18n.model_language_directive() == ""


def test_secrets_in_json_arguments_are_masked_before_they_reach_the_audit() -> None:
    """A9-02: ``"password": "x"`` has a quote between the name and the colon; the text filter
    alone let it through. The arguments are cleaned by key and the text filter also reads JSON."""
    import json

    from ztnms.modules.ai import safety

    args = {
        "password": "DatoPrueba9",
        "community": "LabDemo",
        "nested": {"snmp_community": "x1", "ok": "hola"},
        "lista": [{"token": "abc"}],
        "host": "198.18.0.1",
    }
    by_key = json.dumps(safety.redact_value(args))
    for secret in ("DatoPrueba9", "LabDemo", "x1", "abc"):
        assert secret not in by_key
        assert secret not in safety.redact(
            json.dumps(args)
        )  # the text filter alone also covers JSON
    assert "198.18.0.1" in by_key  # what is not secret stays readable
    assert "hola" in by_key
    assert safety.redact('password=DatoPrueba9 clave="xx yy" snmp_community=abc') == (
        "password=*** clave=*** snmp_community=***"
    )
    assert safety.redact("node=198.18.0.1 monkey 5") == "node=198.18.0.1 monkey 5"
