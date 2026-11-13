"""The Excel reader (M8): safe on hostile files, plain text out, never writes anything."""

import io
import zipfile
from datetime import date, datetime

import openpyxl
import pytest

from ztnms.core import xlsx_reader as xr

BIG = 10 * 1024 * 1024


def book(rows: list[list[object]], title: str = "Hoja1") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = title
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def read(data: bytes, **kw: object) -> xr.Sheet:
    return xr.read_workbook(data, max_bytes=BIG, max_rows=1000, **kw)  # type: ignore[arg-type]


def test_reads_header_rows_and_converts_everything_to_text() -> None:
    data = book(
        [
            ["ip", "nombre", "lat", "fecha", "n", "ok"],
            ["198.18.0.1", "r1", -33.45, datetime(2026, 1, 2, 3, 4, 5), 7.0, True],
            [None, None, None, None, None, None],  # empty line: skipped
            ["198.18.0.2", "=1+1", 1.5, date(2026, 5, 6), None],  # short row, formula-looking text
        ]
    )
    sheet = read(data)
    assert sheet.columns == ["ip", "nombre", "lat", "fecha", "n", "ok"]
    assert sheet.rows[0] == ["198.18.0.1", "r1", "-33.45", "2026-01-02 03:04:05", "7", "1"]
    assert sheet.rows[1][1] == ""  # a formula is never evaluated (no cached value: empty)
    assert len(sheet.rows[1]) == 6  # padded
    assert len(sheet.sha256) == 64
    assert sheet.size_bytes == len(data)


def test_picks_a_sheet_and_skips_leading_blank_rows() -> None:
    wb = openpyxl.Workbook()
    first = wb.active
    assert first is not None
    first.title = "a"
    first.append(["x"])
    first.append(["1"])
    second = wb.create_sheet("b")
    second.append([None, None])
    second.append(["ip", "pop"])
    second.append(["198.18.0.1", "ZM982"])
    out = io.BytesIO()
    wb.save(out)
    sheet = read(out.getvalue(), sheet="b")
    assert (sheet.name, sheet.columns, sheet.rows) == (
        "b",
        ["ip", "pop"],
        [["198.18.0.1", "ZM982"]],
    )
    assert read(out.getvalue()).name == "a"  # default: the first sheet


def test_refuses_what_is_not_a_clean_workbook() -> None:
    with pytest.raises(xr.XlsxError, match="No es un archivo"):
        read(b"id,ip\n1,2\n")
    with pytest.raises(xr.XlsxError):
        read(b"PK\x03\x04garbage")  # looks like a zip, is not
    with pytest.raises(xr.XlsxError, match="MB"):
        xr.read_workbook(book([["a"], ["b"]]), max_bytes=100, max_rows=10)
    with pytest.raises(xr.XlsxError, match="filas"):
        xr.read_workbook(book([["a"]] + [[str(i)] for i in range(20)]), max_bytes=BIG, max_rows=10)
    with pytest.raises(xr.XlsxError, match="solo tiene encabezados"):
        read(book([["ip", "pop"]]))
    with pytest.raises(xr.XlsxError, match="vacía"):
        read(book([[None, None]]))
    with pytest.raises(xr.XlsxError, match="columnas"):
        read(book([[f"c{i}" for i in range(61)], [str(i) for i in range(61)]]))


def test_refuses_macros_and_zip_bombs() -> None:
    plain = book([["ip"], ["198.18.0.1"]])
    with zipfile.ZipFile(io.BytesIO(plain)) as src:
        parts = {n: src.read(n) for n in src.namelist()}
    macro = io.BytesIO()
    with zipfile.ZipFile(macro, "w") as zf:
        for n, b in parts.items():
            zf.writestr(n, b)
        zf.writestr("xl/vbaProject.bin", b"\x00" * 10)
    with pytest.raises(xr.XlsxError, match="macros"):
        read(macro.getvalue())
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, b in parts.items():
            zf.writestr(n, b)
        zf.writestr("xl/worksheets/sheet99.xml", b"0" * (60 * 1024 * 1024))  # tiny when zipped
    assert len(bomb.getvalue()) < 200_000
    with pytest.raises(xr.XlsxError, match="descomprimido"):
        xr.read_workbook(bomb.getvalue(), max_bytes=1024 * 1024, max_rows=10)


def test_safe_xml_parser_is_active() -> None:
    assert openpyxl.DEFUSEDXML is True
