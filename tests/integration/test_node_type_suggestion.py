"""Point 1: the node type is suggested from the profile family after identification; an operator's
choice is never overwritten. Synthetic data only."""

from collections.abc import Awaitable, Callable
from typing import Any

from tests.integration.webtools import run
from tests.profile_cases import real_catalog
from tests.unit.test_fingerprint import agent
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.modules.discovery.fingerprint import fingerprint
from ztnms.modules.discovery.service import _suggest_node_type

ATN_DESCR = (
    "Huawei Versatile Routing Platform Software\n"
    "VRP (R) software, Version 8.180 (ATN 910C-B V300R007C00SPC100)"
)


async def _with_node(
    settings: Settings, body: Callable[[Any, Node], Awaitable[Any]], **node_kwargs: Any
) -> Any:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="s", nemonico="TXG01", tipo="POP")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.243.1", role="otro", site_id=site.id, **node_kwargs)
            db.add(node)
            await db.flush()
            try:
                return await body(db, node)
            finally:
                await db.rollback()  # nothing was committed: no cleanup needed
    finally:
        await engine.dispose()


async def test_the_profile_family_carries_the_suggested_type() -> None:
    fp = await fingerprint(agent("1.3.6.1.4.1.2011.2.999.1", ATN_DESCR), real_catalog())
    assert fp.node_type == "ATN"
    other = await fingerprint(
        agent("1.3.6.1.4.1.2011.2.999.1", "VRP (R) software, Version 8.180 (CX600 V800)"),
        real_catalog(),
    )
    assert other.node_type is None  # a family the profile did not declare: no suggestion


def test_an_empty_type_is_filled_and_marked_auto(settings: Settings) -> None:
    async def body(db: Any, node: Node) -> tuple[str | None, Any]:
        await _suggest_node_type(db, node, "ATN")
        return node.tipo, (node.attrs or {}).get("tipo_source")

    assert run(_with_node(settings, body)) == ("ATN", "auto")


def test_an_operator_choice_is_never_overwritten(settings: Settings) -> None:
    async def body(db: Any, node: Node) -> tuple[str | None, Any]:
        await _suggest_node_type(db, node, "ATN")
        return node.tipo, (node.attrs or {}).get("tipo_source")

    got = run(_with_node(settings, body, tipo="PE", attrs={"tipo_source": "manual"}))
    assert got == ("PE", "manual")
    legacy = run(
        _with_node(settings, body, tipo="PE")
    )  # a type with no source: also the operator's
    assert legacy == ("PE", None)


def test_an_auto_type_follows_a_new_detection_and_unknown_types_are_ignored(
    settings: Settings,
) -> None:
    async def refresh(db: Any, node: Node) -> str | None:
        await _suggest_node_type(db, node, "R6K")
        return node.tipo

    assert run(_with_node(settings, refresh, tipo="ATN", attrs={"tipo_source": "auto"})) == "R6K"

    async def unknown(db: Any, node: Node) -> str | None:
        await _suggest_node_type(db, node, "ZZZ-NO-EXISTE")
        return node.tipo

    assert run(_with_node(settings, unknown)) is None
