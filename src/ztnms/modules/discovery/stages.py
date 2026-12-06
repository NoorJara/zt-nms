"""Onboarding pipeline stages of the ``discovery`` module (ARCHITECTURE 4.9): identify, discover,
catalog.

``identify`` (M2 fingerprint) also checks the operator's vendor/model hint (ADR-025): a hint that
disagrees with what the device says raises a visible warning and the detected values win; while the
node does not answer, the hint fills vendor/model so the operator sees what was meant.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from ztnms.core import candidates, custom_items, monitor_choice, monpolicy
from ztnms.core import inventory as inv
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.events import emit, node_ref
from ztnms.core.models import Node, NodeStage
from ztnms.core.modules import StageContext, StageOutcome, StageStatus
from ztnms.core.policy import Category
from ztnms.modules.discovery.diff import build_diff, describe
from ztnms.modules.discovery.engine import Budget, discover
from ztnms.modules.discovery.service import catalog, identify_node
from ztnms.modules.discovery.spec import load_base
from ztnms.modules.discovery.store import activate, catalog_counts, store_result
from ztnms.modules.snmp.client import SnmpClient, SnmpError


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


def _parts(policy: Any) -> set[str]:
    return {c.value for c in Category if policy.part_enabled(c)}


async def discover_stage(ctx: StageContext) -> StageOutcome:
    """Walk the generic base + the node's profile tables within the policy budget; store
    components and catalog items (with re-discovery differences)."""
    try:
        box = SecretBox(ctx.settings.secret_key)
    except CryptoError as exc:
        return StageOutcome(StageStatus.FAILED, f"credenciales no disponibles: {exc}")
    parts = _parts(ctx.policy)
    if not parts:
        return StageOutcome(StageStatus.SKIPPED, "todas las partes de discovery están apagadas")
    async with ctx.db() as db:
        node = await db.get(Node, ctx.node_id)
        if node is None:
            return StageOutcome(StageStatus.FAILED, "el nodo ya no existe")
        cat = catalog()
        profile = cat.get(node.profile_id or "") or cat.get("generic")
        tables = load_base(cat.source) + (list(profile.discover) if profile else [])
        eff = await inv.effective_profile(
            db, box, node_cred_id=node.snmp_credential_id, site_id=node.site_id, role=node.role
        )
        if eff is None:
            return StageOutcome(StageStatus.FAILED, "no hay perfil SNMP aplicable")
        budget = Budget(
            max_pdus=int(ctx.policy.get("discovery_max_pdus")),
            max_seconds=float(ctx.policy.get("discovery_max_seconds")),
            max_repetitions=int(ctx.policy.get("snmp_max_repetitions")),
        )
        try:
            async with SnmpClient(
                str(node.mgmt_ip),
                eff.profile,
                timeout=float(ctx.policy.get("snmp_timeout_s") or 3.0),
                retries=int(ctx.policy.get("snmp_retries") or 0),
            ) as client:
                result = await discover(client, tables, enabled_parts=parts, budget=budget)
        except SnmpError as exc:
            return StageOutcome(StageStatus.FAILED, exc.message)
        summary = await store_result(db, node.id, result, ctx.policy)
        # Bound monitoring policies (M10) activate what THIS run discovered, nothing older.
        # A node of a batch imported in «descubrir y revisar» mode only SAVES its catalog: no path
        # (bound policies, the categories it was imported with, the batch's OID items, the catalog
        # mode) activates anything new until the operator chooses on the batch screen. What was
        # already monitored keeps being polled.
        held = candidates.review_holds(node.attrs)
        activated = 0
        if summary["new_item_ids"] and not held:
            only = set(summary["new_item_ids"])
            if not monitor_choice.is_manual(node.attrs):  # no inherited policy decides for it
                activated = await monpolicy.apply_bindings(
                    db, node, only_items=only, chosen_only=monitor_choice.is_named(node.attrs)
                )
            # the categories the node was imported with (every item of them)
            activated += await monpolicy.apply_node_categories(db, node, only_items=only)
        # the OID items defined for this node's import batch (only where the catalog has a gap)
        if not held:
            activated += await custom_items.apply_batch_items(db, node)
        summary["held_for_review"] = held
        diff = build_diff(
            summary["new_components"],
            summary["gone_components"],
            summary["renumbered"],
            summary["renamed"],
            activated=activated,
        )
        summary["activated_by_policy"] = activated
        attrs = dict(node.attrs or {})
        if not summary["first_run"]:
            attrs["rediscovery"] = {"at": datetime.now(UTC).isoformat(), "diff": diff}
        attrs["discovery"] = {
            "at": datetime.now(UTC).isoformat(),
            "pdus": result.pdus,
            "max_pdus": budget.max_pdus,
            "seconds": result.seconds,
            "max_seconds": budget.max_seconds,
            "incomplete": result.incomplete,
            "tables": result.tables,
            "parts": sorted(parts),
            "profile": profile.id if profile else None,
        }
        node.attrs = attrs
        node.last_discovery_at = datetime.now(UTC)
        if diff["changed"] and not summary["first_run"]:
            await emit(
                db,
                "discovery.change",
                f"Cambios en {node.label}: {describe(diff)}",
                node_id=node.id,
                data=diff,
            )
        stages = [
            {"stage": s.stage, "status": s.status, "reason": (s.reason or "")[:200]}
            for s in (
                await db.execute(select(NodeStage).where(NodeStage.node_id == node.id))
            ).scalars()
        ]
        await emit(
            db,
            "discovery",
            f"Discovery de {node.label}: {len(result.components)} componentes",
            node_id=node.id,
            severity="warn" if result.incomplete else "info",
            data={
                "node": await node_ref(db, node),
                "result": "partial" if result.incomplete else "complete",
                "components": len(result.components),
                "pdus": result.pdus,
                "counts": summary["counts"],
                "parts": sorted(parts),
                "tables": result.tables,
                "errors": {t: s for t, s in result.tables.items() if str(s).startswith("error")},
                "stages": stages,
                "held_for_review": bool(held),
            },
        )
        await db.commit()
    total = sum(summary["counts"].values())
    text = f"{total} ítems, {len(result.components)} componentes, {result.pdus} PDUs"
    changes = []
    if summary["new_components"]:
        changes.append(f"+{len(summary['new_components'])} nuevos")
    if summary["gone_components"]:
        changes.append(f"-{len(summary['gone_components'])} desaparecidos")
    if summary["renumbered"]:
        changes.append(f"{len(summary['renumbered'])} renumerados")
    if summary["renamed"]:
        changes.append(f"{len(summary['renamed'])} renombrados")
    if activated:
        changes.append(f"{activated} activados por política")
    if changes:
        text += " · " + ", ".join(changes)
    skipped = sorted({c.value for c in Category} - parts)
    if skipped:
        text += " · omitido por política: " + ", ".join(skipped)
    return StageOutcome(
        StageStatus.OK,
        f"incompleto: {result.incomplete}" if result.incomplete else None,
        {
            "summary": text,
            "counts": summary["counts"],
            "new_components": summary["new_components"][:50],
            "gone_components": summary["gone_components"][:50],
            "renumbered": summary["renumbered"][:50],
            "pdus": result.pdus,
            "incomplete": result.incomplete,
        },
    )


async def catalog_stage(ctx: StageContext) -> StageOutcome:
    """Activate per the catalog mode and report counts per category."""
    async with ctx.db() as db:
        node = await db.get(Node, ctx.node_id)
        if node is None:
            return StageOutcome(StageStatus.FAILED, "el nodo ya no existe")
        held = candidates.review_holds(node.attrs)
        selected = bool((node.attrs or {}).get("named_policy_selection")) and bool(
            await monpolicy.bindings_for_node(db, node)
        )
        manual = monitor_choice.is_manual(node.attrs)
        named = monitor_choice.is_named(node.attrs)
        created = (
            0 if held or selected or manual or named else await activate(db, node.id, ctx.policy)
        )
        counts = await catalog_counts(db, node.id)
        await db.commit()
    mode = ctx.policy.catalog_mode.value
    parts = ", ".join(f"{k} {v['total']}" for k, v in sorted(counts.items()) if v["total"])
    auto = "automático" if mode == "auto" else "preguntar"
    text = f"modo {auto}: en esta incorporación se activaron {created} ítems nuevos"
    if manual:
        text = (
            "catálogo guardado: usted elige qué monitorear; en esta incorporación no se activó nada"
        )
    elif held:
        text = "catálogo guardado: a la espera de revisión, nada nuevo se activa"
    elif selected or named:
        text = "catálogo guardado: se usa la política elegida"
    if parts:
        text += f" · {parts}"
    return StageOutcome(
        StageStatus.OK,
        None,
        {"summary": text, "activated": created, "mode": mode, "counts": counts},
    )
