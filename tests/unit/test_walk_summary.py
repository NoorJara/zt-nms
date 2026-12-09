"""tools/summarize_walk.py: structure of the Huawei columns, never a value of the device."""

from pathlib import Path

import pytest
import yaml

from tests.walk_tools import load

summary = load("summarize_walk")

ROOT = Path(__file__).resolve().parents[2]
BASE = "1.3.6.1.4.1.2011.5.25"


def _hex(text: str) -> str:
    return " ".join(f"{b:02X}" for b in text.encode())


def _arcs(data: bytes) -> str:
    return ".".join(str(b) for b in data)


def _walk(name: str, number: int, address: bytes, vrf: str, target: str) -> str:
    """The same structure every time; everything that identifies a network comes from the caller."""
    return "\n".join(
        [
            f".1.3.6.1.2.1.1.5.0 = Hex-STRING: {_hex(name)}",
            f".{BASE}.31.1.1.1.1.5.{number} = INTEGER: {number % 90}",
            f".{BASE}.31.1.1.1.1.5.{number + 1} = INTEGER: {number % 70}",
            f".{BASE}.31.1.1.3.1.24.{number} = Hex-STRING: {_hex(name)}",
            f"{_hex(vrf)}",  # continuation line of a long Hex-STRING
            f'.{BASE}.31.1.1.10.1.8.0.{number} = ""',
            f".{BASE}.180.1.8.1.2.{len(target)}.{_arcs(target.encode())}.{number} = "
            f"OID: .1.3.6.1.4.1.{number}.{_arcs(name.encode())}",
            f".{BASE}.177.1.1.1.1.6.0.1.1.1.4.{_arcs(address)} = Hex-STRING: {_hex(vrf)}",
            # outside the profile: not mentioned at all
            f".{BASE}.31.1.1.1.1.99.{number} = Hex-STRING: {_hex(vrf)}",
            f".1.3.6.1.4.1.2011.9.9.9.{_arcs(vrf.encode())} = INTEGER: {number}",
        ]
    )


def _run(tmp_path: Path, name: str, body: str, capsys: pytest.CaptureFixture[str]) -> str:
    path = tmp_path / f"{name}.walk"
    path.write_text(body + "\n")
    meta = path.with_suffix(".meta")
    if meta.exists() and "# consultas" not in meta.read_text():
        # the collector announces its plan; these fixtures announce the queries they hold
        held = [
            m.group(1) for x in meta.read_text().splitlines() if (m := summary.META_RE.match(x))
        ]
        head = f"{MARK}\n# consultas {len(held)}\n" + "".join(f"# plan {o}\n" for o in held)
        meta.write_text(meta.read_text().replace(MARK + "\n", head, 1))
    assert summary.main(["summarize_walk", str(path)]) == 0
    return str(capsys.readouterr().out)


