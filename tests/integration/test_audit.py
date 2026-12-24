"""Audit log (M3, ADR-023): every write route of the web leaves an entry, entries hold no secrets,
and nobody can edit or delete them (append-only trigger; only the retention purge deletes)."""

import json
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_web_discovery import (
    V3_FIELDS,
    add_node,
    create_credential,
    create_site,
)
from tests.integration.webtools import (
    PASSWORD,
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    run,
)
from ztnms.core import audit
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AuditLog,
    DataSource,
    Document,
    MonitoringPolicy,
    MonitoringPolicyBinding,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.web.app import create_app

MODULES = ["about", "snmp", "discovery", "mibdb", "datasources"]

# Every write route of the web -> the audit action(s) it must record. A new write route without
# an entry here fails test_every_write_route_is_listed: add the route's audit call and list it.
AUDITED: dict[tuple[str, str], str] = {
    ("POST", "/m/discovery/legacy/save"): "legacy.save",
    ("POST", "/m/discovery/legacy/{import_id}/refresh"): "legacy.refresh",
    ("POST", "/m/discovery/legacy/{import_id}/apply"): "legacy.apply",
    ("POST", "/api/v1/discovery/legacy-fetch"): "legacy.save",
    ("POST", "/login"): "auth.login",
    ("POST", "/logout"): "auth.logout",
    ("POST", "/account/password"): "auth.password_change",
    ("POST", "/admin/users"): "user.create",
    ("POST", "/admin/users/{user_id}"): "user.update",
    ("POST", "/admin/users/{user_id}/reset-password"): "user.reset_password",
    ("POST", "/admin/users/{user_id}/profile"): "user.update",
    ("POST", "/admin/users/{user_id}/unlock"): "user.unlock",
    ("POST", "/admin/users/{user_id}/sessions/revoke"): "user.sessions_revoked",
    ("POST", "/admin/users/{user_id}/delete"): "user.delete",
    ("POST", "/documents"): "document.upload",
    ("POST", "/documents/{doc_id}/delete"): "document.delete",
    ("POST", "/documents/{doc_id}/metadata"): "document.update",
    ("POST", "/documents/{doc_id}/reprocess"): "document.reprocess",
    ("POST", "/inventory/credentials"): "credential.create",
    ("POST", "/inventory/credentials/default"): "credential.default",
    ("POST", "/inventory/credentials/{cred_id}/delete"): "credential.delete",
    ("POST", "/inventory/pops"): "site.create",
    ("POST", "/inventory/pops/rules"): "pop_rule.save",
    ("POST", "/inventory/pops/rules/{rule_id}/delete"): "pop_rule.delete",
    ("POST", "/api/v1/pops"): "site.create",
    ("PUT", "/api/v1/pops/{nemonico}"): "site.update",
    ("DELETE", "/api/v1/pops/{nemonico}"): "site.delete",
    ("POST", "/api/v1/pops/types"): "pop_type.create",
    ("DELETE", "/api/v1/pops/types/{code}"): "pop_type.delete",
    ("POST", "/api/v1/sites"): "site.create",
    ("PUT", "/api/v1/sites/{nemonico}"): "site.update",
    ("DELETE", "/api/v1/sites/{nemonico}"): "site.delete",
    ("POST", "/api/v1/sites/types"): "pop_type.create",
    ("DELETE", "/api/v1/sites/types/{code}"): "pop_type.delete",
    ("POST", "/inventory/nodes/{node_id}/delete"): "node.delete",
    ("POST", "/inventory/nodes/delete"): "node.delete",
    ("POST", "/inventory/pops/delete"): "site.delete",
    ("POST", "/inventory/nodes/move"): "node.move",
    ("POST", "/m/discovery/bulk/{batch}/oid/probe"): "oid_probe.run",
    ("POST", "/m/discovery/bulk/{batch}/review/save-policy"): "batch.policy_saved",
    ("POST", "/m/discovery/bulk/{batch}/update/confirm"): "candidate.update_confirm",
    ("POST", "/m/discovery/bulk/{batch}/update/discard"): "candidate.update_discard",
    ("POST", "/m/discovery/bulk/{batch}/update/regenerate"): "candidate.update_regenerate",
    ("POST", "/m/discovery/bulk/{batch}/oid/{probe_id}/apply"): "oid_probe.apply",
    ("POST", "/m/discovery/bulk/{batch}/rows/{row_id}/site"): "candidate.site",
    ("POST", "/m/discovery/bulk/{batch}/sites"): "candidate.site",
    ("POST", "/inventory/pops/{site_id}/delete"): "site.delete",
    ("POST", "/inventory/nodes/{node_id}/name"): "node.rename",
    ("POST", "/inventory/nodes/{node_id}/edit"): "node.update",
    ("POST", "/inventory/nodes/{node_id}/site"): "site.update",
    ("POST", "/inventory/nodes/{node_id}/rediscover"): "node.identify",
    ("POST", "/api/v1/discovery/nodes/{node_id}/discover"): "node.identify",
    ("POST", "/inventory/nodes/{node_id}/pipeline/retry"): "node.pipeline_retry",
    ("POST", "/inventory/nodes/{node_id}/catalog/{category}"): "catalog.update",
    ("POST", "/inventory/nodes/{node_id}/selection/apply"): "catalog.update",
    ("POST", "/policies"): "monpolicy.create",
    ("POST", "/policies/{policy_id}"): "monpolicy.update",
    ("POST", "/policies/{policy_id}/delete"): "monpolicy.delete",
    ("POST", "/policies/apply"): "monpolicy.apply",
    ("POST", "/policies/node-item/apply"): "policy.node_bulk",
    ("POST", "/inventory/policies/{scope}/{key}/field/{name}"): "policy.node_set",
    ("POST", "/inventory/policies/{scope}/{key}/field/{name}/reset"): "policy.node_reset",
    ("POST", "/inventory/policies/{scope}/{key}/budget"): "policy.node_budget",
    ("POST", "/policies/{policy_id}/bindings/{binding_id}/delete"): "monpolicy.unbind",
    ("POST", "/inventory/policies/{scope}/{key}"): "policy.save",
    ("POST", "/inventory/policies/{scope}/{key}/delete"): "policy.delete",
    ("POST", "/m/snmp/test"): "snmp.test",
    ("POST", "/api/v1/snmp/test"): "snmp.test",
    ("POST", "/m/discovery/nodes/new"): "node.create",
    ("POST", "/m/discovery/nodes/{node_id}/identify"): "node.identify",
    ("POST", "/m/discovery/bulk"): "candidate.preview",
    ("POST", "/m/discovery/bulk/map/{upload_id}"): "candidate.preview",
    ("POST", "/m/discovery/bulk/{batch}/confirm"): "candidate.confirm",
    ("POST", "/m/discovery/bulk/{batch}/discard"): "candidate.reject",
    ("POST", "/m/discovery/bulk/{batch}/probe"): "batch_sample.probe",
    ("POST", "/m/discovery/bulk/{batch}/probe/{row_id}"): "batch_sample.probe",
    ("POST", "/m/discovery/nodes/{node_id}/monitor"): "node.monitor",
    ("POST", "/m/discovery/nodes/{node_id}/monitor/item"): "node.monitor_item",
    ("POST", "/m/discovery/nodes/{node_id}/items/test"): "node_item.test",
    ("POST", "/m/discovery/nodes/{node_id}/items/cli/test"): "node_item.cli_test",
    ("POST", "/m/discovery/nodes/{node_id}/items/cli"): "node_item.cli_create",
    ("POST", "/m/discovery/nodes/{node_id}/items"): "node_item.create",
    ("POST", "/m/discovery/bulk/{batch}/items"): "batch_item.create",
    ("POST", "/m/discovery/bulk/{batch}/items/test"): "batch_item.test",
    ("POST", "/m/discovery/bulk/{batch}/items/{item_id}/delete"): "batch_item.delete",
    ("POST", "/m/discovery/bulk/{batch}/cancel"): "candidate.reject",
    ("POST", "/m/discovery/bulk/{batch}/review/apply"): "batch.activate",
    ("POST", "/m/discovery/bulk/{batch}/review/close"): "batch.review_close",
    ("POST", "/m/discovery/bulk/{batch}/review/retry"): "batch.retry_discovery",
    ("POST", "/admin/backups/run"): "backup.request",
    ("POST", "/m/mibdb/imports/upload"): "mib.import",
    ("POST", "/m/mibdb/imports/folder"): "mib.import",
    ("POST", "/m/datasources/"): "datasource.create",
    ("POST", "/m/datasources/{source_id}"): "datasource.update",
    ("POST", "/m/datasources/{source_id}/delete"): "datasource.delete",
    ("POST", "/m/datasources/{source_id}/test"): "datasource.test",
    ("POST", "/m/datasources/{source_id}/sync"): "datasource.sync",
}
# POST routes that change nothing (they take a body too large for a query string).
READ_ONLY_POST = {
    # step 2 of the selection only shows what confirming would do
    ("POST", "/inventory/nodes/{node_id}/selection/review"),
    ("POST", "/m/discovery/legacy"),  # M14 preview of a saved export: writes nothing
    ("POST", "/api/v1/discovery/legacy-preview"),
    ("POST", "/api/v1/mibdb/resolve"),
    ("POST", "/inventory/nodes/delete/preview"),
    ("POST", "/inventory/pops/delete/preview"),
    ("POST", "/inventory/nodes/move/preview"),
    ("POST", "/m/discovery/bulk/{batch}/oid/{probe_id}/review"),
}
SECRETS = (
    "zt-neo4j-secret-audit",
    "zt-generic",
    "zt-lab-auth-512",
    "zt-lab-priv-256",
    PASSWORD,
    "Nueva-clave-456",
)


