"""Bulk list parsing: header optional, separators, comments, limits."""

import pytest

from ztnms.core import candidates as cand


def test_positional_list_without_header() -> None:
    rows = cand.parse_rows("10.0.0.1\n# comentario\n\n10.0.0.2,pe2,Norte,PE,Huawei,NE40E,red-v3\n")
    assert rows[0] == (1, {"ip": "10.0.0.1"})
    assert rows[1][1] == {
        "ip": "10.0.0.2",
        "nombre": "pe2",
        "sitio": "Norte",
        "rol": "PE",
        "vendor": "Huawei",
        "modelo": "NE40E",
        "perfil": "red-v3",
    }


def test_header_with_aliases_any_order_and_semicolons() -> None:
    rows = cand.parse_rows("﻿IP;Site;Hostname;Model\n10.0.0.1;Sur;agg1;ATN 910C\n")
    assert rows == [(2, {"ip": "10.0.0.1", "sitio": "Sur", "nombre": "agg1", "modelo": "ATN 910C"})]


def test_tab_separated() -> None:
    assert cand.parse_rows("ip\tsitio\n10.0.0.1\tSur\n")[0][1] == {"ip": "10.0.0.1", "sitio": "Sur"}


def test_unknown_column_and_empty_and_too_long() -> None:
    with pytest.raises(cand.CandidateError, match="desconocida"):
        cand.parse_rows("ip,comunidad\n10.0.0.1,public\n")
    with pytest.raises(cand.CandidateError, match="vacía"):
        cand.parse_rows("\n# nada\n")
    with pytest.raises(cand.CandidateError, match="Demasiadas"):
        cand.parse_rows("\n".join(f"10.0.{i // 250}.{i % 250 + 1}" for i in range(5001)))


# --- coordinates and pasted lists (the import of POPs) -------------------------------------


def test_coordinates_in_a_sheet_are_read_leniently_and_checked() -> None:
    assert cand.parse_coords("-33,45", "-70,66") == (-33.45, -70.66, [])  # decimal comma
    assert cand.parse_coords(" -33.45 ", "\u221270.66") == (-33.45, -70.66, [])  # unicode minus
    assert cand.parse_coords("", "") == (None, None, [])  # coordinates are optional
    from ztnms.core.pops import PopError

    for bad in (("95", "-70"), ("-33", ""), ("", "-70"), ("-33", "200")):
        with pytest.raises((PopError, ValueError)):
            cand.parse_coords(*bad)
    with pytest.raises(ValueError, match="could not convert"):
        cand.parse_coords("abc", "-70")


def test_a_valid_point_outside_chile_only_adds_a_note() -> None:
    lat, lon, notes = cand.parse_coords("-70.6", "-33.4")  # swapped
    assert (lat, lon) == (-70.6, -33.4)
    assert len(notes) == 1
    assert "invertidas" in notes[0]
    _, _, notes = cand.parse_coords("33.4", "-70.6")  # the minus sign of the latitude is missing
    assert "signo menos" in notes[0]
    assert cand.parse_coords("-27.1", "-109.4")[2] == []  # Easter Island is Chile
    assert cand.parse_coords("-53.1", "-70.9")[2] == []  # Punta Arenas


def test_a_pasted_list_with_a_header_becomes_a_sheet() -> None:
    sheet = cand.sheet_from_text("pop;lat;lon\nFS764;-33,4;-70,6\nFS765;;\n")
    assert sheet.columns == ["pop", "lat", "lon"]
    assert sheet.rows == [["FS764", "-33,4", "-70,6"], ["FS765", "", ""]]
    assert len(sheet.sha256) == 64
    with __import__("pytest").raises(cand.CandidateError):
        cand.sheet_from_text("pop;lat;lon")  # a header and no data


def test_the_headers_of_a_pop_export_are_recognised() -> None:
    cols = [
        "POP",
        "Nombre del POP",
        "Tipo",
        "Región",
        "Comuna",
        "Dirección del POP",
        "Latitud",
        "Longitud",
        "Nodos",
    ]
    guess = cand.guess_mapping(cols)
    assert {t: cols[i] for t, i in guess.items()} == {
        "pop": "POP", "pop_nombre": "Nombre del POP", "tipo": "Tipo", "region": "Región",
        "comuna": "Comuna", "direccion": "Dirección del POP", "lat": "Latitud", "lon": "Longitud",
    }  # fmt: skip


def test_pop_is_the_mnemonic_column_and_old_lists_still_parse() -> None:
    rows = cand.parse_rows("ip,pop,lat,lon\n10.0.0.1,FS764,-33.4,-70.6\n")
    assert rows == [(2, {"ip": "10.0.0.1", "sitio": "FS764", "lat": "-33.4", "lon": "-70.6"})]
    old = cand.parse_rows("10.0.0.1,pe1,Sitio Norte,PE,Huawei,NE40E,\n")
    assert old[0][1]["sitio"] == "Sitio Norte"  # no header: the positional format is unchanged
