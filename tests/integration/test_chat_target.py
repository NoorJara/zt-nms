# ruff: noqa: F811, PT018 - fixtures imported from the SAFE console tests
"""ADR-104: the chat never runs on one device when the words name another, and «¿se intentó por
consola?» is answered from the stored episode without opening anything."""

from datetime import UTC, datetime
from typing import Any

import pytest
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
from ztnms.core.models import Alert, NodeDiagnosis
from ztnms.modules.ai import chat, destination
from ztnms.modules.cli import diagnosis as executor

B_NAME = "C3-99-ZZZ"


def test_history_is_a_question_about_the_past_only() -> None:
    assert destination.history_asked("¿Se intentó por consola?")
    assert destination.history_asked("¿Probaron la consola SAFE en esta alarma?")
    assert not destination.history_asked("Diagnostica por consola ahora")
    assert not destination.history_asked("CPU actual por consola")
    assert not destination.history_asked("¿Cuál es el uso de CPU por consola?")


async def _two(fac: async_sessionmaker[AsyncSession], settings: Settings) -> tuple[int, int]:
    async with fac() as db:
        a = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True)
        a.display_name = HUAWEI
        b = await _world(db, settings, B_NAME, 7003, "ssh", trusted=True, ip="198.18.77.2")
        b.display_name = B_NAME
        await db.commit()
        return a.id, b.id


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
        f"¿Se intentó por consola en {B_NAME}?",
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
            dedup_key=f"t:{node_id}",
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
