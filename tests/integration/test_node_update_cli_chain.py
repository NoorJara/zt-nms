"""A2-04: a bulk update of only the primary CLI credential keeps the rest of the node's chain."""

from __future__ import annotations

from sqlalchemy import delete, select

from tests.integration.test_node_update import (
    CLIS,
    MODULES,
    NEM,
    _confirm,
    _flow,
    _seed,
    _wipe,
)
from tests.integration.webtools import PREFIX, client_for, login, make_user, run
from ztnms.core import cli_credentials as pool
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, CliCredentialLink, Node
from ztnms.core.roles import UserRole

EXTRA = (f"{PREFIX}nu-cli-c", f"{PREFIX}nu-cli-d")


async def _prepare(settings: Settings) -> int:
    """The node owns the chain [A, B, C]; D exists and is unused. Returns the node id."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            box = SecretBox(settings.secret_key)
            for name in EXTRA:
                db.add(
                    CliCredential(
                        name=name,
                        username="u",
                        secret_enc=box.encrypt('{"password": "x", "enable": ""}'),
                    )
                )
            await db.flush()
            ids = {
                n: i
                for i, n in (
                    await db.execute(
                        select(CliCredential.id, CliCredential.name).where(
                            CliCredential.name.in_([*CLIS, *EXTRA])
                        )
                    )
                ).all()
            }
            node = (
                await db.execute(select(Node).where(Node.mgmt_ip == "198.18.244.1"))
            ).scalar_one()
            await pool.set_chain(db, "node", node.id, [ids[CLIS[0]], ids[CLIS[1]], ids[EXTRA[0]]])
            await db.commit()
            return node.id
    finally:
        await engine.dispose()


async def _chain_names(settings: Settings, node_id: int) -> list[str]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids = await pool.chain(db, "node", node_id)
            names = dict(
                (await db.execute(select(CliCredential.id, CliCredential.name))).all()  # type: ignore[arg-type]
            )
            return [names[i] for i in ids]
    finally:
        await engine.dispose()


async def _drop_extra(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids = select(CliCredential.id).where(CliCredential.name.in_(EXTRA))
            await db.execute(
                delete(CliCredentialLink).where(CliCredentialLink.credential_id.in_(ids))
            )
            await db.execute(delete(CliCredential).where(CliCredential.name.in_(EXTRA)))
            await db.commit()
    finally:
        await engine.dispose()


def test_changing_only_the_primary_cli_credential_keeps_the_third_and_later_ones(
    settings: Settings,
) -> None:
    run(_seed(settings))
    try:
        node_id = run(_prepare(settings))
        assert run(_chain_names(settings, node_id)) == [CLIS[0], CLIS[1], EXTRA[0]]
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODULES) as c:
            token = login(c, user)
            csv = f"ip_gestion,credencial_cli_primaria\n198.18.244.1,{EXTRA[1]}"
            batch, page = _flow(c, token, csv, ["cli"])
            _confirm(c, batch, page)
        assert run(_chain_names(settings, node_id)) == [EXTRA[1], CLIS[1], EXTRA[0]]
    finally:
        run(_wipe(settings))
        run(_drop_extra(settings))
        assert NEM