def write_routes(settings: Settings) -> set[tuple[str, str]]:
    app = create_app(settings, load_modules(MODULES))
    found: set[tuple[str, str]] = set()
    for inc in app.routes:
        contexts = getattr(inc, "effective_route_contexts", None)
        for ctx in contexts() if contexts else []:
            for method in set(ctx.methods or ()) - {"GET", "HEAD"}:
                found.add((method, ctx.path))
    return found


def test_every_write_route_is_listed(settings: Settings) -> None:
    routes = write_routes(settings) - READ_ONLY_POST
    assert routes, "could not enumerate routes"
    assert routes == set(AUDITED), (
        f"unlisted: {sorted(routes - set(AUDITED))}; stale: {sorted(set(AUDITED) - routes)}"
    )


async def _source_id(settings: Settings, name: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(select(DataSource.id).where(DataSource.name == name))
            ).scalar_one()
    finally:
        await engine.dispose()


async def _entries(settings: Settings, usernames: set[str]) -> list[AuditLog]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(AuditLog).where(AuditLog.username.in_(usernames)).order_by(AuditLog.id)
            )
            return list(rows.scalars())
    finally:
        await engine.dispose()


async def _doc_id(settings: Settings, title: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(select(Document.id).where(Document.title == title))
            ).scalar_one()
    finally:
        await engine.dispose()


