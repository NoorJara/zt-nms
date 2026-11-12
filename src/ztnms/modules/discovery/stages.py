"""Onboarding pipeline stages of the ``discovery`` module (ARCHITECTURE 4.9).

``identify`` (M2 fingerprint) also checks the operator's vendor/model hint (ADR-025): a hint that
disagrees with what the device says raises a visible warning and the detected values win; while the
node does not answer, the hint fills vendor/model so the operator sees what was meant.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from ztnms.core import inventory as inv
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import Node
from ztnms.core.modules import StageContext, StageOutcome, StageStatus
from ztnms.modules.discovery.service import catalog, identify_node


def _norm(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def hint_check(node: Node) -> dict[str, Any] | None:
    """Compare the hint with the identified vendor/model. None when there is no hint."""
    if not node.hint_vendor and not node.hint_model:
        return None
    problems: list[str] = []
    if node.hint_vendor and node.vendor and _norm(node.hint_vendor) not in _norm(node.vendor):
        problems.append(f"vendor indicado «{node.hint_vendor}», detectado «{node.vendor}»")
    if node.hint_model and node.model:
        a, b = _norm(node.hint_model), _norm(node.model)
        if a not in b and b not in a:
            problems.append(f"modelo indicado «{node.hint_model}», detectado «{node.model}»")
    return {
        "vendor": node.hint_vendor,
        "model": node.hint_model,
        "mismatch": "; ".join(problems) or None,
        "used": False,
        "checked_at": datetime.now(UTC).isoformat(),
    }


def apply_hint_while_unreachable(node: Node) -> dict[str, Any] | None:
    """The device did not answer: show the hint as vendor/model (and pick that vendor's profile)
    until a real identification replaces it."""
    if not node.hint_vendor and not node.hint_model:
        return None
    used = False
    if node.vendor is None and node.hint_vendor:
        node.vendor = node.hint_vendor
        used = True
        if node.profile_id is None:
            profile = next(
                (
                    p
                    for p in catalog().profiles
                    if p.vendor and _norm(p.vendor) == _norm(node.hint_vendor)
                ),
                None,
            )
            node.profile_id = profile.id if profile else None
    if node.model is None and node.hint_model:
        node.model = node.hint_model
        used = True
    return {
        "vendor": node.hint_vendor,
        "model": node.hint_model,
        "mismatch": None,
        "used": used,
        "checked_at": datetime.now(UTC).isoformat(),
    }


async def identify_stage(ctx: StageContext) -> StageOutcome:
    try:
        box = SecretBox(ctx.settings.secret_key)
    except CryptoError as exc:
        return StageOutcome(StageStatus.FAILED, f"credenciales no disponibles: {exc}")
    wait = float(ctx.policy.get("snmp_timeout_s") or 3.0)
    retries = int(ctx.policy.get("snmp_retries") or 0)
    async with ctx.db() as db:
        node = await db.get(Node, ctx.node_id)
        if node is None:
            return StageOutcome(StageStatus.FAILED, "el nodo ya no existe")
        identified_before = (node.attrs or {}).get("fingerprint") is not None
        await identify_node(db, box, node, wait_s=wait, attempts=retries)
        attrs = dict(node.attrs or {})
        ok = node.status == inv.NodeStatus.OK.value
        hint = hint_check(node) if ok else None
        if not ok and not identified_before:
            hint = apply_hint_while_unreachable(node)
        if hint is not None:
            attrs["hint"] = hint
        elif ok:
            attrs.pop("hint", None)
        node.attrs = attrs
        await db.commit()
        if not ok:
            return StageOutcome(StageStatus.FAILED, node.last_error or node.status)
        result: dict[str, Any] = {
            "vendor": node.vendor,
            "model": node.model,
            "profile": node.profile_id,
        }
        if hint and hint.get("mismatch"):
            result["hint_mismatch"] = hint["mismatch"]
        return StageOutcome(StageStatus.OK, None, result)
