"""Items the operator defines over a read-only CLI command (piece C2, ADR-011).

The item names a command KEY of the node's profile (the closed list; never free text) and a regular
expression that pulls the value out of the output: the first capture group (``valor``) or the number
of matching lines (``contar``). It is a catalog item like any other (``origin = 'custom'``, category
``custom``, ``attrs.source = 'cli'``) with an empty OID: the poller's CLI lane reads it, the history
stores it and the alert rules judge it by its metric key ``custom.<name>``.

Limits: commands that need parameters are not offered here, the interval is at least
``MIN_CLI_INTERVAL_S`` and a node has at most ``MAX_CLI_ITEMS_PER_NODE`` of these items (an SSH
session is slow and costly).
"""

from __future__ import annotations

import asyncio
import multiprocessing
import re
from dataclasses import dataclass
from queue import Empty
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.cli_spec import CliSpec
from ztnms.core.custom_items import CATEGORY, CustomItemError, metric_key, slug
from ztnms.core.models import CatalogItem, MonitoredItem, Node

MIN_CLI_INTERVAL_S = 300
MAX_INTERVAL_S = 86_400
MAX_CLI_ITEMS_PER_NODE = 10
MAX_REGEX_LEN = 200
MAX_OUTPUT_CHARS = 200_000  # the regex never sees more than this
REGEX_TIMEOUT_S = 3.0  # an evaluation that takes longer is killed (see ``extract_bounded``)
VALUE_TYPES = ("gauge", "text")
MODES = {"valor": "Primer valor capturado (grupo 1)", "contar": "Cantidad de coincidencias"}
_NESTED = re.compile(r"\([^)]*[+*][^)]*\)\s*[+*{]")  # (a+)+ and friends: catastrophic backtracking
_BACKREF = re.compile(r"\\[1-9]|\(\?P=")


@dataclass(frozen=True, slots=True)
class CliItemSpec:
    name: str
    key: str
    regex: str
    mode: str
    value_type: str
    unit: str | None
    interval_s: int

    @property
    def metric_key(self) -> str:
        return metric_key(self.name)


def offered(spec: CliSpec | None) -> dict[str, str]:
    """The command keys that can back an item: those the profile authorizes for items."""
    if spec is None:
        return {}
    return {k: c.why or c.command for k, c in spec.allowed.items() if "item" in c.resolved_uses}


def check_regex(pattern: str, mode: str) -> re.Pattern[str]:
    if not pattern.strip():
        raise CustomItemError("Escriba la expresión regular que extrae el valor.")
    if len(pattern) > MAX_REGEX_LEN:
        raise CustomItemError(f"La expresión admite hasta {MAX_REGEX_LEN} caracteres.")
    if _NESTED.search(pattern) or _BACKREF.search(pattern):
        raise CustomItemError(
            "Esa expresión puede tardar demasiado (repeticiones anidadas o referencias)."
        )
    try:
        rx = re.compile(pattern, re.MULTILINE)
    except re.error as exc:
        raise CustomItemError(f"Expresión regular inválida: {exc}") from None
    if mode == "valor" and rx.groups < 1:
        raise CustomItemError("En modo «valor» la expresión necesita un grupo de captura ( ).")
    return rx


def validate(
    spec: CliSpec | None,
    name: str,
    key: str,
    regex: str,
    mode: str,
    value_type: str,
    unit: str,
    interval: str | int,
) -> CliItemSpec:
    if not slug(name):
        raise CustomItemError("Ponga un nombre descriptivo (letras y números).")
    if len(name.strip()) > 80:
        raise CustomItemError("El nombre admite hasta 80 caracteres.")
    if key not in offered(spec):
        raise CustomItemError("Ese comando no está en la lista permitida de este equipo.")
    if mode not in MODES:
        raise CustomItemError("Modo de extracción desconocido.")
    check_regex(regex, mode)
    if value_type not in VALUE_TYPES or (mode == "contar" and value_type != "gauge"):
        raise CustomItemError("El tipo de valor debe ser numérico (o texto, solo con «valor»).")
    try:
        seconds = int(interval)
    except (TypeError, ValueError):
        raise CustomItemError("El intervalo debe ser un número de segundos.") from None
    if not MIN_CLI_INTERVAL_S <= seconds <= MAX_INTERVAL_S:
        raise CustomItemError(
            f"Por comando CLI el intervalo va entre {MIN_CLI_INTERVAL_S} y {MAX_INTERVAL_S} s."
        )
    return CliItemSpec(
        name.strip(), key, regex, mode, value_type, unit.strip()[:16] or None, seconds
    )


