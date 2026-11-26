"""Inventory against the test DB (rolled-back transactions)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.inventory import AuthProtocol, NodeRole, PrivProtocol, SecurityLevel, SnmpVersion
from ztnms.core.models import SnmpCredential


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as conn:
        tx = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint")
        try:
            # Isolate from whatever default profile the test DB may already have.
            await session.execute(
                text("DELETE FROM app_setting WHERE key = 'snmp.default_credential_id'")
            )
            yield session
        finally:
            await session.close()
            await tx.rollback()


@pytest.fixture
def box(settings: Settings) -> SecretBox:
    return SecretBox(settings.secret_key)


async def _v2c(db: AsyncSession, box: SecretBox, name: str, community: str) -> int:
    cred = await inv.save_credential(
        db, box, credential=None, name=name, version=SnmpVersion.V2C, community=community
    )
    return cred.id


async def _v3(db: AsyncSession, box: SecretBox, name: str) -> int:
    cred = await inv.save_credential(
        db,
        box,
        credential=None,
        name=name,
        version=SnmpVersion.V3,
        username="ops",
        security_level=SecurityLevel.AUTH_PRIV,
        auth_protocol=AuthProtocol.SHA256,
        auth_key="clave-auth-xyz",
        priv_protocol=PrivProtocol.AES128,
        priv_key="clave-priv-xyz",
    )
    return cred.id


async def test_secrets_are_encrypted_at_rest(db: AsyncSession, box: SecretBox) -> None:
    cred_id = await _v3(db, box, "v3 cifrado")
    raw = (
        await db.execute(
            text("SELECT secret_enc, username FROM snmp_credential WHERE id = :i"), {"i": cred_id}
        )
    ).one()
    assert b"clave-auth-xyz" not in raw.secret_enc
    assert b"clave-priv-xyz" not in raw.secret_enc
    assert raw.username == "ops"
    cred = await db.get(SnmpCredential, cred_id)
    profile = inv.decrypt_profile(box, cred)  # type: ignore[arg-type]
    assert profile.auth_key == "clave-auth-xyz"
    assert profile.priv_key == "clave-priv-xyz"


async def test_update_keeps_secret_when_blank(db: AsyncSession, box: SecretBox) -> None:
    cred_id = await _v2c(db, box, "v2c editable", "comunidad-1")
    cred = await db.get(SnmpCredential, cred_id)
    await inv.save_credential(
        db, box, credential=cred, name="v2c renombrado", version=SnmpVersion.V2C, community=""
    )
    await db.refresh(cred)  # the flush expired the server-side ``updated_at`` (no lazy IO in async)
    assert inv.decrypt_profile(box, cred).community == "comunidad-1"  # type: ignore[arg-type]
    assert cred.name == "v2c renombrado"  # type: ignore[union-attr]


async def test_duplicate_profile_name(db: AsyncSession, box: SecretBox) -> None:
    await _v2c(db, box, "dup", "a-comm")
    with pytest.raises(inv.InventoryError, match="Ya existe"):
        await _v2c(db, box, "DUP", "b-comm")


async def test_inheritance_node_site_default(db: AsyncSession, box: SecretBox) -> None:
    default_id = await _v2c(db, box, "por defecto", "comm-default")
    site_v3 = await _v3(db, box, "sitio v3")
    node_own = await _v2c(db, box, "propio", "comm-node")
    await inv.set_default_credential(db, default_id, user_id=None)

    plain_site = await inv.save_site(db, site=None, name="Sitio A")
    v3_site = await inv.save_site(db, site=None, name="Sitio B", snmp_credential_id=site_v3)

    eff = await inv.effective_profile(db, box, node_cred_id=None, site_id=plain_site.id)
    assert eff is not None
    assert eff.source == "default"
    assert eff.profile.community == "comm-default"
    eff = await inv.effective_profile(db, box, node_cred_id=None, site_id=v3_site.id)
    assert eff is not None
    assert eff.source == "site"
    assert eff.profile.version is SnmpVersion.V3
    eff = await inv.effective_profile(db, box, node_cred_id=node_own, site_id=v3_site.id)
    assert eff is not None
    assert eff.source == "node"
    assert eff.profile.community == "comm-node"

    # Migrating a site from v2c to v3 = changing only the site's profile.
    await inv.save_site(db, site=plain_site, name="Sitio A", snmp_credential_id=site_v3)
    eff = await inv.effective_profile(db, box, node_cred_id=None, site_id=plain_site.id)
    assert eff is not None
    assert eff.profile.version is SnmpVersion.V3


async def test_no_profile_at_all(db: AsyncSession, box: SecretBox) -> None:
    site = await inv.save_site(db, site=None, name="Sin perfil")
    assert await inv.effective_profile(db, box, node_cred_id=None, site_id=site.id) is None


async def test_profile_in_use_cannot_be_deleted(db: AsyncSession, box: SecretBox) -> None:
    cred_id = await _v2c(db, box, "en uso", "comm-x")
    site = await inv.save_site(db, site=None, name="Sitio X")
    await inv.create_node(
        db, mgmt_ip="192.0.2.50", site_id=site.id, role=NodeRole.PE, snmp_credential_id=cred_id
    )
    cred = await db.get(SnmpCredential, cred_id)
    with pytest.raises(inv.InventoryError, match="en uso"):
        await inv.delete_credential(db, cred)  # type: ignore[arg-type]


async def test_node_ip_unique_and_normalized(db: AsyncSession, box: SecretBox) -> None:
    site = await inv.save_site(db, site=None, name="Sitio IP")
    node = await inv.create_node(
        db, mgmt_ip=" 192.0.2.60 ", site_id=site.id, role=NodeRole.ACCESS, snmp_credential_id=None
    )
    assert node.mgmt_ip == "192.0.2.60"
    with pytest.raises(inv.InventoryError, match="Ya existe un nodo"):
        await inv.create_node(
            db, mgmt_ip="192.0.2.60", site_id=site.id, role=NodeRole.P, snmp_credential_id=None
        )