async def _monpolicy_id(settings: Settings, name: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(select(MonitoringPolicy.id).where(MonitoringPolicy.name == name))
            ).scalar_one()
    finally:
        await engine.dispose()


async def _binding_id(settings: Settings, policy_id: int) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(
                    select(MonitoringPolicyBinding.id).where(
                        MonitoringPolicyBinding.policy_id == policy_id
                    )
                )
            ).scalar_one()
    finally:
        await engine.dispose()


async def _clear_backup_requests(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            if not os.environ.get("ZTNMS_TEST_AS_APP"):  # only the owner may empty it
                await db.execute(
                    text("DELETE FROM backup_run WHERE status IN ('requested', 'running')")
                )
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(MODULES)) as c:
        yield c
    cleanup(settings)


def test_every_write_action_is_audited_without_secrets(
    web: TestClient, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "vendor").mkdir()
    monkeypatch.setenv("ZTNMS_MIBDB_IMPORT_DIR", str(tmp_path))
    admin = make_user(settings, UserRole.ADMIN)
    # failed login, then login
    page = web.get("/login")
    web.post(
        "/login",
        data={"username": admin, "password": "mala", "login_csrf": csrf_from(page.text)},
    )
    token = login(web, admin)

    # users
    other = f"{PREFIX}aud_{datetime.now(UTC):%H%M%S%f}"
    web.post("/admin/users", data={"csrf_token": token, "username": other, "role": "viewer"})
    users_page = web.get("/admin/users").text

    uid = re.search(rf'{other}.*?action="/admin/users/(\d+)"', users_page, re.S)
    assert uid
    user_id = uid.group(1)
    web.post(
        f"/admin/users/{user_id}",
        data={"csrf_token": token, "role": "operator", "active": "true"},
    )
    web.post(f"/admin/users/{user_id}/reset-password", data={"csrf_token": token})
    web.post(f"/admin/users/{user_id}/unlock", data={"csrf_token": token})
    web.post(f"/admin/users/{user_id}/sessions/revoke", data={"csrf_token": token})
    web.post(f"/admin/users/{user_id}/delete", data={"csrf_token": token, "confirm": "true"})

    # documents
    title = f"{PREFIX}auditoria-doc"
    r = web.post(
        "/documents",
        data={"csrf_token": token, "title": title},
        files={"file": ("nota.txt", b"texto de prueba de auditoria", "text/plain")},
    )
    assert r.status_code == 200, r.text
    doc_id = run(_doc_id(settings, title))
    web.post(
        f"/documents/{doc_id}/metadata",
        data={"csrf_token": token, "title": title, "vendor": "Huawei", "doc_type": "alarms"},
    )
    web.post(f"/documents/{doc_id}/reprocess", data={"csrf_token": token})
    web.post(f"/documents/{doc_id}/delete", data={"csrf_token": token})

    # credentials, sites, nodes (the node is identified against the lab)
    cred = create_credential(web, token, f"{PREFIX}aud-v2c", version="v2c", community="zt-generic")
    create_credential(  # update: change the community (only "changed" is recorded)
        web, token, f"{PREFIX}aud-v2c", version="v2c", community="zt-generic", id=str(cred)
    )
    v3 = create_credential(web, token, f"{PREFIX}aud-v3", **V3_FIELDS)
    web.post("/inventory/credentials/default", data={"csrf_token": token, "credential_id": cred})
    web.post("/inventory/credentials/default", data={"csrf_token": token, "credential_id": ""})
    site = create_site(web, token, f"{PREFIX}Sitio auditado", cred)
    create_site(web, token, f"{PREFIX}Sitio auditado", v3, site_id=site)
    create_site(web, token, f"{PREFIX}Sitio auditado", cred, site_id=site)
    r = web.post(
        f"/inventory/policies/site/{site}",
        data={"csrf_token": token, "catalog_mode": "auto", "discovery_max_pdus": "300"},
    )
    assert r.status_code == 303, r.text
    web.post(f"/inventory/policies/site/{site}/delete", data={"csrf_token": token})
    node = add_node(web, token, "172.31.10.13", site, None)
    web.post(f"/m/discovery/nodes/{node}/identify", data={"csrf_token": token})
    web.post(f"/inventory/nodes/{node}/pipeline/retry", data={"csrf_token": token, "stage": "all"})
    web.post(f"/inventory/nodes/{node}/catalog/base", data={"csrf_token": token, "action": "none"})
    # existing nodes updated from a list (ADR-067): one batch discarded, one confirmed
    for action in ("regenerate", "discard", "confirm"):
        up = web.post(
            "/m/discovery/bulk",
            data={
                "csrf_token": token,
                "mode": "update",
                "list": "ip_gestion,latitud,longitud\n172.31.10.13,-33.40,-70.60",
            },
        )
        assert up.status_code == 303, up.text
        upload_id = up.headers["location"].split("/map/")[1].split("?")[0]
        mapped = web.post(
            f"/m/discovery/bulk/map/{upload_id}",
            data={"csrf_token": token, "mode": "update", "identifier": "ip", "map_cur_ip": "0",
                  "map_lat": "1", "map_lon": "2", "field_coords": "1"},
        )  # fmt: skip
        assert mapped.status_code == 303, mapped.text
        page = web.get(mapped.headers["location"])
        batch_id = mapped.headers["location"].split("/bulk/")[1].split("?")[0]
        done = web.post(
            f"/m/discovery/bulk/{batch_id}/update/{action}",
            data={"csrf_token": csrf_from(page.text), "ack_shared": "1"},
        )
        assert done.status_code == 303, done.text
    # monitoring policies (M10): create, edit, apply with a binding, unbind, delete
    pol_data = {"csrf_token": token, "name": f"{PREFIX}aud-pol", "use_base": "1"}
    assert web.post("/policies", data=pol_data).status_code == 303
    pol_id = run(_monpolicy_id(settings, f"{PREFIX}aud-pol"))
    pol_data["description"] = "editada"
    assert web.post(f"/policies/{pol_id}", data=pol_data).status_code == 303
    applied = web.post(
        "/policies/apply",
        data={
            "csrf_token": token,
            "policy_id": str(pol_id),
            "scope_type": "node",
            "scope_value": str(node),
            "save_binding": "1",
        },
    )
    assert applied.status_code == 303, applied.text
    saved_policy = web.post(
        "/m/discovery/bulk/aud-batch/review/save-policy",
        data={
            "csrf_token": token,
            "cap_interfaces__estado": "1",
            "if_scope": "filter",
            "if_up": "1",
            "if_include": "Six",
            "policy_name": "aud if policy",
        },
    )
    assert saved_policy.status_code == 303, saved_policy.text
    assert "if_saved" in saved_policy.headers["location"]
    bind_id = run(_binding_id(settings, pol_id))
    assert (
        web.post(
            f"/policies/{pol_id}/bindings/{bind_id}/delete", data={"csrf_token": token}
        ).status_code
        == 303
    )
    assert web.post(f"/policies/{pol_id}/delete", data={"csrf_token": token}).status_code == 303
    # node policy, simple editing (item, back to inherit, budget) and the bulk item action
    field = f"/inventory/policies/node/{node}/field/discover_optics"
    assert web.post(field, data={"csrf_token": token, "value": "off"}).status_code == 200
    assert web.post(f"{field}/reset", data={"csrf_token": token}).status_code == 200
    budget = web.post(
        f"/inventory/policies/node/{node}/budget", data={"csrf_token": token, "snmp_retries": "1"}
    )
    assert budget.status_code == 303
    bulk = web.post(
        "/policies/node-item/apply",
        data={"csrf_token": token, "item": "discover_lldp", "value": "off", "node_ids": [node]},
    )
    assert bulk.status_code == 303
    web.post(
        "/m/snmp/test",
        data={
            "csrf_token": token,
            "ip": "172.31.10.13",
            "version": "v2c",
            "community": "zt-generic",
        },
    )
    web.post("/api/v1/snmp/test", json={"ip": "172.31.10.21", **V3_FIELDS})
    for decision in ("confirm", "discard"):
        r = web.post(
            "/m/discovery/bulk",
            data={"csrf_token": token, "list": "198.18.240.1", "site_id": str(site)},
        )
        assert r.status_code == 303, r.text
        batch_url = r.headers["location"].split("?")[0]
        if decision == "confirm":  # an OID item for the batch: test (no sample), save, remove
            item = {"csrf_token": token, "name": "Aud item", "oid": "1.3.6.1.2.1.25.3.3.1.2"}
            started = web.post(f"{batch_url}/probe", data={"csrf_token": token})
            for rid in re.findall(r"/probe/(\d+)", started.text):
                web.post(f"{batch_url}/probe/{rid}", data={"csrf_token": token})
            web.post(f"{batch_url}/items/test", data=item)
            web.post(f"{batch_url}/items", data=item)
            from sqlalchemy import select as _select

            from ztnms.core.models import BatchCustomItem as _Item

            async def _first_item() -> int:
                eng = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(eng)() as s_db:
                        got = await s_db.execute(_select(_Item.id).where(_Item.name == "Aud item"))
                        return int(got.scalars().first() or 0)
                finally:
                    await eng.dispose()

            web.post(f"{batch_url}/items/{run(_first_item())}/delete", data={"csrf_token": token})
        if decision == "confirm":  # correcting the site of a preview row, and giving one to all
            for ip in ("198.18.240.2", "198.18.240.3"):
                r2 = web.post(
                    "/m/discovery/bulk",
                    data={"csrf_token": token, "list": f"ip,sitio\n{ip},"},
                )
                url2 = r2.headers["location"].split("?")[0]
                page2 = web.get(r2.headers["location"]).text
                if ip.endswith(".2"):
                    rid = re.search(r"/rows/(\d+)/site", page2)
                    assert rid is not None
                    fix = web.post(
                        f"{url2}/rows/{rid.group(1)}/site",
                        data={"csrf_token": token, "nemonico": "TXA2"},
                    )
                else:
                    fix = web.post(f"{url2}/sites", data={"csrf_token": token, "nemonico": "TXA3"})
                assert fix.status_code == 303
                web.post(f"{url2}/discard", data={"csrf_token": token})
        if decision == "confirm":  # the batch screen: activate by capability, close the review
            web.post(  # the import job has not made nodes yet: the preview is 0 items in 0 nodes
                f"{batch_url}/review/apply",
                data={
                    "csrf_token": token,
                    "cap_base__cpu": "1",
                    "expect_items": "0",
                    "expect_nodes": "0",
                },
            )
            web.post(f"{batch_url}/review/retry", data={"csrf_token": token})
            web.post(f"{batch_url}/review/close", data={"csrf_token": token})
        web.post(f"{batch_url}/{decision}", data={"csrf_token": token})
        if decision == "confirm":
            run(_drain_jobs(settings))  # the import runs in the background: leave no job behind
    # what to monitor on one node: save the selectors, test and save an OID item
    node_item = {"csrf_token": token, "name": "Aud nodo item", "oid": "1.3.6.1.2.1.25.3.3.1.2"}
    web.post(f"/m/discovery/nodes/{node}/monitor", data={"csrf_token": token, "use_base": "1"})

    async def _discovered_item() -> int:
        from ztnms.core.models import CatalogItem as _Cat
        from ztnms.core.models import Node as _Node

        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as s_db:
                cat = _Cat(node_id=node, category="base", metric_key="cpu.usage", instance="",
                           oid="1.3.6.1.2.1.25.3.3.1.2", value_type="gauge", recommended=True,
                           suggested_interval_s=300)  # fmt: skip
                s_db.add(cat)
                row = await s_db.get(_Node, node)
                assert row is not None
                row.profile_id = "huawei-vrp"  # a profile with a CLI command list
                await s_db.commit()
                return int(cat.id)
        finally:
            await eng.dispose()

    web.post(
        f"/m/discovery/nodes/{node}/monitor/item",
        data={"csrf_token": token, "item_id": str(run(_discovered_item())), "on": "1"},
    )
    cli_item = {
        "csrf_token": token, "name": "Aud cli", "cli_key": "mpls_ldp_session", "mode": "valor",
        "regex": r"TOTAL:\s+(\d+)", "value_type": "gauge", "interval_s": "300",
        "sample_output": "TOTAL: 2 Session(s) Found.",
    }  # fmt: skip
    web.post(f"/m/discovery/nodes/{node}/items/cli/test", data=cli_item)
    web.post(f"/m/discovery/nodes/{node}/items/cli", data=cli_item)
    web.post(f"/m/discovery/nodes/{node}/items/test", data=node_item)
    web.post(f"/m/discovery/nodes/{node}/items", data=node_item)
    renamed = web.post(
        f"/inventory/nodes/{node}/name",
        data={"csrf_token": token, "display_name": "Nombre auditado"},
    )
    assert renamed.status_code == 303, renamed.text
    edited = web.post(
        f"/inventory/nodes/{node}/edit",
        data={"csrf_token": token, "mgmt_ip": "172.31.10.13", "role": "otro"},
    )
    assert edited.status_code == 303, edited.text
    web.post(f"/inventory/nodes/{node}/delete", data={"csrf_token": token})
    web.post(f"/inventory/credentials/{v3}/delete", data={"csrf_token": token})
    r = web.post(
        "/m/mibdb/imports/upload",
        data={"csrf_token": token},
        files={"files": ("x.mib", b"X-MIB DEFINITIONS ::= BEGIN\nEND\n", "text/plain")},
    )
    assert r.status_code == 303, r.text
    r = web.post("/m/mibdb/imports/folder", data={"csrf_token": token, "folder": "vendor"})
    assert r.status_code == 303, r.text
    hdr = {"X-CSRF-Token": token}  # POPs API (ADR-037): create, type add/remove, delete
    assert web.post("/api/v1/pops", headers=hdr, json={"nemonico": "TPAUD1"}).status_code == 201
    assert web.post("/api/v1/pops/types", headers=hdr, json={"code": "TPAUD-T"}).status_code == 201
    assert web.delete("/api/v1/pops/types/TPAUD-T", headers=hdr).status_code == 204
    assert web.delete("/api/v1/pops/TPAUD1", headers=hdr).status_code == 204
    rule = {
        "csrf_token": token,
        "name": "tpaud-rule",
        "strategy": "last_segment",
        "separator": "-",
        "segment_from_end": "1",
        "validate_pattern": "^[A-Z]+[0-9]+$",
        "enabled": "1",
    }
    assert web.post("/inventory/pops/rules", data=rule).status_code == 303
    rid = run(_rule_id(settings, "tpaud-rule"))
    assert (
        web.post(f"/inventory/pops/rules/{rid}/delete", data={"csrf_token": token}).status_code
        == 303
    )
    # external data sources (M12): create, edit, test, sync, delete; the secret is never audited
    src = {
        "csrf_token": token, "type": "neo4j", "name": f"{PREFIX}fuente", "uri": "bolt://127.0.0.1:1",
        "username": "neo4j", "secret": "zt-neo4j-secret-audit", "cache_ttl_s": "60",
        "sync_interval_s": "3600", "active": "1",
    }  # fmt: skip
    assert web.post("/m/datasources/", data=src).status_code == 303
    src_id = run(_source_id(settings, f"{PREFIX}fuente"))
    src["cache_ttl_s"] = "120"
    assert web.post(f"/m/datasources/{src_id}", data=src).status_code == 303
    assert web.post(f"/m/datasources/{src_id}/test", data={"csrf_token": token}).status_code == 200
    assert web.post(f"/m/datasources/{src_id}/sync", data={"csrf_token": token}).status_code == 200
    assert (
        web.post(f"/m/datasources/{src_id}/delete", data={"csrf_token": token}).status_code == 303
    )
    run(_clear_backup_requests(settings))
    assert web.post("/admin/backups/run", data={"csrf_token": token}).status_code == 303

    async def _mk_node() -> int:
        from sqlalchemy import delete as _del
        from sqlalchemy import func as _fn

        from ztnms.core.models import Node as _Node

        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as s_db:
                from ztnms.core.models import MonitoringPolicy as _MPol

                await s_db.execute(_del(_MPol).where(_MPol.name == "aud if policy"))  # a leftover
                await s_db.execute(_del(_Node).where(_fn.host(_Node.mgmt_ip) == "198.18.240.9"))
                n = _Node(
                    mgmt_ip="198.18.240.9", role="otro", site_id=site,
                    attrs={"import_batch": "aud-batch"},  # a probe asks only its batch's nodes
                )  # fmt: skip
                s_db.add(n)
                await s_db.commit()
                return int(n.id)
        finally:
            await eng.dispose()

    probe_node = run(_mk_node())
    moved = web.post(
        "/inventory/nodes/move",
        data={"csrf_token": token, "node_ids": [probe_node], "nemonico": "TXAM1"},
    )
    assert moved.status_code == 200, moved.text

    # the OID probe of «Ver brechas»: queue it, save a result as the worker would, review, activate
    started = web.post(
        "/m/discovery/bulk/aud-batch/oid/probe",
        data={"csrf_token": token, "node_ids": [probe_node], "oid": "1.3.6.1.2.1.1.3.0",
              "name": "aud oid probe", "value_type": "gauge", "interval_s": "60"},
    )  # fmt: skip
    assert started.status_code == 303, started.text
    pid = int(started.headers["location"].rsplit("/", 1)[-1])

    async def _finish_probe() -> None:
        from datetime import UTC as _UTC
        from datetime import datetime as _dt

        from ztnms.core.models import OidProbe as _Probe
        from ztnms.core.models import OidProbeResult as _Res

        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as s_db:
                probe = await s_db.get(_Probe, pid)
                res = await s_db.get(_Res, (pid, probe_node))
                assert probe is not None
                assert res is not None
                probe.status, probe.finished_at, probe.done = "done", _dt.now(_UTC), 1
                res.status, res.at = "valid", _dt.now(_UTC)
                res.instances = [
                    {"index": "", "oid": "1.3.6.1.2.1.1.3.0", "value": "5", "name": ""}
                ]
                await s_db.commit()
        finally:
            await eng.dispose()

    run(_finish_probe())
    pick = [f"{probe_node}|1.3.6.1.2.1.1.3.0"]
    review = web.post(
        f"/m/discovery/bulk/aud-batch/oid/{pid}/review", data={"csrf_token": token, "pick": pick}
    )
    assert review.status_code == 200, review.text
    expect = re.search(r'name="expect" value="([0-9a-f]+)"', review.text)
    assert expect is not None
    applied = web.post(
        f"/m/discovery/bulk/aud-batch/oid/{pid}/apply",
        data={"csrf_token": token, "expect": expect.group(1), "pick": pick},
    )
    assert applied.status_code == 303, applied.text

    # M14: save an import, recompute the equivalences, activate what matches
    legacy_file = Path(__file__).parents[2] / "lab/import/zabbix-m14.json"
    legacy = web.post(
        "/m/discovery/legacy/save",
        data={"csrf_token": token, "source": "zabbix", "site": "TXAM1"},
        files={"file": ("e.json", legacy_file.read_bytes(), "application/json")},
    )
    assert legacy.status_code == 303, legacy.text
    web.post(f"{legacy.headers['location']}/refresh", data={"csrf_token": token})
    web.post(f"{legacy.headers['location']}/apply", data={"csrf_token": token})

    async def _rm_moved() -> None:
        from sqlalchemy import delete as _delete
        from sqlalchemy import func as _func

        from ztnms.core.models import Node as _Node
        from ztnms.core.models import Site as _Site

        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as s_db:
                await s_db.execute(
                    _delete(_Node).where(_func.host(_Node.mgmt_ip) == "198.18.240.9")
                )
                await s_db.execute(_delete(_Site).where(_Site.nemonico == "TXAM1"))
                await s_db.commit()
        finally:
            await eng.dispose()

    run(_rm_moved())
    web.post("/logout", data={"csrf_token": token})

    # password change by a user who must change it
    changer = make_user(settings, UserRole.VIEWER, must_change=True)
    page = web.get("/login")
    r = web.post(
        "/login",
        data={"username": changer, "password": PASSWORD, "login_csrf": csrf_from(page.text)},
    )
    form = web.get("/account/password").text
    web.post(
        "/account/password",
        data={
            "csrf_token": csrf_from(form),
            "current_password": PASSWORD,
            "new_password": "Nueva-clave-456",
            "confirm_password": "Nueva-clave-456",
        },
    )

    rows = run(_entries(settings, {admin, changer}))
    actions = {r.action for r in rows}
    expected = set(AUDITED.values()) | {
        "auth.login_failed",
        "credential.update",
        "site.update",
    }
    assert expected <= actions, f"missing: {sorted(expected - actions)}"

    for row in rows:
        blob = json.dumps([row.summary, row.before, row.after], ensure_ascii=False)
        for secret in SECRETS:
            assert secret not in blob, f"{row.action} leaks a secret: {blob}"

    by_action = {r.action: r for r in rows}
    upd = by_action["user.update"]
    assert upd.before == {"role": "viewer"}
    assert upd.after == {"role": "operator"}
    assert by_action["credential.update"].after["credencial_cambiada"] is True
    assert by_action["document.delete"].before["title"] == title
    site_update = [r for r in rows if r.action == "site.update"]
    assert site_update[0].after == {"snmp_credential_id": v3}
    assert by_action["node.delete"].before["mgmt_ip"] == "172.31.10.13"


