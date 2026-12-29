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


def test_a3_03_the_plan_digest_changes_with_anything_the_confirmation_would_apply() -> None:
    entry = imp.Entry(1, "198.18.9.1", None, FP)
    base = [imp.Row(entry, 7, "n1", 22, "ok")]
    digest = imp.plan_digest(base, "inventory")
    assert digest == imp.plan_digest([imp.Row(entry, 7, "n1", 22, "ok")], "inventory")
    assert digest != imp.plan_digest(base, "keyscan")  # another origin is another decision
    assert digest != imp.plan_digest([imp.Row(entry, 8, "n1", 22, "ok")], "inventory")  # node
    assert digest != imp.plan_digest([imp.Row(entry, 7, "n1", 2222, "ok")], "inventory")  # port
    replaces = imp.Row(entry, 7, "n1", 22, "replaces", replaced=("SHA256:" + "B" * 43,))
    other = imp.Row(entry, 7, "n1", 22, "replaces", replaced=("SHA256:" + "C" * 43,))
    assert imp.plan_digest([replaces], "inventory") != imp.plan_digest([other], "inventory")
    assert imp.plan_digest([replaces], "inventory") != digest  # "ok" became a replacement


def test_a3_03_the_digest_also_covers_the_key_type_and_what_the_node_already_knows() -> None:
    plain = imp.Entry(1, "198.18.9.1", None, FP)
    typed = imp.Entry(1, "198.18.9.1", None, FP, "ssh-ed25519")
    one = imp.plan_digest([imp.Row(plain, 7, "n1", 22, "ok")], "keyscan")
    assert one != imp.plan_digest([imp.Row(typed, 7, "n1", 22, "ok")], "keyscan")  # metadata
    assert one != imp.plan_digest([imp.Row(plain, 7, "n1", 22, "ok", known=True)], "keyscan")