def test_the_summary_does_not_depend_on_what_identifies_the_network(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    one = _run(tmp_path, "POP-ACME-1", _walk("PE-ACME-01", 4101, bytes([10, 9, 8, 7]),
                                             "CLIENTE-ACME", "nms-acme"), capsys)  # fmt: skip
    two = _run(tmp_path, "otro", _walk("XY", 77, bytes([203, 0, 113, 5]), "z", "q"), capsys)
    assert one == two
    for original in ("ACME", "4101", "10.9.8.7", "nms-acme", _hex("CLIENTE-ACME")):
        assert original not in one


def test_what_the_summary_says(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _run(tmp_path, "n", _walk("PE-1", 5, bytes([10, 0, 0, 1]), "vrf-a", "nms"), capsys)
    lines = {tuple(line.split()[:2]): line for line in out.splitlines() if line.startswith("  ")}
    assert "responde=sí filas=2 | tipo: entero x2 | índice: 1 número x2" in lines[("5", "cpu")]
    assert "tipo: texto x1" in lines[("24", "vendor_name")]
    assert "tipo: vacío x1 | índice: 2 números x1" in lines[("8", "desc")]
    assert "tipo: OID x1 | índice: nombre contado + número x1" in lines[("2", "alarm_id")]
    assert "índice: 4 números + IPv4 x1" in lines[("6", "vrf")]
    assert "responde=desconocido filas=0" in lines[("7", "mem")]
    assert "Columnas del perfil: 34. Con filas: 5; sin filas: 0; sin saber: 29." in out


def test_index_shapes_are_a_fixed_set() -> None:
    assert summary.shape("numbers", [1, 2, 3, 4, 5, 6]) == "5 números o más"
    assert summary.shape("alarm", [9, 1, 2]) == "otra forma"
    assert summary.shape("bgp", [0, 1, 1, 2, 16, *range(16)]) == "4 números + IPv6"
    assert summary.shape("bgp", [0, 1, 1, 3, 8, *range(8)]) == "4 números + IPv4 con zona"
    assert summary.shape("bgp", [0, 1, 1, 16, 2, 65, 66]) == "4 números + nombre contado"
    assert summary.shape("bgp", [0, 1, 1, 1, 3, 1, 2, 3]) == "otra forma"
    assert summary.shape("bgp", [0, 1]) == "otra forma"


def _meta(column: int, rows: int, status: str) -> str:
    return f"huawei {BASE}.31.1.1.1.1.{column}  {rows:>6} lines    5s  {status}\n"


MARK = "# captura 0123456789abcdef"


def _total(rows: int) -> str:
    return f"# total lines: {rows}\n"


def _column(out: str, column: int, name: str) -> str:
    return next(x for x in out.splitlines() if x.split()[:2] == [str(column), name])


def test_absent_is_said_only_after_a_query_that_went_well(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "n.meta").write_text(
        f"{MARK}\n"
        + _meta(5, 0, "absent")
        + _meta(7, 0, "error: Timeout: No Response from 10.9.8.7")
        + _meta(11, 1, "time-limit (partial data kept)")
        + _total(1)
    )
    out = _run(tmp_path, "n", f"{MARK}\n" + f".{BASE}.31.1.1.1.1.11.9 = INTEGER: 40", capsys)
    assert _column(out, 5, "cpu").endswith("responde=no filas=0")
    assert _column(out, 7, "mem").endswith("responde=desconocido filas=0 | error al consultar")
    assert "responde=sí filas=1" in _column(out, 11, "temp")
    assert _column(out, 11, "temp").endswith("conteo parcial: tiempo agotado")
    assert "10.9.8.7" not in out


def test_every_query_failing_is_still_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "n.meta").write_text(f"{MARK}\n" + _meta(5, 0, "error: authentication") + _total(0))
    out = _run(tmp_path, "n", f"{MARK}\n" + "", capsys)
    assert _column(out, 5, "cpu").endswith("responde=desconocido filas=0 | error al consultar")
    assert "Con filas: 0; sin filas: 0; sin saber: 34." in out


def test_a_meta_that_does_not_match_proves_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "n.meta").write_text(
        f"{MARK}\n"
        + _meta(5, 7, "ok")  # says rows, the walk has none
        + _meta(7, 0, "errorFALSO")  # not a status
        + _meta(11, 0, "error: timeout")
        + _total(1)
    )
    out = _run(tmp_path, "n", f"{MARK}\n" + ".1.3.6.1.2.1.1.3.0 = 5", capsys)
    assert _column(out, 5, "cpu").endswith("filas=0 | el .meta no concuerda con el walk")
    assert _column(out, 7, "mem").endswith("no hay registro de la consulta")
    assert _column(out, 11, "temp").endswith("error al consultar")


@pytest.mark.parametrize(
    "end",
    [
        "",  # interrupted before the end
        "# total lines: 3\n",  # of another capture
        "# total lines: 1\nhuawei 1.2 0 lines 1s ok\n",  # the total is not the last line
    ],
)
def test_an_unfinished_capture_is_never_taken_as_complete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], end: str
) -> None:
    (tmp_path / "n.meta").write_text(_meta(5, 1, "ok") + _meta(7, 0, "absent") + end)
    out = _run(tmp_path, "n", f".{BASE}.31.1.1.1.1.5.9 = INTEGER: 40", capsys)
    assert "Captura: INCOMPLETA" in out
    assert _column(out, 5, "cpu").endswith("conteo sin comprobar: captura incompleta")
    assert _column(out, 7, "mem").endswith("responde=desconocido filas=0 | captura incompleta")


