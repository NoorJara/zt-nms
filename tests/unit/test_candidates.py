"""The import list as a sheet: header optional, separators, comments, limits, columns by name."""

import pytest

from ztnms.core import candidates as cand


def _as_dicts(sheet: "cand.Sheet") -> list[dict[str, str]]:
    return [dict(zip(sheet.columns, row, strict=True)) for row in sheet.rows]


def test_positional_list_without_header() -> None:
    sheet = cand.sheet_from_text(
        "10.0.0.1\n# comentario\n\n10.0.0.2,pe2,Norte,PE,Huawei,NE40E,red-v3\n"
    )
    assert sheet.columns == list(cand.COLUMNS)  # no header: the format that always worked
    rows = _as_dicts(sheet)
    assert rows[0]["ip"] == "10.0.0.1"
    assert rows[1] == {
        "ip": "10.0.0.2",
        "nombre": "pe2",
        "sitio": "Norte",
        "rol": "PE",
        "vendor": "Huawei",
        "modelo": "NE40E",
        "perfil": "red-v3",
    }


def test_a_shorter_positional_list_uses_the_first_columns() -> None:
    sheet = cand.sheet_from_text("10.0.0.1,pe1,FS764\n10.0.0.2,pe2,FS765\n")
    assert sheet.columns == ["ip", "nombre", "sitio"]


def test_header_with_names_any_order_and_semicolons() -> None:
    sheet = cand.sheet_from_text("\ufeffIP;Site;Hostname;Model\n10.0.0.1;Sur;agg1;ATN 910C\n")
    assert sheet.columns == ["IP", "Site", "Hostname", "Model"]
    assert sheet.rows == [["10.0.0.1", "Sur", "agg1", "ATN 910C"]]
    guess = cand.guess_mapping(sheet.columns)  # recognised by name, in any order
    assert {t: sheet.columns[i] for t, i in guess.items()} == {
        "ip": "IP", "pop": "Site", "nombre": "Hostname", "modelo": "Model",
    }  # fmt: skip


def test_tab_separated() -> None:
    sheet = cand.sheet_from_text("ip\tsitio\n10.0.0.1\tSur\n")
    assert _as_dicts(sheet) == [{"ip": "10.0.0.1", "sitio": "Sur"}]


def test_credentials_columns_empty_and_too_long_are_refused() -> None:
    with pytest.raises(cand.CandidateError, match="credenciales"):
        cand.sheet_from_text("ip,comunidad\n10.0.0.1,public\n")
    with pytest.raises(cand.CandidateError, match="credenciales"):
        cand.sheet_from_text("ip_gestion,sitio,password\n10.0.0.1,FS764,x\n")
    with pytest.raises(cand.CandidateError, match="vacía"):
        cand.sheet_from_text("\n# nada\n")
    with pytest.raises(cand.CandidateError, match="encabezado"):
        cand.sheet_from_text("ip,sitio\n")  # a header and no data
    with pytest.raises(cand.CandidateError, match="Demasiadas"):
        cand.sheet_from_text("\n".join(f"10.0.{i // 250}.{i % 250 + 1}" for i in range(5001)))


def test_the_new_columns_are_recognised_by_name() -> None:
    cols = ["ip_gestion", "ip_safe", "sitio", "nodo", "tipo_nodo", "latitud", "longitud"]
    guess = cand.guess_mapping(cols)
    assert {t: cols[i] for t, i in guess.items()} == {
        "ip": "ip_gestion", "ip_safe": "ip_safe", "pop": "sitio", "nombre": "nodo",
        "tipo_nodo": "tipo_nodo", "lat": "latitud", "lon": "longitud",
    }  # fmt: skip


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
    sheet = cand.sheet_from_text("ip,pop,lat,lon\n10.0.0.1,FS764,-33.4,-70.6\n")
    assert _as_dicts(sheet) == [{"ip": "10.0.0.1", "pop": "FS764", "lat": "-33.4", "lon": "-70.6"}]
    assert cand.guess_mapping(sheet.columns)["pop"] == 1
    old = cand.sheet_from_text("10.0.0.1,pe1,Sitio Norte,PE,Huawei,NE40E,\n")
    assert _as_dicts(old)[0]["sitio"] == "Sitio Norte"  # no header: the positional format
