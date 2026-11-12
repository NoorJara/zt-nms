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
