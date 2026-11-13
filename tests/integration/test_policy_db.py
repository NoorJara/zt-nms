"""Effective policy against the test DB: global -> site -> role -> node, field by field, with the
environment ceilings (ADR-031 D4) and the role level in the SNMP credential chain."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from ztnms.core import inventory as inv
from ztnms.core import policy as pol
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.inventory import NodeRole, SnmpVersion


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as conn:
        tx = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint")
        try:
            await session.execute(text("DELETE FROM policy WHERE scope IN ('global', 'role')"))
            await session.execute(
                text("DELETE FROM app_setting WHERE key = 'snmp.default_credential_id'")
            )
            yield session
        finally:
            await session.close()
            await tx.rollback()


async def test_inheritance_field_by_field_with_origin(db: AsyncSession, settings: Settings) -> None:
    site = await inv.save_site(db, site=None, name="tp-sitio-politica")
    node = await inv.create_node(
        db, mgmt_ip="198.18.200.1", site_id=site.id, role=NodeRole.ACCESS, snmp_credential_id=None
    )
    eff = await pol.effective_policy(db, node, settings)
    assert eff.get("catalog_mode") == "auto"  # ADR-035 D3: automatic by default
    assert eff.origin("catalog_mode") == "builtin"
    assert eff.get("discovery_max_pdus") == settings.discovery_max_pdus
    assert eff.origin("discovery_max_pdus") == "env"

    await pol.save_policy(
        db, pol.Scope.GLOBAL, {"catalog_mode": "ask", "rediscovery_hours": 48}, user_id=None
    )
    await pol.save_policy(
        db,
        pol.Scope.SITE,
        {"discover_optics": False, "rediscovery_hours": 12},
        user_id=None,
        site_id=site.id,
    )
    await pol.save_policy(
        db,
        pol.Scope.ROLE,
        {"discover_optics": True, "discovery_parallel": 2},
        user_id=None,
        role=NodeRole.ACCESS.value,
    )
    await pol.save_policy(
        db,
        pol.Scope.NODE,
        {"discovery_max_pdus": 10 * settings.discovery_max_pdus},
        user_id=None,
        node_id=node.id,
    )
    eff = await pol.effective_policy(db, node, settings)
    assert (eff.get("catalog_mode"), eff.origin("catalog_mode")) == ("ask", "global")
    assert (eff.get("rediscovery_hours"), eff.origin("rediscovery_hours")) == (12, "site")
    # role is more specific than site
    assert (eff.get("discover_optics"), eff.origin("discover_optics")) == (True, "role")
    assert eff.parallel_key() == "role"
    # a policy can only lower the ceiling
    v = eff.values["discovery_max_pdus"]
    assert (v.value, v.origin, v.clamped) == (settings.discovery_max_pdus, "node", True)


async def test_role_policy_sets_the_snmp_credential(db: AsyncSession, settings: Settings) -> None:
    box = SecretBox(settings.secret_key)
    site_cred = await inv.save_credential(
        db, box, credential=None, name="tp-sitio", version=SnmpVersion.V2C, community="a"
    )
    role_cred = await inv.save_credential(
        db, box, credential=None, name="tp-rol", version=SnmpVersion.V2C, community="b"
    )
    site = await inv.save_site(
        db, site=None, name="tp-sitio-credencial", snmp_credential_id=site_cred.id
    )
    found = await inv.effective_credential(
        db, node_cred_id=None, site_id=site.id, role=NodeRole.PE.value
    )
    assert found is not None
    assert found[1] == "site"
    await pol.save_policy(
        db,
        pol.Scope.ROLE,
        {"snmp_credential_id": role_cred.id},
        user_id=None,
        role=NodeRole.PE.value,
    )
    found = await inv.effective_credential(
        db, node_cred_id=None, site_id=site.id, role=NodeRole.PE.value
    )
    assert found is not None
    assert found[0].id == role_cred.id
    assert found[1] == "role"


async def test_site_and_node_policies_never_store_access_fields(db: AsyncSession) -> None:
    site = await inv.save_site(db, site=None, name="tp-sitio-acceso")
    saved = await pol.save_policy(
        db,
        pol.Scope.SITE,
        {"cli_method": "ssh", "catalog_mode": "auto"},
        user_id=None,
        site_id=site.id,
    )
    assert saved.settings == {"catalog_mode": "auto"}
