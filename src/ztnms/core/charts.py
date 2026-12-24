"""Server-rendered SVG charts for the data view (ADR-035 D2): no JavaScript library, nothing to
load, and compatible with the strict CSP (colours come from CSS classes, never ``style=``).

Everything that came from the database or a device is escaped. The functions return ``Markup`` so
templates can print them as they are."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from itertools import pairwise

from markupsafe import Markup

from ztnms.core.series import Point, StatusPoint
from ztnms.i18n import translate_text as _t

W, H = 640, 170
ML, MR, MT, MB = 56, 12, 10, 24  # margins (left has room for the y labels)
PLOT_W, PLOT_H = W - ML - MR, H - MT - MB
MAX_SERIES = 6


@dataclass(frozen=True, slots=True)
class Series:
    name: str
    points: Sequence[Point]


def nice_ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    """Round tick values covering [lo, hi]."""
    if not math.isfinite(lo) or not math.isfinite(hi):
        return [0.0, 1.0]
    if hi <= lo:
        pad = abs(lo) * 0.1 or 1.0
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.floor(lo / step) * step
    ticks: list[float] = []
    v = first
    while v <= hi + step * 0.999 and len(ticks) < 12:
        ticks.append(round(v, 10))
        v += step
    return ticks


def human(value: float, unit: str = "") -> str:
    """12 345 678 -> '12.3 M'; used for axes and tables."""
    a = abs(value)
    for factor, prefix in ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k")):
        if a >= factor:
            return f"{value / factor:.3g} {prefix}{unit}".strip()
    return f"{value:.3g} {unit}".strip() if a >= 0.01 or a == 0 else f"{value:.2e} {unit}".strip()


def _x_label(t: datetime, span: timedelta) -> str:
    return t.strftime("%H:%M") if span <= timedelta(days=2) else t.strftime("%d/%m")


def _empty(message: str) -> Markup:
    return Markup(  # noqa: S704 - the text is escaped
        f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(message)}">'
        f'<rect class="chart-bg" x="0" y="0" width="{W}" height="{H}"/>'
        f'<text class="chart-empty" x="{W / 2}" y="{H / 2}" text-anchor="middle">'
        f"{escape(message)}</text>"
        "</svg>"
    )


def line_chart(
    series: Sequence[Series],
    start: datetime,
    end: datetime,
    *,
    unit: str = "",
    title: str = "",
    scale: float = 1.0,
    zero_based: bool = False,
) -> Markup:
    """Lines (and the min-max band of aggregated points) for up to ``MAX_SERIES`` series.

    ``scale`` multiplies the values (e.g. 8 to show octets/s as bit/s)."""
    series = [s for s in series[:MAX_SERIES] if s.points]
    if not series:
        return _empty("sin datos en este período")
    span = end - start
    total = max(span.total_seconds(), 1.0)
    values = [p.value * scale for s in series for p in s.points]
    values += [p.low * scale for s in series for p in s.points if p.low is not None]
    values += [p.high * scale for s in series for p in s.points if p.high is not None]
    lo, hi = min(values), max(values)
    if zero_based:
        lo = min(lo, 0.0)
    ticks = nice_ticks(lo, hi)
    y0, y1 = ticks[0], ticks[-1]
    if y1 == y0:
        y1 = y0 + 1

    def x(t: datetime) -> float:
        return ML + PLOT_W * min(max((t - start).total_seconds() / total, 0.0), 1.0)

    def y(v: float) -> float:
        return MT + PLOT_H * (1 - (v - y0) / (y1 - y0))

    parts = [
        f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" '
        f'aria-label="{escape(title or "gráfico")}">',
        f'<rect class="chart-bg" x="{ML}" y="{MT}" width="{PLOT_W}" height="{PLOT_H}"/>',
    ]
    for tv in ticks:
        gy = f"{y(tv):.1f}"
        parts.append(f'<line class="chart-grid" x1="{ML}" x2="{ML + PLOT_W}" y1="{gy}" y2="{gy}"/>')
        parts.append(
            f'<text class="chart-label" x="{ML - 6}" y="{y(tv) + 4:.1f}" text-anchor="end">'
            f"{escape(human(tv, unit))}</text>"
        )
    for i in range(5):
        t = start + span * (i / 4)
        parts.append(
            f'<text class="chart-label" x="{x(t):.1f}" y="{H - 6}" text-anchor="middle">'
            f"{escape(_x_label(t, span))}</text>"
        )
    for idx, s in enumerate(series):
        pts = sorted(s.points, key=lambda p: p.at)
        gaps = [(b.at - a.at).total_seconds() for a, b in pairwise(pts)]
        gap_limit = (sorted(gaps)[len(gaps) // 2] * 3) if gaps else 0.0
        cls = f"series-{idx % MAX_SERIES}"
        segments: list[list[Point]] = [[]]
        for i, p in enumerate(pts):
            if i and gap_limit and (p.at - pts[i - 1].at).total_seconds() > gap_limit:
                segments.append([])
            segments[-1].append(p)
        for seg in segments:
            if len(seg) >= 2 and all(p.low is not None and p.high is not None for p in seg):
                upper = [f"{x(p.at):.1f},{y(p.high * scale):.1f}" for p in seg]  # type: ignore[operator]
                lower = [f"{x(p.at):.1f},{y(p.low * scale):.1f}" for p in reversed(seg)]  # type: ignore[operator]
                parts.append(
                    f'<polygon class="chart-band {cls}" points="{" ".join(upper + lower)}"/>'
                )
            if len(seg) == 1:
                parts.append(
                    f'<circle class="chart-dot {cls}" cx="{x(seg[0].at):.1f}" '
                    f'cy="{y(seg[0].value * scale):.1f}" r="2.5"/>'
                )
            else:
                d = "M" + " L".join(f"{x(p.at):.1f},{y(p.value * scale):.1f}" for p in seg)
                parts.append(f'<path class="chart-line {cls}" d="{d}"/>')
    parts.append("</svg>")
    return Markup("".join(parts))  # noqa: S704 - every dynamic piece above is escaped or numeric


def legend(series: Sequence[Series]) -> Markup:
    items = "".join(
        f'<span class="legend-item"><i class="swatch series-{i % MAX_SERIES}"></i>'
        f"{escape(s.name)}</span>"
        for i, s in enumerate(series[:MAX_SERIES])
    )
    return Markup(f'<div class="chart-legend">{items}</div>')  # noqa: S704


def state_strip(
    points: Sequence[StatusPoint],
    start: datetime,
    end: datetime,
    healthy: frozenset[str],
    *,
    title: str = "estado",
) -> Markup:
    """A coloured bar of the states an item went through (colour AND text: never colour alone)."""
    if not points:
        return _empty("sin cambios de estado registrados")
    total = max((end - start).total_seconds(), 1.0)
    bar_h = 22
    parts = [
        f'<svg class="chart chart-strip" viewBox="0 0 {W} {bar_h + 22}" role="img" '
        f'aria-label="{escape(title)}">'
    ]
    pts = sorted(points, key=lambda p: p.at)
    for i, p in enumerate(pts):
        t0 = max(p.at, start)
        t1 = pts[i + 1].at if i + 1 < len(pts) else end
        x0 = ML + PLOT_W * min(max((t0 - start).total_seconds() / total, 0.0), 1.0)
        x1 = ML + PLOT_W * min(max((t1 - start).total_seconds() / total, 0.0), 1.0)
        width = max(x1 - x0, 1.0)
        cls = "state-ok" if p.value in healthy else "state-bad"
        parts.append(
            f'<rect class="{cls}" x="{x0:.1f}" y="4" width="{width:.1f}" height="{bar_h}"/>'
        )
        if width > 46:
            parts.append(
                f'<text class="state-text" x="{x0 + width / 2:.1f}" y="{4 + bar_h / 2 + 4}" '
                f'text-anchor="middle">{escape(p.value[:14])}</text>'
            )
    span = end - start
    for i in range(5):
        t = start + span * (i / 4)
        xp = ML + PLOT_W * (i / 4)
        parts.append(
            f'<text class="chart-label" x="{xp:.1f}" y="{bar_h + 18}" text-anchor="middle">'
            f"{escape(_x_label(t, span))}</text>"
        )
    parts.append("</svg>")
    return Markup("".join(parts))  # noqa: S704


STATE_H = 28


def _clock(t: datetime) -> str:
    return t.strftime("%H:%M:%S")


def state_history(
    points: Sequence[StatusPoint],
    start: datetime,
    end: datetime,
    healthy: frozenset[str],
    *,
    last_seen: datetime | None,
    interval_s: int,
    title: str = "estado",
) -> tuple[Markup, Markup]:
    """History of an enum state: the SVG and its legend.

    Only state CHANGES are stored, so a state lasts from its change to the last reading
    (``last_seen``). Time before the first reading and after the last one (beyond twice the
    interval) is drawn as «sin muestras», never as a state. A single reading is a dot.
    Colour is never the only cue: every state is named in the legend and in a tooltip."""
    pts = sorted(points, key=lambda p: p.at)
    total = max((end - start).total_seconds(), 1.0)
    tol = timedelta(seconds=max(2 * interval_s, 120))

    def x(t: datetime) -> float:
        return ML + PLOT_W * min(max((t - start).total_seconds() / total, 0.0), 1.0)

    # (kind, t0, t1, state, dot)
    spans: list[tuple[str, datetime, datetime, str, bool]] = []
    cursor = start
    if pts and pts[0].at > start:
        spans.append(("gap", start, pts[0].at, "", False))
        cursor = pts[0].at
    for i, p in enumerate(pts):
        nxt = pts[i + 1].at if i + 1 < len(pts) else None
        t0 = max(p.at, start)
        t1 = nxt if nxt is not None else max(last_seen or p.at, p.at)
        if t1 < start:
            continue
        single = nxt is None and (t1 - t0) < timedelta(seconds=max(1.5 * interval_s, 60))
        spans.append(("state", t0, max(t1, t0), p.value, single))
        cursor = max(t1, t0)
    if not spans:
        spans.append(("gap", start, end, "", False))
    elif end - cursor > tol:
        spans.append(("gap", cursor, end, "", False))

    parts = [
        f'<svg class="chart chart-strip" viewBox="0 0 {W} {STATE_H + 30}" role="img" '
        f'aria-label="{escape(title)}">',
        f'<rect class="chart-bg" x="{ML}" y="4" width="{PLOT_W}" height="{STATE_H}"/>',
    ]
    seen: list[str] = []
    for kind, t0, t1, state, dot in spans:
        x0, x1 = x(t0), x(t1)
        width = x1 - x0
        if kind == "gap":
            tip = f"Sin muestras de {_clock(t0)} a {_clock(t1)} UTC"
            parts.append(
                f'<rect class="state-gap" x="{x0:.1f}" y="4" width="{max(width, 1):.1f}" '
                f'height="{STATE_H}"><title>{escape(tip)}</title></rect>'
            )
            if width > 90:
                parts.append(
                    f'<text class="state-gap-text" x="{x0 + width / 2:.1f}" '
                    f'y="{4 + STATE_H / 2 + 4}" text-anchor="middle">sin muestras</text>'
                )
            continue
        if state not in seen:
            seen.append(state)
        cls = "state-ok" if state in healthy else "state-bad"
        tip = f"{state.capitalize()} · {_clock(t0)}" + ("" if dot else f" a {_clock(t1)}") + " UTC"
        if dot or width < 8:
            cx = min(max(x0, ML + 8), ML + PLOT_W - 8)
            parts.append(
                f'<circle class="state-dot {cls}" cx="{cx:.1f}" cy="{4 + STATE_H / 2}" r="8">'
                f"<title>{escape(tip)}</title></circle>"
            )
            continue
        parts.append(
            f'<rect class="{cls}" x="{x0:.1f}" y="4" width="{width:.1f}" height="{STATE_H}">'
            f"<title>{escape(tip)}</title></rect>"
        )
        if width > 70:
            parts.append(
                f'<text class="state-text" x="{x0 + width / 2:.1f}" y="{4 + STATE_H / 2 + 4}" '
                f'text-anchor="middle">{escape(state.capitalize()[:14])}</text>'
            )
    span = end - start
    for i in range(5):
        t = start + span * (i / 4)
        parts.append(
            f'<text class="chart-label" x="{x(t):.1f}" y="{STATE_H + 22}" text-anchor="middle">'
            f"{escape(_x_label(t, span))}</text>"
        )
    parts.append("</svg>")

    items = []
    for state in seen:
        ok = state in healthy
        items.append(
            f'<li><i class="swatch {"sw-ok" if ok else "sw-bad"}"></i>'
            f"<strong>{escape(state.capitalize())}</strong> "
            '<span class="muted">'
            + _t("estado esperado" if ok else "estado no esperado")
            + "</span></li>"
        )
    items.append(
        f'<li><i class="swatch sw-gap"></i><strong>{_t("Sin muestras")}</strong> '
        '<span class="muted">'
        + _t("no hubo lectura (antes de activar o sin respuesta); no es un estado")
        + "</span></li>"
    )
    items.append(
        f'<li><i class="swatch sw-dot"></i><strong>{_t("Punto")}</strong> '
        f'<span class="muted">{_t("una sola lectura en ese momento")}</span></li>'
    )
    legend_html = f'<ul class="state-legend">{"".join(items)}</ul>'
    return Markup("".join(parts)), Markup(legend_html)  # noqa: S704 - escaped above
