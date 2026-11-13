"""Read an uploaded ``.xlsx`` safely (M8). The bytes are parsed in memory and never written to disk.

Defences: only real OOXML zip files, a cap on the size and on the uncompressed size (zip bombs), no
macros (``.xlsm`` is refused), ``read_only`` + ``data_only`` (no formulas evaluated, no external
links followed), ``defusedxml`` (openpyxl uses it when installed: checked at import), a row cap, and
every cell converted to plain text. Spreadsheet formulas typed as text are NOT interpreted anywhere.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import defusedxml  # type: ignore[import-untyped]  # noqa: F401 - openpyxl then parses XML safely
import openpyxl

MAX_UNCOMPRESSED_FACTOR = 40  # uncompressed size may be at most this many times the upload cap
MAX_COLUMNS = 60


class XlsxError(ValueError):
    """The workbook cannot be used (message in Spanish, safe to show)."""


@dataclass(frozen=True, slots=True)
class Sheet:
    name: str
    columns: list[str]
    rows: list[list[str]]
    sha256: str
    size_bytes: int


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def read_workbook(data: bytes, *, max_bytes: int, max_rows: int, sheet: str = "") -> Sheet:
    """Header + data rows of one sheet (the first one unless ``sheet`` names another)."""
    if not openpyxl.DEFUSEDXML:  # never parse untrusted XML with the unsafe parser
        raise XlsxError("Importación de Excel desactivada: falta la defensa contra XML malicioso.")
    if len(data) > max_bytes:
        raise XlsxError(f"El archivo supera {max_bytes // (1024 * 1024)} MB.")
    if not data.startswith(b"PK"):
        raise XlsxError("No es un archivo .xlsx (Excel moderno).")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            if "[Content_Types].xml" not in names or not any(
                n.startswith("xl/worksheets/") for n in names
            ):
                raise XlsxError("No es un libro de Excel (.xlsx) válido.")
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise XlsxError("El libro contiene macros: guárdelo como .xlsx sin macros.")
            if sum(i.file_size for i in zf.infolist()) > max_bytes * MAX_UNCOMPRESSED_FACTOR:
                raise XlsxError("El libro descomprimido es demasiado grande.")
    except zipfile.BadZipFile:
        raise XlsxError("El archivo está dañado o no es un .xlsx.") from None
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise XlsxError("No se pudo leer el libro de Excel.") from exc
    try:
        names = wb.sheetnames
        if not names:
            raise XlsxError("El libro no tiene hojas.")
        title = sheet if sheet in names else names[0]
        ws = wb[title]
        iterator = ws.iter_rows(values_only=True)
        header_row: tuple[Any, ...] | None = None
        for header_row in iterator:
            if any(_text(c) for c in header_row):
                break
        else:
            raise XlsxError("La hoja está vacía.")
        columns = [_text(c) for c in header_row]
        while columns and not columns[-1]:
            columns.pop()
        if not columns:
            raise XlsxError("La primera fila (encabezados) está vacía.")
        if len(columns) > MAX_COLUMNS:
            raise XlsxError(f"Demasiadas columnas ({len(columns)}); máximo {MAX_COLUMNS}.")
        rows: list[list[str]] = []
        for raw in iterator:
            cells = [_text(c) for c in raw[: len(columns)]]
            if not any(cells):
                continue
            cells += [""] * (len(columns) - len(cells))
            rows.append(cells)
            if len(rows) > max_rows:
                raise XlsxError(f"Demasiadas filas; máximo {max_rows} por carga.")
        if not rows:
            raise XlsxError("La hoja solo tiene encabezados: no hay filas para importar.")
    finally:
        wb.close()
    return Sheet(
        name=title,
        columns=columns,
        rows=rows,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


def sheet_names(data: bytes) -> list[str]:
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()
