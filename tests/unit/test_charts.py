"""SVG charts: valid XML, escaped text, no inline styles, sensible behaviour on odd data."""

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta

from ztnms.core import charts
from ztnms.core.series import Point, StatusPoint

END = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
START = END - timedelta(hours=1)


def pts(values: list[float], step_s: int = 60) -> list[Point]:
    return [
        Point(START + timedelta(seconds=i * step_s), v, v - 1, v + 1) for i, v in enumerate(values)
    ]


def parse(svg: str) -> ET.Element:
    return ET.fromstring(svg)  # noqa: S314 - our own output, in a test


def test_line_chart_is_valid_svg_with_a_path_and_a_band() -> None:
    svg = str(
        charts.line_chart([charts.Series("cpu", pts([10, 20, 15, 30]))], START, END, unit="%")
    )
    root = parse(svg)
    assert root.tag.endswith("svg")
    assert 'class="chart-line series-0"' in svg
    assert "chart-band" in svg  # min/max of aggregated points
    assert " style=" not in svg  # the CSP forbids inline styles


def test_names_and_titles_are_escaped() -> None:
    evil = '<script>alert(1)</script>"&'
    svg = str(charts.line_chart([charts.Series(evil, pts([1, 2]))], START, END, title=evil))
    assert "<script>" not in svg
    parse(svg)
    assert "<script>" not in str(charts.legend([charts.Series(evil, pts([1]))]))
    strip = str(
        charts.state_strip([StatusPoint(START, evil)], START, END, frozenset({"up"}), title=evil)
    )
    assert "<script>" not in strip
    parse(strip)


def test_empty_single_point_and_constant_series() -> None:
    assert "sin datos" in str(charts.line_chart([], START, END))
    assert "sin datos" in str(charts.line_chart([charts.Series("x", [])], START, END))
    one = str(charts.line_chart([charts.Series("x", [Point(START, 5.0)])], START, END))
    parse(one)
    assert "<circle" in one  # a lone point is drawn, not a zero-length line
    flat = str(charts.line_chart([charts.Series("x", pts([7, 7, 7]))], START, END))
    parse(flat)
    assert "nan" not in flat.lower()


def test_gaps_break_the_line() -> None:
    a = pts([1, 2, 3], 60)
    b = [Point(p.at + timedelta(minutes=30), p.value) for p in a]  # a long silence in between
    svg = str(charts.line_chart([charts.Series("x", a + b)], START, END))
    assert len(re.findall(r'class="chart-line', svg)) == 2  # two segments, no false connection


def test_scale_turns_octets_into_bits() -> None:
    svg = str(
        charts.line_chart(
            [charts.Series("in", pts([1000, 2000]))], START, END, unit="bit/s", scale=8
        )
    )
    assert "k" in svg  # 8000-16000 bit/s are labelled in kilo


def test_state_strip_colours_and_text() -> None:
    states = [
        StatusPoint(START, "up"),
        StatusPoint(START + timedelta(minutes=20), "down"),
        StatusPoint(START + timedelta(minutes=40), "up"),
    ]
    svg = str(charts.state_strip(states, START, END, frozenset({"up"})))
    parse(svg)
    assert svg.count("state-ok") == 2
    assert svg.count("state-bad") == 1
    assert ">down<" in svg  # the state is written, not only coloured
    assert "sin cambios" in str(charts.state_strip([], START, END, frozenset()))


def test_ticks_and_human() -> None:
    assert charts.nice_ticks(0, 100)[0] == 0
    assert charts.nice_ticks(0, 100)[-1] >= 100
    assert charts.nice_ticks(5, 5)[0] < 5 < charts.nice_ticks(5, 5)[-1]
    assert charts.human(1500, "bit/s") == "1.5 kbit/s"
    assert charts.human(0) == "0"
    assert charts.human(2_500_000_000, "B") == "2.5 GB"