def test_the_header_says_when_a_query_failed_and_rejects_a_foreign_meta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    row = f".{BASE}.31.1.1.1.1.5.9 = INTEGER: 40"
    columns = [f"{entry}.{c}" for _, entry, _, names in summary.TABLES for c in names]
    rest = "".join(
        f"x {oid} 0 lines 1s absent\n" for oid in columns if oid != f"{BASE}.31.1.1.1.1.5"
    )
    good = f"{MARK}\n" + _meta(5, 1, "ok") + rest + _total(1)
    (tmp_path / "n.meta").write_text(good)
    assert "Captura: completa." in _run(tmp_path, "n", f"{MARK}\n{row}", capsys)

    (tmp_path / "n.meta").write_text(good.replace("1s absent", "1s error: timeout", 1))
    assert "CON FALLOS" in _run(tmp_path, "n", f"{MARK}\n{row}", capsys)

    # a failed branch outside the profile, and a column with rows but without its record
    other = good.replace(
        _total(1), "ifXTable 1.3.6.1.2.1.31.1.1 0 lines 9s error: timeout\n" + _total(1)
    )
    (tmp_path / "n.meta").write_text(other)
    with_section = f"{MARK}\n{row}\n# rama 1.3.6.1.2.1.31.1.1"  # the failed branch has its marker
    assert "CON FALLOS" in _run(tmp_path, "n", with_section, capsys)
    # the plan holds the profile column but its record is lost: the capture is not whole
    planned = [m.group(1) for x in good.splitlines() if (m := summary.META_RE.match(x))]
    head = f"{MARK}\n# consultas {len(planned)}\n" + "".join(f"# plan {o}\n" for o in planned)
    announced = good.replace(MARK + "\n", head, 1)
    (tmp_path / "n.meta").write_text(announced.replace(_meta(5, 1, "ok"), ""))
    assert "INCOMPLETA" in _run(tmp_path, "n", f"{MARK}\n{row}", capsys)
    # a collector that never made that query (it is not in its plan either): column without record
    (tmp_path / "n.meta").write_text(good.replace(_meta(5, 1, "ok"), ""))
    out = _run(tmp_path, "n", f"{MARK}\n{row}", capsys)
    assert "CON FALLOS" in out
    assert _column(out, 5, "cpu").endswith("no hay registro de la consulta")

    (tmp_path / "n.meta").write_text(good.replace(MARK, "# captura ffffffffffffffff"))
    assert "INCOMPLETA" in _run(tmp_path, "n", f"{MARK}\n{row}", capsys)


