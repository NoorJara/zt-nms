# ruff: noqa: F811 - fixtures imported from the SAFE console tests
"""ADR-104/105: writing in the chat never connects; the only way is the click that names one device
id. History questions read the stored episodes without opening anything."""

import asyncio
import secrets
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
from ztnms.core import audit
from ztnms.core import diagnosis as store
from ztnms.core.config import Settings
from ztnms.core.models import Alert, Node, NodeDiagnosis
from ztnms.modules.ai import chat, destination, live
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
    choice, _, _ = await _choose(settings, f"Diagnostica {name} ahora", node_id=a)
    assert b in _offered(choice)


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
    assert choice.proposal["goal"] == "full"
    assert _offered(choice) == [a]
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


def _offered(choice: Any) -> list[int]:
    return [d["id"] for d in choice.proposal["candidates"]]


@pytest.mark.parametrize(
    ("question", "target"),
    [
        ("Diagnostica ahora", "a"),
        ("Diagnostica este equipo ahora", "a"),
        (f"Diagnostica {HUAWEI} ahora", "a"),
        (f"¿Cuál es el uso de CPU actual de {HUAWEI}?", "a"),
        ("¿Diagnosticar este equipo?", "a"),
        ("¿Diagnostica este equipo?", "a"),
        (f"Diagnostica {B_NAME} ahora", "b"),
        ("Diagnostica 198.18.77.2 ahora", "b"),
        (f"CPU actual de {B_NAME}", "b"),
    ],
)
async def test_writing_only_proposes_a_device_and_connects_to_nothing(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    question: str,
    target: str,
) -> None:
    ids = dict(zip("ab", await _two(fac, settings), strict=True))
    before = (_console_log(), _log("console.log"))
    choice, needs, report = await _choose(settings, question, node_id=ids["a"])
    assert needs == []
    assert _offered(choice) == [ids[target]]
    assert choice.proposal["selected"]["id"] == ids["a"]
    assert report.summary == chat.NOT_RUN
    assert (_console_log(), _log("console.log")) == before


@pytest.mark.parametrize(
    "question",
    [
        f"Diagnostica {HUAWEI} y {B_NAME} ahora",
        "Diagnostica C3-99 ahora",
        "Diagnostica 198.18.200.9 ahora",
        "Diagnostica nucleo ahora",
        "Diagnostica #2 ahora",
    ],
)
async def test_an_unknown_or_partial_name_is_said_and_never_assumed(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, question: str
) -> None:
    a, _ = await _two(fac, settings)
    choice, _, _ = await _choose(settings, question, node_id=a)
    assert choice.proposal["unknown"]
    assert choice.proposal["selected"]["id"] == a


