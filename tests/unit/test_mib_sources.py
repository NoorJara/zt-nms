import io
import zipfile

import pytest

from ztnms.modules.mibdb.sources import (
    Limits,
    SourceError,
    from_files,
    from_zip,
    module_imports,
    split_modules,
)

VENDOR = """-- comment mentioning FAKE-MIB DEFINITIONS ::= BEGIN must be ignored
ACME-SMI DEFINITIONS ::= BEGIN
IMPORTS enterprises FROM SNMPv2-SMI;
acme OBJECT IDENTIFIER ::= { enterprises 99999 }
END
"""
TWO = """ACME-A-MIB DEFINITIONS ::= BEGIN
IMPORTS acme FROM ACME-SMI
        MODULE-IDENTITY FROM SNMPv2-SMI;
END
ACME-B-MIB DEFINITIONS ::= BEGIN
IMPORTS DisplayString FROM SNMPv2-TC;
END
"""


def test_module_names_come_from_the_header_not_the_file() -> None:
    assert [n for n, _ in split_modules(VENDOR)] == ["ACME-SMI"]
    found = from_files([("acme/smi.mib", VENDOR.encode())])
    assert set(found.modules) == {"ACME-SMI"}
    assert found.modules["ACME-SMI"].filename == "acme/smi.mib"


def test_several_modules_in_one_file() -> None:
    parts = split_modules(TWO)
    assert [n for n, _ in parts] == ["ACME-A-MIB", "ACME-B-MIB"]
    assert "SNMPv2-TC" not in parts[0][1]
    assert module_imports(parts[0][1]) == {"ACME-SMI", "SNMPv2-SMI"}
    assert module_imports(parts[1][1]) == {"SNMPv2-TC"}


def test_non_mib_and_binary_files_are_skipped_with_a_reason() -> None:
    found = from_files(
        [("readme.txt", b"hello"), ("blob.bin", b"\x00\x01\x02"), ("a", VENDOR.encode())]
    )
    assert set(found.modules) == {"ACME-SMI"}
    reasons = dict(found.skipped)
    assert "no contiene" in reasons["readme.txt"]
    assert "binario" in reasons["blob.bin"]


def test_duplicates_are_reported() -> None:
    other = VENDOR.replace("99999", "99998").encode()
    found = from_files([("a.mib", VENDOR.encode()), ("b.mib", other), ("c.mib", VENDOR.encode())])
    assert found.duplicates == [("ACME-SMI", "a.mib", "b.mib")]


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_zip_with_folders_and_junk() -> None:
    data = _zip(
        {
            "mibs/acme/ACME-SMI.my": VENDOR.encode(),
            "mibs/acme/two.txt": TWO.encode(),
            "__MACOSX/._x": b"junk",
            "docs/manual.pdf": b"%PDF-1.4",
            "../evil.mib": VENDOR.encode(),  # names are never used as paths
        }
    )
    found = from_zip(data)
    assert set(found.modules) == {"ACME-SMI", "ACME-A-MIB", "ACME-B-MIB"}


def test_zip_limits() -> None:
    with pytest.raises(SourceError):
        from_zip(b"not a zip")
    data = _zip({f"m{i}.mib": VENDOR.encode() for i in range(5)})
    with pytest.raises(SourceError, match="más de 3"):
        from_zip(data, Limits(max_files=3))
    big = _zip({"big.mib": VENDOR.encode() + b"-- " + b"x" * 5000 + b"\n"})
    assert dict(from_zip(big, Limits(max_file_bytes=1000)).skipped) == {
        "big.mib": "archivo demasiado grande"
    }