def extract(output: str, regex: str, mode: str, value_type: str) -> str | float | None:
    """The item's value from a command output, or None when nothing matches."""
    rx = check_regex(regex, mode)
    text = output[:MAX_OUTPUT_CHARS]
    if mode == "contar":
        return float(len(rx.findall(text)))
    found = rx.search(text)
    if found is None:
        return None
    raw = (found.group(1) or "").strip()
    if value_type == "text":
        return raw[:200]
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        raise CustomItemError(f"El valor capturado («{raw[:40]}») no es un número.") from None


def _extract_in_child(queue: Any, output: str, regex: str, mode: str, value_type: str) -> None:
    try:
        queue.put(("ok", extract(output, regex, mode, value_type)))
    except CustomItemError as exc:
        queue.put(("err", str(exc)))


def extract_bounded(
    output: str, regex: str, mode: str, value_type: str, timeout_s: float = REGEX_TIMEOUT_S
) -> str | float | None:
    """``extract`` in a separate process with a time limit. The static checks of ``check_regex``
    cannot rule out every pattern that backtracks without end (``(a|aa)+$`` passes them), and a
    Python ``re`` match cannot be interrupted from inside: so the evaluation runs in a child that
    is killed when it exceeds ``timeout_s``. Items are read at most every 300 s and a node has at
    most ``MAX_CLI_ITEMS_PER_NODE`` of them, so a process per evaluation is affordable."""
    check_regex(regex, mode)  # cheap and static: refuse the obvious ones without spawning
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue(1)
    child = ctx.Process(
        target=_extract_in_child, args=(queue, output, regex, mode, value_type), daemon=True
    )
    child.start()
    try:
        kind, payload = queue.get(timeout=timeout_s)
    except Empty:
        raise CustomItemError(
            f"La expresión tardó más de {timeout_s:g} s en evaluarse y se descartó: "
            "simplifíquela (evite repeticiones anidadas)."
        ) from None
    finally:
        if child.is_alive():
            child.kill()
        child.join(1)
        queue.close()
    if kind == "err":
        raise CustomItemError(str(payload))
    return payload  # type: ignore[no-any-return]


async def extract_bounded_async(
    output: str, regex: str, mode: str, value_type: str, timeout_s: float = REGEX_TIMEOUT_S
) -> str | float | None:
    """The same, without blocking the event loop (the wait happens in a worker thread)."""
    return await asyncio.to_thread(extract_bounded, output, regex, mode, value_type, timeout_s)


def attrs_of(item_attrs: dict[str, object] | None) -> dict[str, str]:
    a = item_attrs or {}
    return {k: str(a.get(k) or "") for k in ("cli_key", "cli_regex", "cli_mode")}


async def count_for_node(db: AsyncSession, node_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count()).where(
                    CatalogItem.node_id == node_id,
                    CatalogItem.origin == "custom",
                    CatalogItem.attrs["source"].astext == "cli",
                )
            )
        ).scalar_one()
    )


async def add_to_node(
    db: AsyncSession, node: Node, spec: CliItemSpec, *, user_id: int | None
) -> CatalogItem | None:
    """Create the item and start monitoring it. None when the node already has that name."""
    found = (
        await db.execute(
            select(CatalogItem.id).where(
                CatalogItem.node_id == node.id,
                CatalogItem.metric_key == spec.metric_key,
                CatalogItem.instance == "",
            )
        )
    ).scalar_one_or_none()
    if found is not None:
        return None
    if await count_for_node(db, node.id) >= MAX_CLI_ITEMS_PER_NODE:
        raise CustomItemError(
            f"Un nodo admite hasta {MAX_CLI_ITEMS_PER_NODE} ítems por comando CLI."
        )
    item = CatalogItem(
        node_id=node.id,
        category=CATEGORY,
        metric_key=spec.metric_key,
        instance="",
        oid="",  # no OID: read by the CLI lane
        value_type=spec.value_type,
        unit=spec.unit,
        recommended=False,
        suggested_interval_s=spec.interval_s,
        origin="custom",
        attrs={
            "label": spec.name,
            "source": "cli",
            "cli_key": spec.key,
            "cli_regex": spec.regex,
            "cli_mode": spec.mode,
        },
    )
    db.add(item)
    await db.flush()
    db.add(
        MonitoredItem(
            catalog_item_id=item.id,
            interval_s=spec.interval_s,
            enabled=True,
            origin="manual",
            created_by=user_id,
        )
    )
    await db.flush()
    return item
