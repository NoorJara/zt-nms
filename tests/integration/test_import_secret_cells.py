"""A2-02: the cells of a credential-looking column are never kept nor shown (ADR-037 D4)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import candidates
from ztnms.core.db import create_session_factory
from ztnms.core.models import ImportUpload
from ztnms.core.xlsx_reader import Sheet

MARKER = "MARCADOR-SECRETO-UNICO-7731"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)
    yield f
    async with f() as db:
        await db.execute(delete(ImportUpload).where(ImportUpload.sha256 == "a2-02"))
        await db.commit()


async def test_a_credential_column_is_not_stored_in_the_staged_upload(
    fac: async_sessionmaker[AsyncSession],
) -> None:
    sheet = Sheet(
        name="hoja",
        columns=["ip_gestion", "sitio", "Contraseña", "snmp community", "nombre"],
        rows=[
            ["198.18.9.1", "TXV01", MARKER, f"{MARKER}-c", "CSG-1"],
            ["198.18.9.2", "TXV02", f"{MARKER}-2", "", "CSG-2"],
        ],
        sha256="a2-02",
        size_bytes=10,
    )
    async with fac() as db:
        upload_id = await candidates.stage_upload(db, sheet, user_id=None)
        await db.commit()
    async with fac() as db:
        raw = (
            await db.execute(
                text("SELECT rows::text, columns::text FROM import_upload WHERE id = :i"),
                {"i": upload_id},
            )
        ).one()
        assert MARKER not in raw[0] + raw[1]
        up = await db.get(ImportUpload, upload_id)
        assert up is not None
        assert [[*r[:2], r[4]] for r in up.rows] == [
            ["198.18.9.1", "TXV01", "CSG-1"],
            ["198.18.9.2", "TXV02", "CSG-2"],
        ]  # the rest of the columns is untouched
        assert candidates.secret_columns(up.columns) == ["Contraseña", "snmp community"]