def test_snmprec_input_and_bad_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "n.snmprec"
    path.write_text(f"{BASE}.31.1.1.1.1.5.1|2|7\n{BASE}.31.1.1.3.1.25.1|4x|00ff\n")
    assert summary.main(["summarize_walk", str(path)]) == 0
    out = capsys.readouterr().out
    assert "tipo: entero x1" in out
    assert "tipo: binario x1" in out

    path.write_text("SECRETO-ACME\n")
    assert summary.main(["summarize_walk", str(path)]) == 1
    assert summary.main(["summarize_walk", str(tmp_path / "SECRETO-ACME.walk")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ACME" not in captured.err


def test_the_tables_are_what_the_profile_reads() -> None:
    profile = yaml.safe_load((ROOT / "profiles" / "huawei-vrp.yaml").read_text())
    read = {t["entry"]: {v: k for k, v in t["columns"].items()} for t in profile["discover"]}
    assert {entry: columns for _, entry, _, columns in summary.TABLES} == read


OUT_A = "1.3.6.1.2.1.31.1.1"  # branches outside the profile
OUT_B = "1.3.6.1.2.1.47.1.1.1"
NESTED = f"{OUT_A}.9"  # an --extra inside OUT_A: both are asked, both hold their own rows
PROFILE = [f"{entry}.{c}" for _, entry, _, names in summary.TABLES for c in names]


def _capture(
    tmp_path: Path,
    branches: list[tuple[str, int, str, list[str]]],
    *,
    plan: list[str] | None = None,
    head: str | None = None,
    marks: list[str] | None = None,
) -> str:
    """The walk and .meta as the collector writes them. A branch is (oid, rows declared, status,
    OIDs of the rows under its marker); every column of the profile is an absent query."""
    every = branches + [(c, 0, "absent", []) for c in PROFILE]
    oids = plan if plan is not None else [b[0] for b in every]
    walk = [MARK]
    for oid, _, _, rows in every:
        if marks is None or oid in marks:
            walk.append(f"# rama {oid}")
        walk += [f".{o} = INTEGER: 1" for o in rows]
    meta = [MARK, head if head is not None else f"# consultas {len(oids)}"]
    meta += [f"# plan {o}" for o in oids]
    meta += [f"x {oid} {n:>6} lines 1s {word}" for oid, n, word, _ in every]
    meta.append(f"# total lines: {sum(len(b[3]) for b in every)}")
    (tmp_path / "n.meta").write_text("\n".join(meta) + "\n")
    return "\n".join(walk)


def _header(tmp_path: Path, capsys: pytest.CaptureFixture[str], walk: str) -> str:
    out = _run(tmp_path, "n", walk, capsys)
    return next(x for x in out.splitlines() if x.startswith("Captura"))


GOOD_A = (OUT_A, 1, "ok", [f"{OUT_A}.1.1"])
GOOD_B = (OUT_B, 1, "ok", [f"{OUT_B}.2.1"])


def test_a_whole_capture_says_complete(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    walk = _capture(tmp_path, [GOOD_A, GOOD_B])
    assert _header(tmp_path, capsys, walk) == "Captura: completa."


def test_overlapping_branches_are_each_checked_on_their_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nested = (NESTED, 1, "ok", [f"{NESTED}.1"])
    outer = (OUT_A, 2, "ok", [f"{OUT_A}.1.1", f"{NESTED}.1"])  # the outer one sees the inner row
    walk = _capture(tmp_path, [outer, nested, GOOD_B])
    assert _header(tmp_path, capsys, walk) == "Captura: completa."
    # an overlap no longer switches the checks off for the others: B holds a row of another branch
    alien = (OUT_B, 1, "ok", [f"{OUT_A}.1.7"])
    walk = _capture(tmp_path, [outer, nested, alien])
    assert "INCOMPLETA" in _header(tmp_path, capsys, walk)


@pytest.mark.parametrize(
    "case",
    [
        "missing_record",  # a planned query without record
        "duplicate_record",  # a record twice makes up for one missing
        "rows_declared",  # the branch declares rows its section does not have
        "absent_with_rows",  # an «absent» that declares (and has) a row
        "ok_without_rows",  # an «ok» with no row
        "repeated_row",  # one row twice in place of two different ones, same total
        "alien_row",  # a row of another branch inside this one
        "two_announcements",
        "malformed_announcement",
        "plan_twice",  # the same query planned twice
        "unplanned_record",  # a record of a query that was not planned
        "unplanned_marker",  # a branch marker of a query that was not planned
        "repeated_marker",
        "no_marker",  # a branch outside the profile without its section
    ],
)
def test_a_capture_that_does_not_hold_its_plan_is_never_complete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    two = (OUT_A, 2, "ok", [f"{OUT_A}.1.1", f"{OUT_A}.1.2"])
    branches = {
        "rows_declared": [(OUT_A, 9, "ok", [f"{OUT_A}.1.1"]), GOOD_B],
        "absent_with_rows": [(OUT_A, 1, "absent", [f"{OUT_A}.1.1"]), GOOD_B],
        "ok_without_rows": [(OUT_A, 0, "ok", []), GOOD_B],
        "repeated_row": [(OUT_A, 2, "ok", [f"{OUT_A}.1.1", f"{OUT_A}.1.1"]), GOOD_B],
        "alien_row": [(OUT_A, 1, "ok", [f"{OUT_B}.2.1"]), GOOD_B],
    }.get(case, [two, GOOD_B])
    kw: dict[str, object] = {}
    every = [b[0] for b in branches] + PROFILE
    if case == "missing_record":
        kw["plan"] = every
    if case == "two_announcements":
        kw["head"] = f"# consultas {len(every)}\n# consultas {len(every)}"
    if case == "malformed_announcement":
        kw["head"] = f"# consultas {len(every)}\n# consultas dos"
    if case == "plan_twice":
        kw["plan"] = [*every, OUT_A]
    if case == "unplanned_record":
        kw["plan"] = [*every[:-1], "1.3.6.1.2.1.99.1.1"]
    if case == "unplanned_marker":
        kw["marks"] = [*every, "1.3.6.1.2.1.99.1.1"]
    if case == "no_marker":
        kw["marks"] = [o for o in every if o != OUT_A]
    walk = _capture(tmp_path, branches, **kw)  # type: ignore[arg-type]
    meta = (tmp_path / "n.meta").read_text()
    if case == "missing_record":  # drop the last record line: the plan still lists it
        lines = meta.splitlines()
        i = max(k for k, x in enumerate(lines) if x.startswith("x "))
        (tmp_path / "n.meta").write_text("\n".join(lines[:i] + lines[i + 1 :]) + "\n")
    if case == "duplicate_record":
        lines = meta.splitlines()
        i = max(k for k, x in enumerate(lines) if x.startswith("x "))
        (tmp_path / "n.meta").write_text(
            "\n".join([*lines[: i + 1], lines[i], *lines[i + 1 :]]) + "\n"
        )
    if case == "unplanned_marker" or case == "repeated_marker":
        walk = walk.replace(
            f"# rama {OUT_B}",
            f"# rama {OUT_B}\n# rama {OUT_B}"
            if case == "repeated_marker"
            else "# rama 1.3.6.1.2.1.99.1.1",
        )
    assert "INCOMPLETA" in _header(tmp_path, capsys, walk), case
