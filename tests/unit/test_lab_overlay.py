"""The snmpsim overlay merge (lab tool): rows replace or add; the result is sorted by OID."""

import importlib.util
from pathlib import Path

LAB = Path(__file__).parents[2] / "lab"
spec = importlib.util.spec_from_file_location("merge_overlay", LAB / "snmpsim" / "merge_overlay.py")
assert spec is not None
assert spec.loader is not None
merge_overlay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merge_overlay)


def test_overlay_replaces_adds_and_sorts(tmp_path: Path) -> None:
    rec = tmp_path / "n.snmprec"
    rec.write_text(
        "1.3.6.1.2.1.1.1.0|4|descr\n1.3.6.1.2.1.1.10.0|4|ten\n1.3.6.1.2.1.1.2.0|6|1.3.6\n"
    )
    ov = tmp_path / "ov.snmprec"
    ov.write_text("# comment\n1.3.6.1.2.1.1.1.0|4|new\n1.3.6.1.2.1.1.9.0|2|9\n")
    merge_overlay.main(rec, ov)
    assert rec.read_text().splitlines() == [
        "1.3.6.1.2.1.1.1.0|4|new",
        "1.3.6.1.2.1.1.2.0|6|1.3.6",
        "1.3.6.1.2.1.1.9.0|2|9",
        "1.3.6.1.2.1.1.10.0|4|ten",  # numeric order: .10 after .9
    ]


def test_committed_overlays_are_synthetic_and_well_formed() -> None:
    files = sorted((LAB / "recordings" / "overlays").glob("*.snmprec"))
    assert files
    for f in files:
        lines = [x for x in f.read_text().splitlines() if x and not x.startswith("#")]
        assert lines
        for line in lines:
            oid, typ, _value = line.split("|", 2)
            assert all(p.isdigit() for p in oid.split("."))
            assert typ
        assert f.read_text().startswith("# SYNTHETIC")
