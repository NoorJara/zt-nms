"""Fixes after the reviews of ADR-101 (87d629c) and ADR-102 (5000bb0)."""

from typing import Any

from sqlalchemy import delete, select

from tests.integration.test_console_assign_web import (
    HEADER,
    NEM,
    NET,
    SERVER,
    _confirm,
    _db,
    _lines,
    _upload,
)
from tests.integration.test_console_three_flows import (
    IMPORT,
    MODS,
    _clean,
    _node,
    _server,
    _setup,
)
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import candidates
from ztnms.core import console as console_inv
from ztnms.core.config import Settings
from ztnms.core.models import AuditLog, Node, NodeCandidate, Site
from ztnms.core.roles import UserRole
from ztnms.modules.cli.console import clean_remote, hostname_of

NEW_NEM = "ZRFX01"


async def _drop_new_site(db: Any) -> None:
    site = select(Site.id).where(Site.nemonico == NEW_NEM)
    await db.execute(delete(Node).where(Node.site_id.in_(site)))
    await db.execute(delete(Site).where(Site.nemonico == NEW_NEM))


def test_what_a_device_sends_is_cleaned_before_it_is_kept() -> None:
    assert clean_remote("\x1b]0;titulo\x07<C1\x08-25‮-YYY>") == "<C1-25-YYY>"
    long = "C" * 120
    assert hostname_of(clean_remote(f"<{long}>")) == long  # not cut before it is read


def test_a_changed_server_address_stops_the_update(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, user)
            batch, page = _upload(c, token, f"{HEADER}\n{NET}1,,{SERVER},2090,,", ["console"])

            async def move(db: Any) -> None:
                (await _server(db, SERVER)).host = "198.18.0.99"

            run(_db(settings, move))
            _confirm(c, batch, page)
            assert run(_db(settings, _lines)).get(f"{NET}1", (None,))[0] is None
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_an_ambiguous_row_does_not_block_a_good_one(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, user)
            csv = "\n".join(
                [HEADER, f"{NET}1,,{SERVER},2091,,", f"{NET}1,,198.18.0.20,2092,,"]
            )  # two records share that address: ambiguous
            batch, page = _upload(c, token, csv, ["console"])
            assert "consolas distintas" not in page
            assert "coincide con varios servidores" in page
            assert _confirm(c, batch, page).status_code == 303
            assert run(_db(settings, _lines))[f"{NET}1"][:2] == (SERVER, 2091)
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_a_rejected_row_leaves_no_site_behind_and_names_are_audited(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        admin = make_user(settings, UserRole.ADMIN)
        other = make_user(settings, UserRole.OPERATOR, tag="other")
        with client_for(settings, MODS) as c:
            token = login(c, admin)
            rows = [
                IMPORT,
                f"{NET}40,{NEW_NEM},K-RECHAZADA,,{SERVER},2093,,",
                f"{NET}41,{NEW_NEM},K-VALIDA,,,,,",
            ]
            res = c.post(
                "/m/discovery/bulk",
                data={"csrf_token": token, "mode": "nodes", "list": "\n".join(rows)},
            )
            batch = res.headers["location"].split("/bulk/")[1].split("?")[0]

            async def take(db: Any) -> None:  # the line is taken after the preview
                await console_inv.assign(
                    db, await _node(db, 1), (await _server(db, SERVER)).id, 2093
                )

            run(_db(settings, take))

            with client_for(settings, MODS) as c2:
                token2 = login(c2, other)
                assert c2.get(f"/m/discovery/bulk/{batch}/progress").status_code == 403
                url = f"/m/discovery/bulk/{batch}/cancel"
                assert c2.post(url, data={"csrf_token": token2}).status_code == 403

            async def confirm(db: Any) -> list[str]:
                found = list(
                    (
                        await db.execute(
                            select(NodeCandidate)
                            .where(NodeCandidate.batch == batch)
                            .order_by(NodeCandidate.line_no)
                        )
                    ).scalars()
                )
                await candidates.confirm_rows(db, found, user_id=found[0].created_by)
                return [str(r.status) for r in found]

            assert run(_db(settings, confirm)) == ["conflict", "added"]

            async def audited(db: Any) -> tuple[int, list[Any]]:
                node = await _node(db, 41)
                entries = await db.execute(
                    select(AuditLog.after).where(
                        AuditLog.action == "node.rename", AuditLog.object_id == str(node.id)
                    )
                )
                return node.site_id, list(entries.scalars())

            site_id, entries = run(_db(settings, audited))
            assert [e["display_name"] for e in entries] == ["K-VALIDA"]

            async def site(db: Any) -> str | None:
                return (await db.get(Site, site_id)).nemonico

            assert run(_db(settings, site)) == NEW_NEM
    finally:
        run(_db(settings, _drop_new_site))
        run(_db(settings, _clean))
        cleanup(settings)


def test_incomplete_or_repeated_console_cells_show_in_the_preview(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        admin = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, admin)
            rows = [
                IMPORT + ",credencial_servidor_consola",
                f"{NET}50,{NEM},K-SOLA,,,,,,alguna",
                f"{NET}51,,K-SINSITIO,,{SERVER},2094,,,",
                f"{NET}52,{NEM},K-CONSITIO,,{SERVER},2094,,,",
            ]
            res = c.post(
                "/m/discovery/bulk",
                data={"csrf_token": token, "mode": "nodes", "list": "\n".join(rows)},
            )
            page = c.get(res.headers["location"]).text
            assert "indique servidor y puerto" in page
            assert page.count("la piden varias filas") >= 2
    finally:
        run(_db(settings, _clean))
        cleanup(settings)
