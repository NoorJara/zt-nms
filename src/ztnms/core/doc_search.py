"""Full-text search over document pages (PostgreSQL, ARCHITECTURE section 3.3). No AI involved.

A query is parsed once per language configuration (``websearch_to_tsquery``: words, "quoted
phrases", ``or``, ``-exclusion``) and each page is matched with the configuration of its own
document language, so the GIN index serves every branch. Results are ranked pages with the
document, page number and highlighted fragments; filters narrow by applicability metadata.

Highlights come back from ``ts_headline`` wrapped in private-use markers and are split into
(text, hit) segments: templates escape every segment, so document text can never inject HTML.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

START, STOP = "", ""
_HEADLINE = (
    f"StartSel={START}, StopSel={STOP}, MaxFragments=3, MaxWords=35, MinWords=12, "
    f'FragmentDelimiter=" … "'
)
_HIGHLIGHT_ALL = f"StartSel={START}, StopSel={STOP}, HighlightAll=true"
PAGE_SIZE = 20

Segment = tuple[str, bool]


@dataclass(frozen=True, slots=True)
class SearchFilter:
    vendor: str = ""
    family: str = ""
    model: str = ""
    sw_version: str = ""
    doc_type: str = ""
    language: str = ""

    @classmethod
    def from_params(cls, params: dict[str, str]) -> SearchFilter:
        return cls(**{k: " ".join(str(params.get(k) or "").split())[:128] for k in cls.__slots__})

    def as_params(self) -> dict[str, str]:
        return {k: getattr(self, k) for k in self.__slots__ if getattr(self, k)}


@dataclass
class Hit:
    document_id: int
    title: str
    filename: str
    page_no: int
    label: str | None
    section: str | None
    ocr: bool
    rank: float
    vendor: str | None
    family: str | None
    model: str | None
    sw_version: str | None
    doc_type: str
    segments: list[Segment] = field(default_factory=list)


def segments(marked: str) -> list[Segment]:
    """``'a b c'`` -> ``[('a ', False), ('b', True), (' c', False)]``."""
    out: list[Segment] = []
    rest = marked
    while rest:
        start = rest.find(START)
        if start < 0:
            out.append((rest, False))
            break
        if start:
            out.append((rest[:start], False))
        stop = rest.find(STOP, start + 1)
        if stop < 0:
            out.append((rest[start + 1 :], True))
            break
        out.append((rest[start + 1 : stop], True))
        rest = rest[stop + 1 :]
    return [(t.replace(START, "").replace(STOP, ""), h) for t, h in out if t]


_QUERY = """
WITH q AS (
  SELECT websearch_to_tsquery('ztnms_english', :q) AS en,
         websearch_to_tsquery('ztnms_spanish', :q) AS es,
         websearch_to_tsquery('ztnms_simple', :q) AS si
), hits AS (
  SELECT p.id, p.document_id, p.page_no, p.label, p.title, p.ocr, p.text, p.ts_config,
         CASE p.ts_config WHEN 'ztnms_english'::regconfig THEN q.en
                          WHEN 'ztnms_spanish'::regconfig THEN q.es ELSE q.si END AS query,
         p.tsv
  FROM document_page p JOIN document d ON d.id = p.document_id, q
  WHERE ((p.ts_config = 'ztnms_english'::regconfig AND p.tsv @@ q.en)
      OR (p.ts_config = 'ztnms_spanish'::regconfig AND p.tsv @@ q.es)
      OR (p.ts_config = 'ztnms_simple'::regconfig AND p.tsv @@ q.si))
    {filters}
)
SELECT h.document_id, d.title, d.filename, h.page_no, h.label, h.title AS section, h.ocr,
       ts_rank_cd(h.tsv, h.query) AS rank,
       d.vendor, d.family, d.model, d.sw_version, d.doc_type,
       ts_headline(h.ts_config, translate(h.text, '<>', '\u2039\u203a'), h.query, :headline)
         AS headline,
       count(*) OVER () AS total
