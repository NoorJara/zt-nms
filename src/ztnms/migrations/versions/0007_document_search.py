"""Core: full-text search over document pages (PostgreSQL tsvector + GIN, M3).

Text search configurations ztnms_english / ztnms_spanish / ztnms_simple = the built-in ones plus
``unaccent`` (a search for "configuracion" finds "configuración"). Each page stores the
configuration of its document's language (``ts_config``) and a generated ``tsv`` column (GIN).

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONFIGS = (
    ("ztnms_english", "english", "english_stem"),
    ("ztnms_spanish", "spanish", "spanish_stem"),
    ("ztnms_simple", "simple", "simple"),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    for name, base, stem in CONFIGS:
        op.execute(f"CREATE TEXT SEARCH CONFIGURATION {name} (COPY = pg_catalog.{base})")
        op.execute(
            f"ALTER TEXT SEARCH CONFIGURATION {name} "
            f"ALTER MAPPING FOR hword, hword_part, word WITH unaccent, {stem}"
        )
    op.execute(
        "ALTER TABLE document_page "
        "ADD COLUMN ts_config regconfig NOT NULL DEFAULT 'ztnms_simple'::regconfig"
    )
    op.execute(
        "UPDATE document_page p SET ts_config = CASE d.language "
        "WHEN 'en' THEN 'ztnms_english'::regconfig WHEN 'es' THEN 'ztnms_spanish'::regconfig "
        "ELSE 'ztnms_simple'::regconfig END FROM document d WHERE d.id = p.document_id"
    )
    # '<' and '>' become U+2039/U+203A: otherwise the parser takes CLI placeholders such as
    # "<interface-type>" for markup tags and drops the words inside them (see core.doc_search).
    op.execute(
        "ALTER TABLE document_page ADD COLUMN tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector(ts_config, translate(text, '<>', '\u2039\u203a'))) STORED"
    )
    op.execute("CREATE INDEX ix_document_page_tsv ON document_page USING gin (tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_document_page_tsv")
    op.execute("ALTER TABLE document_page DROP COLUMN IF EXISTS tsv")
    op.execute("ALTER TABLE document_page DROP COLUMN IF EXISTS ts_config")
    for name, _base, _stem in CONFIGS:
        op.execute(f"DROP TEXT SEARCH CONFIGURATION IF EXISTS {name}")
