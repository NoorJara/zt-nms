"""Audit #1: the files of the bulk load of SSH fingerprints (parsing only; no database)."""

import asyncssh
import pytest

from ztnms.core import ssh_hostkey_import as imp
from ztnms.core.ssh_hostkeys import HostKeyError

FP = "SHA256:" + "A" * 43


def test_csv_with_and_without_header() -> None:
    entries, errors = imp.parse(
        f"ip_gestion,huella_sha256,puerto\n198.18.9.1,{FP},2222\n198.18.9.2,{FP}\n"
    )
    assert errors == []
    assert [(e.ip, e.port, e.fingerprint) for e in entries] == [
        ("198.18.9.1", 2222, FP),
        ("198.18.9.2", None, FP),
    ]
    entries, _ = imp.parse(f"198.18.9.3;{FP}\n")  # no header, another delimiter
    assert entries[0].ip == "198.18.9.3"
    entries, errors = imp.parse(f"ip,huella\n198.18.9.4,{FP}\nno-es-ip,{FP}\n198.18.9.5,aa:bb:cc\n")
    assert [e.ip for e in entries] == ["198.18.9.4"]
    assert len(errors) == 2  # reported with their line, never guessed
    assert errors[0].startswith("línea 3")


def test_known_hosts_and_keyscan_lines_compute_the_fingerprint() -> None:
    key = asyncssh.generate_private_key("ssh-ed25519").convert_to_public()
    line = key.export_public_key("openssh").decode().strip()  # "ssh-ed25519 AAAA..."
    expected = key.get_fingerprint("sha256")
    text = (
        "# 198.18.9.7:22 SSH-2.0-OpenSSH_9\n"
        f"198.18.9.7 {line}\n"
        f"[198.18.9.8]:2200 {line}\n"
        f"router-a,198.18.9.9 {line} comment\n"
        f"|1|hashedname= {line}\n"
        f"198.18.9.10 ssh-ed25519 !!!notbase64\n"
    )
    entries, errors = imp.parse(text)
    assert [(e.ip, e.port, e.key_type) for e in entries] == [
        ("198.18.9.7", None, "ssh-ed25519"),
        ("198.18.9.8", 2200, "ssh-ed25519"),
        ("198.18.9.9", None, "ssh-ed25519"),
    ]
    assert {e.fingerprint for e in entries} == {expected}  # the same one OpenSSH prints
    assert len(errors) == 2
    assert "cifrados" in errors[0]


def test_empty_or_huge_files_are_refused() -> None:
    with pytest.raises(HostKeyError, match="no tiene líneas"):
        imp.parse("# only a comment\n\n")
    with pytest.raises(HostKeyError, match="grande"):
        imp.parse("x" * (imp.MAX_BYTES + 1))