FROM hits h JOIN document d ON d.id = h.document_id
ORDER BY rank DESC, d.title, h.page_no
LIMIT :limit OFFSET :offset
"""


def _filters(f: SearchFilter) -> tuple[str, dict[str, Any]]:
    """SQL conditions on ``d`` (document). Matching is lenient where naming varies:
    family/model contain each other ("NE40E" ~ "NE40E / CX600"); software versions match by
    prefix in either direction ("V800R022" ~ "V800R022C00")."""
    sql: list[str] = []
    params: dict[str, Any] = {}
    if f.vendor:
        sql.append("lower(d.vendor) = lower(:vendor)")
        params["vendor"] = f.vendor
    for key in ("family", "model"):
        value = getattr(f, key)
        if value:
            sql.append(
                f"(d.{key} ILIKE '%' || :{key} || '%' OR :{key} ILIKE '%' || d.{key} || '%')"
            )
            params[key] = value
    if f.sw_version:
        sql.append(
            "(d.sw_version ILIKE :sw_version || '%' OR :sw_version ILIKE d.sw_version || '%')"
        )
        params["sw_version"] = f.sw_version
    if f.doc_type:
        sql.append("d.doc_type = :doc_type")
        params["doc_type"] = f.doc_type
    if f.language:
        sql.append("d.language = :language")
        params["language"] = f.language
    return "".join(f" AND {c}" for c in sql), params


async def search(
    db: AsyncSession, query: str, f: SearchFilter, *, page: int = 1, limit: int = PAGE_SIZE
) -> tuple[list[Hit], int]:
    query = query.strip()[:300]
    if not query:
        return [], 0
    where, params = _filters(f)
    rows = (
        await db.execute(
            text(_QUERY.replace("{filters}", where)),
            {
                "q": query,
                "headline": _HEADLINE,
                "limit": limit,
                "offset": (max(page, 1) - 1) * limit,
                **params,
            },
        )
    ).all()
    total = int(rows[0].total) if rows else 0
    hits = [
        Hit(r.document_id, r.title, r.filename, r.page_no, r.label, r.section, r.ocr,
            float(r.rank),
            r.vendor, r.family, r.model, r.sw_version, r.doc_type, segments(r.headline))
        for r in rows
    ]  # fmt: skip
    return hits, total


async def highlight_page(db: AsyncSession, page_id: int, query: str) -> list[Segment] | None:
    """Whole page text with every match of ``query`` marked (page view coming from a search)."""
    row = (
        await db.execute(
            text(
                "SELECT ts_headline(ts_config, translate(text, '<>', '\u2039\u203a'), "
                "websearch_to_tsquery(ts_config, :q), :o) "
                "FROM document_page WHERE id = :id"
            ),
            {"q": query[:300], "o": _HIGHLIGHT_ALL, "id": page_id},
        )
    ).first()
    return segments(row[0]) if row and row[0] else None


async def count_for(db: AsyncSession, f: SearchFilter) -> int:
    """Documents with extracted text that apply to the filter (node page link)."""
    where, params = _filters(f)
    row = (
        await db.execute(
            text(
                # `where` holds only fixed conditions from _filters(); values are bound params.
                "SELECT count(*) FROM document d "  # noqa: S608
                f"WHERE d.extract_status IN ('done', 'ocr'){where}"
            ),
            params,
        )
    ).first()
    return int(row[0]) if row else 0


async def documents_for(db: AsyncSession, f: SearchFilter, limit: int = 200) -> list[Any]:
    """Documents that apply to the filter (listed when there is no text query)."""
    where, params = _filters(f)
    rows = await db.execute(
        text(
            # `where` holds only fixed conditions from _filters(); values are bound params.
            "SELECT d.id, d.title, d.filename, d.vendor, d.family, d.model, d.sw_version, "  # noqa: S608
            f"d.doc_type, d.pages FROM document d WHERE true{where} ORDER BY d.title LIMIT :limit"
        ),
        {**params, "limit": limit},
    )
    return list(rows.all())