async def test_without_a_selection_the_operator_chooses_the_device(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    _, needs, report = await _choose(settings, "Diagnostica ahora")
    assert report is None
    assert needs[0]["field"] == "node_id"
    async with fac() as db:  # a device called «ahora» does not become the target by itself
        (await db.get(Node, b)).display_name = "AHORA"
        await db.commit()
    choice, needs, _ = await _choose(settings, "Diagnostica ahora")
    assert choice.proposal is None
    assert needs[0]["field"] == "node_id"
    async with fac() as db:
        (await db.get(Node, a)).sys_name = "shared"
        (await db.get(Node, b)).sys_name = "shared"
        await db.commit()
    choice, _, _ = await _choose(settings, "Diagnostica shared ahora")
    assert sorted(_offered(choice)) == sorted([a, b])


async def test_an_order_in_the_context_of_an_alarm_names_both(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    alert_id = await _alarm(fac, a)
    choice, _, _ = await _choose(settings, f"Diagnostica {B_NAME} ahora", alert_id=alert_id)
    assert choice.proposal["selected"]["id"] == a
    assert choice.proposal["selected_context"].startswith(f"Alerta #{alert_id}")
    assert _offered(choice) == [b]


async def _confirm(settings: Settings, node_id: int, token: str, **args: Any) -> Any:
    from tests.integration.test_console_safe import make_ctx, session

    async with session(settings) as db:
        ctx = await make_ctx(db, settings, **(args or _ctx_args()))
        ctx.actor = audit.Actor(None, "operador", None)
        return await live.confirmed(ctx, await db.get(Node, node_id), "full", token)


async def test_a_double_click_makes_one_diagnosis(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = await _two(fac, settings)
    ran: list[int] = []

    async def slow(factory: Any, cfg: Any, diagnosis_id: int, **kwargs: Any) -> Any:
        await asyncio.sleep(0.3)
        async with factory() as db:
            row = await db.get(NodeDiagnosis, diagnosis_id)
            ran.append(row.node_id)
            row.status, row.finished_at = "done", datetime.now(UTC)
            row.attempts, row.checks, row.conclusion = [], {}, "hecho"
            await db.commit()

    monkeypatch.setattr(executor, "run", slow)
    token = secrets.token_urlsafe(18)
    await asyncio.gather(_confirm(settings, b, token), _confirm(settings, b, token))
    await _confirm(settings, b, token)  # a repeated request of the same button, later
    assert ran == [b]
    await _confirm(settings, b, secrets.token_urlsafe(18))  # another button: another diagnosis
    assert ran == [b, b]
    assert a not in ran


async def test_confirming_needs_the_permission(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, _ = await _two(fac, settings)
    args = _ctx_args()
    args["permissions"] = {k: v for k, v in args["permissions"].items() if k != "cli.run"}
    with pytest.raises(live.NotRunError):
        await _confirm(settings, a, secrets.token_urlsafe(18), **args)


async def test_confirming_b_opens_only_the_line_of_b(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    _, b = await _two(fac, settings)
    before = _log("console.log")
    await _confirm(settings, b, secrets.token_urlsafe(18))
    new = _log("console.log").replace(before, "")
    assert "7003" in new
    assert "7001" not in new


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


async def test_a_question_about_what_was_recorded_is_never_taken_as_an_order(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    await _episode(fac, b, 7003)
    _, _, report = await _choose(settings, f"¿Qué registró el diagnóstico de {B_NAME}?", node_id=a)
    assert "línea 7003" in report.summary
    choice, _, report = await _choose(settings, f"Oye, diagnostica {B_NAME} porfa", node_id=a)
    assert report is None
    assert choice.conflict["kind"] == "read"
    assert choice.proposal is None


@pytest.mark.parametrize(
    ("name", "question"),
    [
        ("AHORA", "Diagnostica AHORA"),
        ("ya", "Diagnostica este equipo ya"),
        ("este", "Diagnostica este equipo"),
        ("este equipo", "Diagnostica este equipo"),
    ],
)
async def test_a_device_named_like_a_word_of_the_order_is_offered_too(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    no_execution: None,
    name: str,
    question: str,
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, b)).display_name = name
        await db.commit()
    choice, _, _ = await _choose(settings, question, node_id=a)
    assert b in _offered(choice)


async def test_an_alias_that_contains_the_whole_order_hides_nothing(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, a)).sys_name = "Diagnostica Ahora"
        (await db.get(Node, b)).display_name = "AHORA"
        await db.commit()
    choice, _, _ = await _choose(settings, "Diagnostica Ahora", node_id=a)
    assert b in _offered(choice)


@pytest.mark.parametrize(
    "template",
    [
        "¿Se intentó por consola en {b} o {a}?",
        "¿Se intentó por consola en {b} y en {a}?",
        "¿Qué resultados tiene el diagnóstico de {b} y {a}?",
        "¿Se intentó por consola en la alarma #{alert_b} o #{alert_a}?",
    ],
)
async def test_history_of_two_answers_each_with_its_episode(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, template: str
) -> None:
    a, b = await _two(fac, settings)
    alert_a, alert_b = await _episode(fac, a, 7001), await _alarm(fac, b)
    question = template.format(a=HUAWEI, b=B_NAME, alert_a=alert_a, alert_b=alert_b)
    choice, _, report = await _choose(settings, question, node_id=a)
    assert choice.conflict is None, choice.conflict
    lines = report.summary.split("\n")
    assert len(lines) == 2
    of_a = next(line for line in lines if f"alarma #{alert_a}" in line)
    of_b = next(line for line in lines if f"alarma #{alert_b}" in line)
    assert "línea 7001" in of_a
    assert "UTC" in of_a
    assert "No consta" in of_b
    assert "7001" not in of_b


async def test_the_results_of_b_are_read_from_its_record(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    await _episode(fac, b, 7003)
    question = f"¿Qué resultados tiene el diagnóstico de {B_NAME}?"
    choice, _, report = await _choose(settings, question, node_id=a)
    assert choice.proposal is None
    assert "línea 7003" in report.summary


async def test_the_previous_filter_is_never_the_device_of_a_request(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, _ = await _two(fac, settings)
    for question in ("Diagnostica ahora", "CPU actual"):
        choice, needs, _ = await _choose_only(settings, question, previous={"node_id": a})
        assert choice.node is None
        assert choice.proposal is None
        assert needs[0]["field"] == "node_id"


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


def test_the_endpoint_checks_the_user_the_token_and_the_device_shown(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    from tests.integration.webtools import cleanup, client_for, login, make_user, run
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.modules import load_modules
    from ztnms.core.roles import UserRole

    async def never(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("nothing may run")

    monkeypatch.setattr(executor, "run", never)

    async def some_node() -> tuple[int, str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                a, _ = await _two(create_session_factory(engine), settings)
                row = (await db.execute(select(Node).where(Node.id == a))).scalar_one()
                return row.id, str(row.mgmt_ip)
        finally:
            await engine.dispose()

    node_id, ip = run(some_node())
    body = {"node_id": node_id, "ip": ip, "goal": "full", "token": secrets.token_urlsafe(18)}
    url = "/api/v1/ai/chat/diagnose"
    modules = load_modules(["about", "snmp", "discovery", "cli", "alerting", "ai"])
    viewer = make_user(settings, UserRole.VIEWER)
    operator = make_user(settings, UserRole.OPERATOR)
    try:
        with client_for(settings, modules) as client:
            assert client.post(url, json=body).status_code in (401, 403)
            csrf = login(client, viewer)
            assert client.post(url, json=body).status_code == 403  # no CSRF
            refused = client.post(url, json=body, headers={"X-CSRF-Token": csrf})
            assert refused.status_code == 403, refused.text
        with client_for(settings, modules) as client:
            headers = {"X-CSRF-Token": login(client, operator)}
            moved = client.post(url, json=body | {"ip": "198.18.0.1"}, headers=headers)
            assert moved.status_code in (403, 409), moved.text
            gone = client.post(url, json=body | {"node_id": 2147483000}, headers=headers)
            assert gone.status_code in (403, 404), gone.text
            extra = client.post(url, json=body | {"question": "x"}, headers=headers)
            assert extra.status_code == 422
    finally:
        cleanup(settings)


async def test_an_address_changed_after_confirming_is_never_contacted(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The inventory is edited between the check of the click and the executor reading the node."""
    _, b = await _two(fac, settings)
    real = executor.run

    async def edited_first(factory: Any, cfg: Any, diagnosis_id: int, **kwargs: Any) -> Any:
        async with factory() as db:
            (await db.get(Node, b)).mgmt_ip = "198.18.77.99"
            await db.commit()
        return await real(factory, cfg, diagnosis_id, **kwargs)

    monkeypatch.setattr(executor, "run", edited_first)
    before = (_console_log(), _log("console.log"))
    report = await _confirm(settings, b, secrets.token_urlsafe(18))
    assert "cambió de 198.18.77.2 a 198.18.77.99" in report.summary
    assert (_console_log(), _log("console.log")) == before


async def test_a_device_named_besides_an_alarm_is_answered_too(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    a, b = await _two(fac, settings)
    alert_a, alert_b = await _episode(fac, a, 7001), await _episode(fac, b, 7003)
    question = f"¿Se intentó por consola en la alarma #{alert_b} de {B_NAME} o en {HUAWEI}?"
    choice, _, report = await _choose(settings, question, node_id=a)
    assert choice.conflict is None, choice.conflict
    lines = report.summary.split("\n")
    assert len(lines) == 2
    assert f"alarma #{alert_b}" in lines[0]
    assert f"alarma #{alert_a}" in lines[1]
    assert any("no indicó una alarma" in m for m in report.missing)


@pytest.mark.parametrize(
    "question", ["¿Se intentó por consola por A antes?", "¿Se intentó por consola por A?"]
)
async def test_por_introduces_a_short_name(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, question: str
) -> None:
    a, b = await _two(fac, settings)
    async with fac() as db:
        (await db.get(Node, b)).display_name = "A"
        await db.commit()
    await _episode(fac, a, 7001)
    await _episode(fac, b, 7003)
    _, _, report = await _choose(settings, question, node_id=a)
    assert "línea 7003" in report.summary
    assert "7001" not in report.summary


@pytest.mark.parametrize(
    "template",
    [
        "¿Se intentó por consola en la alarma #{alert_b} o en {a}?",
        "¿Se intentó por consola en {a} o en la alarma #{alert_b}?",
        "¿Se intentó por consola en este equipo y en {b}?",
        "¿Se intentó por consola en esta alarma y en {b}?",
    ],
)
async def test_coordinated_references_are_each_answered(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, template: str
) -> None:
    a, b = await _two(fac, settings)
    alert_a, alert_b = await _episode(fac, a, 7001), await _episode(fac, b, 7003)
    question = template.format(a=HUAWEI, b=B_NAME, alert_b=alert_b)
    context = {"alert_id": alert_a} if "esta alarma" in question else {"node_id": a}
    choice, _, report = await _choose(settings, question, **context)
    assert choice.conflict is None, choice.conflict
    assert len(report.summary.split("\n")) == 2
    assert f"alarma #{alert_a}" in report.summary
    assert f"alarma #{alert_b}" in report.summary
    assert choice.node is None  # no device is picked besides what was asked
    assert "·" not in choice.label


@pytest.mark.parametrize(
    "template",
    [
        "¿Se intentó por consola en la alarma #{alert_a} de {b} o en la alarma #{alert_b} de {a}?",
        "¿Se intentó por consola en la alarma #{alert_b} de {a}?",
        "¿Se intentó por consola en {a} en la alarma #{alert_b}?",
        "¿Se intentó por consola en ese episodio en {b}?",
        "¿Se intentó por consola en {b} en esta alarma?",
        "¿Se intentó por consola aquí en {b}?",
    ],
)
async def test_references_that_contradict_ask_for_precision_and_say_why(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None, template: str
) -> None:
    a, b = await _two(fac, settings)
    alert_a, alert_b = await _episode(fac, a, 7001), await _episode(fac, b, 7003)
    question = template.format(a=HUAWEI, b=B_NAME, alert_a=alert_a, alert_b=alert_b)
    before = (_console_log(), _log("console.log"))
    choice, _, report = await _choose(settings, question, alert_id=alert_a)
    assert report is None
    assert choice.conflict["why"].startswith("Las referencias no coinciden")
    assert (_console_log(), _log("console.log")) == before


async def test_this_episode_without_a_selection_is_not_guessed(
    fac: async_sessionmaker[AsyncSession], settings: Settings, no_execution: None
) -> None:
    await _two(fac, settings)
    question = f"¿Se intentó por consola en ese episodio en {B_NAME}?"
    choice, _, report = await _choose(settings, question)
    assert report is None
    assert "No hay un episodio" in choice.conflict["why"]
