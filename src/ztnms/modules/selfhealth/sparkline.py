"""Tiny inline SVG sparklines for the last 30 minutes (no JavaScript, no external library)."""

from __future__ import annotations

from collections.abc import Sequence

from markupsafe import Markup, escape
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.i18n import translate_text as _t

W, H, PAD = 140, 34, 3
WINDOW_MIN = 30


def svg(values: Sequence[float], *, label: str, unit: str = "") -> Markup:
    """A polyline of ``values`` (oldest first). Fewer than two points: an honest empty box."""
    safe = escape(_t(label))
    unit = str(escape(unit))
    if len(values) < 2:
        return Markup(  # noqa: S704 - only numbers and the escaped label go in
            f'<svg class="spark" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="{safe}: {_t("sin datos")}"><text x="4" y="{H // 2 + 4}" class="spark-na">'
            f"{_t('sin datos')}</text></svg>"
        )
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = (W - 2 * PAD) / (len(values) - 1)
    pts = " ".join(
        f"{PAD + i * step:.1f},{H - PAD - (v - lo) / span * (H - 2 * PAD):.1f}"
        for i, v in enumerate(values)
    )
    last = values[-1]
    return Markup(  # noqa: S704 - only numbers and the escaped label/unit go in
        f'<svg class="spark" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
        f'aria-label="{safe}: {_t("últimos")} {WINDOW_MIN} min, {_t("mín.")} {lo:g}{unit}, '
        f'{_t("máx.")} {hi:g}{unit}, {_t("actual")} {last:g}{unit}"><title>{safe}: '
        f"{_t('mín.')} {lo:g}{unit} · {_t('máx.')} {hi:g}{unit} · {_t('actual')} {last:g}{unit}"
        f'</title><polyline points="{pts}" fill="none" stroke="currentColor" '
        f'stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    )


async def last_points(db: AsyncSession, metric_key: str, *, n: int = 30) -> list[float]:
    """The last ``n`` samples (at most ``WINDOW_MIN`` min) of an internal metric, oldest first."""
    rows = (
        await db.execute(
            text(
                "SELECT s.value FROM sample s JOIN catalog_item c ON c.id = s.item_id "
                "JOIN node n ON n.id = c.node_id "
                "WHERE n.origin = 'internal' AND c.metric_key = :k "
                "AND s.time > now() - make_interval(mins => :w) ORDER BY s.time DESC LIMIT :n"
            ),
            {"k": metric_key, "w": WINDOW_MIN, "n": n},
        )
    ).all()
    return [float(v) for (v,) in reversed(rows)]
