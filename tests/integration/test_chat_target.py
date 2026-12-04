# ruff: noqa: F811, PT018 - fixtures imported from the SAFE console tests
"""ADR-104: the chat never runs on one device when the words name another, and «¿se intentó por
consola?» is answered from the stored episode without opening anything."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_console_safe import (  # noqa: F401 - fixtures
    HUAWEI,
    _ctx_args,
    _log,
    _world,
    fac,
)
from tests.integration.test_diagnosis import _console_log
from ztnms.core import diagnosis as store
from ztnms.core.config import Settings
from ztnms.core.models import Alert, Node, NodeDiagnosis
from ztnms.modules.ai import chat, destination
from ztnms.modules.cli import diagnosis as executor

B_NAME = "C3-99-ZZZ"


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Diagnostica ahora", ("full", "")),
        ("Diagnostica C1-24-XXX ahora", ("full", "c1-24-xxx")),
        ("Haz un diagnóstico de este equipo", ("full", "este equipo")),
        ("CPU del nodo C1-24-XXX", ("cpu", "nodo c1-24-xxx")),
        ("¿Cuál es el uso de CPU actual de C1-24-XXX?", ("cpu", "c1-24-xxx")),
        ("¿cuánto procesador usa C1-24-XXX?", ("cpu", "c1-24-xxx")),
        ("Diagnostica A ahora", ("full", "a")),
        ("Diagnostica #2 ahora", ("full", "#2")),
        ("¿Ya se hizo el diagnóstico por consola?", None),
        ("¿Se diagnosticó por consola?", None),
        ("¿Cómo fue el diagnóstico automático?", None),
        ("¿Qué es el diagnóstico automático?", None),
        ("¿Tiene CPU este equipo?", None),
        ("¿Subió la CPU ayer?", None),
        ("CPU de ayer", None),
    ],
)
def test_only_a_whole_request_asks_to_connect(
    question: str, expected: tuple[str, str] | None
) -> None:
    assert destination.parse_request(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "¿Ya se hizo el diagnóstico por consola?",
        "¿Se diagnosticó por consola?",
        "¿Cómo fue el diagnóstico automático?",
        "¿Tiene CPU este equipo?",
        "Diagnostica a fondo y con calma",
    ],
)
async def test_talking_about_a_diagnosis_never_runs_one(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    question: str,
) -> None:
    a, _ = await _two(fac, settings)
    before = (_console_log(), _log("console.log"))
    await _choose(settings, question, node_id=a)
    assert (_console_log(), _log("console.log")) == before


@pytest.mark.parametrize(("name", "also"), [("A", "display_name"), ("shared", "sys_name")])
async def test_a_short_or_shared_name_is_never_taken_as_the_selected_device(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    name: str,
    also: str,
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        if also == "sys_name":  # the selected device answers to the same sysName
            (await db.get(Node, a)).sys_name = name
            (await db.get(Node, b)).sys_name = name
        else:
            (await db.get(Node, b)).display_name = name
        await db.commit()
    choice, _, report = await _choose(settings, f"Diagnostica {name} ahora", node_id=a)
    assert report is None
    assert b in [d["id"] for d in choice.conflict["requested"]]


@pytest.mark.parametrize(
    "question",
    ["¿Se intentó por consola en la alarma #999999?", "¿Se intentó por consola en C3?"],
)
async def test_history_about_another_episode_or_partial_name_is_not_answered(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    question: str,
) -> None:
    a, _ = await _two(fac, settings)
    alert_id = await _alarm(fac, a)
    choice, _, report = await _choose(settings, question, alert_id=alert_id)
    assert report is None
    assert choice.conflict["unknown"]


async def test_an_alarm_follow_up_does_not_swallow_a_new_order(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    a, _ = await _two(fac, settings)
    previous = {"view": "abiertas"}
    choice, _, _ = await _choose_only(
        settings, "Diagnostica este equipo ahora", node_id=a, previous=previous
    )
    assert choice.live == "full"
    assert choice.intent is None


async def test_the_previous_filter_cannot_name_a_device_without_permission(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    a, _ = await _two(fac, settings)
    choice, _, _ = await _choose_only(
        settings, "¿y qué fallas hay?", previous={"node_id": a}, permissions={}
    )
    assert choice.node is None


def test_history_is_a_question_about_the_past_only() -> None:
    assert destination.history_asked("¿Se intentó por consola?")
    assert destination.history_asked("¿Probaron la consola SAFE en esta alarma?")
    assert not destination.history_asked("Diagnostica por consola ahora")
    assert not destination.history_asked("CPU actual por consola")
    assert not destination.history_asked("¿Cuál es el uso de CPU por consola?")


@pytest.fixture(autouse=True)
async def _no_alarms_left(fac: async_sessionmaker[AsyncSession]) -> AsyncIterator[None]:
    """Alarms outlive their node: left open they change the totals other tests count."""

    async def drop() -> None:
        async with fac() as db:
            await db.execute(delete(Alert).where(Alert.dedup_key.like("ct104:%")))
            await db.commit()

    await drop()
    yield
    await drop()


async def _two(fac: async_sessionmaker[AsyncSession], settings: Settings) -> tuple[int, int]:
    async with fac() as db:
        a = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True)
        a.display_name = HUAWEI
        b = await _world(db, settings, B_NAME, 7003, "ssh", trusted=True, ip="198.18.77.2")
        b.display_name = B_NAME
        await db.commit()
        return a.id, b.id


async def _choose_only(
    settings: Settings, question: str, permissions: Any = None, **context: Any
) -> Any:
    from tests.integration.test_console_safe import make_ctx, session

    async with session(settings) as db:
        args = _ctx_args()
        if permissions is not None:
            args["permissions"] = permissions
        ctx = await make_ctx(db, settings, **args)
        choice, needs = await chat.choose(ctx, chat.ChatAsk(question=question, **context))
        return choice, needs, None


async def _choose(settings: Settings, question: str, **context: Any) -> Any:
    from tests.integration.test_console_safe import make_ctx, session

    async with session(settings) as db:
        ctx = await make_ctx(db, settings, **_ctx_args())
        ask = chat.ChatAsk(question=question, **context)
        choice, needs = await chat.choose(ctx, ask)
        report = None
        if not needs and choice.conflict is None:
            report = await chat.answer(ctx, None, choice, ask)
        return choice, needs, report


@pytest.fixture
def no_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    async def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the executor must not run")

    monkeypatch.setattr(executor, "run", forbidden)


@pytest.mark.parametrize(
    "question",
    [
        f"Diagnostica {B_NAME} ahora",
        "Diagnostica 198.18.77.2 ahora",
        f"CPU actual de {B_NAME}",
        f"Diagnostica {HUAWEI} y {B_NAME} ahora",
        "Diagnostica C3-99 ahora",
        "Diagnostica 198.18.200.9 ahora",
        "Diagnostica nucleo ahora",
        "Diagnostica #2 ahora",
    ],
)
async def test_another_or_unknown_device_stops_everything(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    question: str,
) -> None:
    a, b = await _two(fac, settings)
    before = (_console_log(), _log("console.log"))
    choice, needs, report = await _choose(settings, question, node_id=a)
    assert needs == [] and report is None
    assert choice.conflict is not None
    assert choice.conflict["selected"]["id"] == a
    if B_NAME in question or "198.18.77.2" in question:
        assert [d["id"] for d in choice.conflict["requested"]] == [b]
    else:
        assert choice.conflict["unknown"]
    assert (_console_log(), _log("console.log")) == before


async def test_the_same_rule_applies_to_the_context_of_an_alarm(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    alert_id = await _alarm(fac, a)
    choice, _, report = await _choose(settings, f"Diagnostica {B_NAME} ahora", alert_id=alert_id)
    assert report is None
    assert choice.conflict["selected"]["id"] == a
    assert choice.conflict["selected_context"].startswith(f"Alerta #{alert_id}")
    assert [d["id"] for d in choice.conflict["requested"]] == [b]


@pytest.mark.parametrize(
    "question",
    [
        "Diagnostica ahora",
        "Diagnostica este equipo ahora",
        f"Diagnostica {HUAWEI} ahora",
        f"¿Cuál es el uso de CPU actual de {HUAWEI}?",
    ],
)
async def test_the_selected_device_is_diagnosed(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    a, _ = await _two(fac, settings)
    ran: list[int] = []

    async def fake(factory: Any, cfg: Any, diagnosis_id: int, **kwargs: Any) -> Any:
        async with factory() as db:
            row = await db.get(NodeDiagnosis, diagnosis_id)
            ran.append(row.node_id)

    monkeypatch.setattr(executor, "run", fake)
    choice, needs, _ = await _choose(settings, question, node_id=a)
    assert choice.conflict is None and needs == []
    assert ran == [a]


async def test_confirming_b_opens_only_the_line_of_b(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    _, b = await _two(fac, settings)
    before = _log("console.log")
    choice, _, report = await _choose(settings, f"Diagnostica {B_NAME} ahora", node_id=b)
    assert choice.conflict is None and report is not None
    new = _log("console.log").replace(before, "")
    assert "7003" in new and "7001" not in new


async def _alarm(fac: async_sessionmaker[AsyncSession], node_id: int) -> int:
    async with fac() as db:
        alert = Alert(
            dedup_key=f"ct104:{node_id}",
            source="rule",
            node_id=node_id,
            severity="critical",
            title="Equipo sin respuesta",
            detail={"metric": "node.status"},
            opened_at=datetime.now(UTC),
            last_seen_at=datetime.now(UTC),
        )
        db.add(alert)
        await db.commit()
        return alert.id


async def test_console_history_reads_the_stored_episode_and_opens_nothing(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    alert_a, alert_b = await _alarm(fac, a), await _alarm(fac, b)
    async with fac() as db:
        row = await store.create_adhoc(db, a, origin="alarm", goal="full")
        row.alert_id, row.status = alert_a, "done"
        row.attempts = [
            {
                "route": "safe",
                "outcome": "ok",
                "detail": "la línea respondió",
                "at": datetime.now(UTC).isoformat(),
                "via": "consola SAFE lab, línea 7001",
            }
        ]
        await db.commit()
    before = (_console_log(), _log("console.log"))
    for context in ({"alert_id": alert_a}, {"node_id": a}):
        _, _, report = await _choose(settings, "¿Se intentó por consola?", **context)
        assert report.summary.startswith("Sí consta un intento de consola SAFE")
        assert "línea 7001" in report.summary
    for context in ({"alert_id": alert_b}, {"node_id": b}):
        _, _, report = await _choose(settings, "¿Se intentó por consola?", **context)
        assert report.summary == f"{destination.NO_ATTEMPT}."
        assert report.confidence == "insufficient"
    assert (_console_log(), _log("console.log")) == before


def _attempts(line: int) -> list[dict[str, str]]:
    return [
        {
            "route": "safe",
            "outcome": "ok",
            "detail": "la línea respondió",
            "at": datetime.now(UTC).isoformat(),
            "via": f"consola SAFE lab, línea {line}",
        }
    ]


async def _episode(fac: async_sessionmaker[AsyncSession], node_id: int, line: int) -> int:
    alert_id = await _alarm(fac, node_id)
    async with fac() as db:
        row = await store.create_adhoc(db, node_id, origin="alarm", goal="full")
        row.alert_id, row.status, row.attempts = alert_id, "done", _attempts(line)
        await db.commit()
    return alert_id


@pytest.mark.parametrize(
    "template",
    [
        "¿Se intentó por consola en la alarma #{alarm}?",
        "¿Se intentó por consola en {name}?",
        "¿Ya se hizo el diagnóstico de {name}?",
    ],
)
async def test_history_follows_the_episode_that_is_asked_about(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    template: str,
) -> None:
    a, b = await _two(fac, settings)
    alert_a, alert_b = await _episode(fac, a, 7001), await _episode(fac, b, 7003)
    question = template.format(alarm=alert_b, name=B_NAME)
    for context in ({"alert_id": alert_a}, {"node_id": a}):
        choice, _, report = await _choose(settings, question, **context)
        assert choice.conflict is None, choice.conflict
        assert "línea 7003" in report.summary
        assert "7001" not in report.summary
        assert report.scope["alert_id"] == alert_b


@pytest.mark.parametrize("question", ["¿Ya se hizo el diagnóstico por consola?"])
async def test_a_history_question_with_the_word_diagnosis_only_reads(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    question: str,
) -> None:
    a, _ = await _two(fac, settings)
    before = (_console_log(), _log("console.log"))
    _, _, report = await _choose(settings, question, node_id=a)
    assert report.summary == f"{destination.NO_ATTEMPT}."
    assert (_console_log(), _log("console.log")) == before


@pytest.mark.parametrize("name", ["A", "SW"])
async def test_history_reads_the_device_with_a_short_name(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, name: str
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, b)).display_name = name
        await db.commit()
    await _episode(fac, b, 7003)
    _, _, report = await _choose(settings, f"¿Se intentó por consola en {name}?", node_id=a)
    assert "línea 7003" in report.summary


async def test_history_with_a_shared_name_asks_which_one(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, a)).sys_name = "shared"
        (await db.get(Node, b)).sys_name = "shared"
        await db.commit()
    choice, _, report = await _choose(settings, "¿Se intentó por consola en shared?", node_id=a)
    assert report is None
    assert {d["id"] for d in choice.conflict["requested"]} == {a, b}


async def test_a_question_about_what_was_recorded_is_never_offered_as_an_order(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    await _episode(fac, b, 7003)
    _, _, report = await _choose(settings, f"¿Qué registró el diagnóstico de {B_NAME}?", node_id=a)
    assert "línea 7003" in report.summary
    choice, _, report = await _choose(settings, f"Oye, diagnostica {B_NAME} porfa", node_id=a)
    assert report is None
    assert choice.conflict["kind"] == "read"


@pytest.mark.parametrize("name", ["AHORA", "ya", "este"])
async def test_a_device_named_like_a_word_of_the_order_stops_it(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, name: str
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, b)).display_name = name
        await db.commit()
    question = "Diagnostica este equipo ya" if name != "AHORA" else "Diagnostica AHORA"
    choice, _, report = await _choose(settings, question, node_id=a)
    assert report is None
    assert [d["id"] for d in choice.conflict["requested"]] == [b]


async def test_the_previous_filter_is_never_the_device_of_a_request(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, _ = await _two(fac, settings)
    for question in ("Diagnostica ahora", "CPU actual"):
        choice, _, _ = await _choose_only(settings, question, previous={"node_id": a})
        assert choice.node is None
        assert choice.live is None


async def test_history_for_a_device_named_with_one_letter(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, b)).display_name = "A"
        await db.commit()
    alert_a = await _episode(fac, a, 7001)
    await _episode(fac, b, 7003)
    for question in ("¿Se intentó por consola para A?", "¿Se intentó por consola, A?"):
        _, _, report = await _choose(settings, question, alert_id=alert_a)
        assert "línea 7003" in report.summary
        assert "7001" not in report.summary


async def test_the_confirmation_click_settles_only_an_order_about_this_device(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, b)).display_name = "AHORA"
        await db.commit()
    sent = "Diagnostica este equipo ahora"
    choice, _, _ = await _choose_only(settings, sent, node_id=a, confirmed=True)
    assert choice.live == "full"
    assert choice.node.id == a
    assert choice.conflict is None
    # typed, not clicked: still ambiguous; and the click never covers a written destination
    choice, _, _ = await _choose_only(settings, sent, node_id=a)
    assert choice.conflict is not None
    choice, _, _ = await _choose_only(settings, "Diagnostica AHORA", node_id=a, confirmed=True)
    assert choice.live is None
    assert choice.conflict is not None