def test_audit_page_is_admin_only_and_exports_csv(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    assert web.get("/admin/audit").status_code == 403
    assert web.get("/admin/audit.csv").status_code == 403
    web.post("/logout", data={"csrf_token": token})
    admin = make_user(settings, UserRole.ADMIN)
    login(web, admin)
    page = web.get(f"/admin/audit?username={admin}")
    assert page.status_code == 200
    assert "auth.login" in page.text
    # no route can change or delete entries
    for method in ("PUT", "PATCH", "DELETE"):
        assert web.request(method, "/admin/audit").status_code in (404, 405)
    csv_r = web.get(f"/admin/audit.csv?username={admin}&action=auth.")
    assert csv_r.status_code == 200
    assert csv_r.headers["content-type"].startswith("text/csv")
    lines = csv_r.text.lstrip("﻿").splitlines()
    assert lines[0].startswith("fecha_utc,usuario")
    assert any("auth.login" in line for line in lines[1:])


async def test_entries_cannot_be_edited_or_deleted(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as db:
        await audit.record(db, audit.SYSTEM, "test.append_only", summary=f"{PREFIX}inmutable")
        await db.commit()
        row_id = (
            await db.execute(
                select(AuditLog.id).where(AuditLog.summary == f"{PREFIX}inmutable").limit(1)
            )
        ).scalar_one()
    for stmt in (
        "UPDATE audit_log SET summary = 'x' WHERE id = :i",
        "DELETE FROM audit_log WHERE id = :i",
        "TRUNCATE audit_log",
    ):
        async with factory() as db:
            with pytest.raises(DBAPIError, match="append-only"):
                await db.execute(text(stmt), {"i": row_id})
            await db.rollback()


async def test_retention_purge_deletes_only_old_entries(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    old = datetime.now(UTC) - timedelta(days=4000)
    async with factory() as db:
        db.add(AuditLog(action="test.old", summary=f"{PREFIX}viejo", at=old))
        await audit.record(db, audit.SYSTEM, "test.new", summary=f"{PREFIX}nuevo")
        await db.commit()
    async with factory() as db:
        deleted = await audit.purge(db, 3650)
        await db.commit()
    assert deleted >= 1
    async with factory() as db:
        left = set(
            (
                await db.execute(
                    select(AuditLog.summary).where(AuditLog.summary.like(f"{PREFIX}%"))
                )
            ).scalars()
        )
        purge_logged = (
            await db.execute(select(AuditLog.id).where(AuditLog.action == "audit.purge"))
        ).first()
    assert f"{PREFIX}viejo" not in left
    assert f"{PREFIX}nuevo" in left
    assert purge_logged is not None


async def _rule_id(settings: Settings, name: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (
                await db.execute(text("SELECT id FROM nemonico_rule WHERE name = :n"), {"n": name})
            ).one()
            return int(row[0])
    finally:
        await engine.dispose()
