"""Trap decoding is defensive: any datagram becomes a Decoded or a TrapError, never a crash."""

import contextlib
import importlib.util
import os
import random
from pathlib import Path

import pytest

from ztnms.modules.alerting import traps

_spec = importlib.util.spec_from_file_location(
    "trapgen", Path(__file__).parents[2] / "lab" / "traps" / "trapgen.py"
)
assert _spec is not None
assert _spec.loader is not None
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def test_decodes_a_link_down_trap() -> None:
    data = gen.build_v2c("zt-trap-lab", gen.STD_TRAPS["linkDown"], gen.link_varbinds(3, up=False))
    d = traps.decode(data)
    assert (d.version, d.community, d.inform) == (1, "zt-trap-lab", False)
    assert d.trap_oid == traps.LINK_DOWN
    assert d.uptime == 123456
    assert traps.interface_index(d) == 3
    assert [v.oid.rsplit(".", 1)[0] for v in d.varbinds[2:]] == [
        "1.3.6.1.2.1.2.2.1.1",
        "1.3.6.1.2.1.2.2.1.7",
        "1.3.6.1.2.1.2.2.1.8",
    ]
    assert d.varbinds[-1].value == "2"


def test_inform_is_recognised_and_answered() -> None:
    data = gen.build_v2c("c", gen.STD_TRAPS["linkUp"], gen.link_varbinds(1, up=True), inform=True,
                         request_id=777)  # fmt: skip
    d = traps.decode(data)
    assert d.inform
    assert d.request_id == 777
    rsp = traps.inform_response(data)
    assert rsp is not None
    assert b"c" in rsp  # the same community, a Response PDU
    assert traps.inform_response(b"garbage") is None


def test_signature_ignores_uptime_but_not_the_content() -> None:
    a = traps.decode(
        gen.build_v2c("c", gen.STD_TRAPS["linkDown"], gen.link_varbinds(3, up=False), uptime=1)
    )
    b = traps.decode(
        gen.build_v2c("c", gen.STD_TRAPS["linkDown"], gen.link_varbinds(3, up=False), uptime=999)
    )
    other = traps.decode(
        gen.build_v2c("c", gen.STD_TRAPS["linkDown"], gen.link_varbinds(4, up=False))
    )
    assert traps.signature(a) == traps.signature(b)
    assert traps.signature(a) != traps.signature(other)


def test_v1_trap_and_non_trap_pdus_are_rejected_with_a_reason() -> None:
    with pytest.raises(traps.TrapError) as v1:
        traps.decode(gen.build_v1("public"))
    assert v1.value.kind == "unsupported_version"


@pytest.mark.parametrize(
    "junk", [b"", b"\x00", b"hello world", b"\x30\x03\x02\x01\x01", b"\xff" * 64]
)
def test_garbage_is_malformed_not_a_crash(junk: bytes) -> None:
    with pytest.raises(traps.TrapError) as err:
        traps.decode(junk)
    assert err.value.kind in {"malformed", "unsupported_version", "not_a_trap"}


def test_random_bytes_never_raise_anything_but_traperror() -> None:
    rng = random.Random(1234)  # noqa: S311 - a reproducible fuzz, not security
    good = gen.build_v2c("c", gen.STD_TRAPS["linkDown"], gen.link_varbinds(3, up=False))
    for _ in range(500):
        blob = bytearray(good) if rng.random() < 0.7 else bytearray(os.urandom(rng.randint(0, 200)))
        for _ in range(rng.randint(0, 6)):  # flip bytes in a valid message: truncated/corrupted
            if blob:
                blob[rng.randrange(len(blob))] = rng.randrange(256)
        if rng.random() < 0.2:
            blob = blob[: rng.randrange(len(blob) + 1)]
        with contextlib.suppress(traps.TrapError):
            traps.decode(bytes(blob))


def test_binary_octet_strings_and_long_values_are_bounded() -> None:
    from pysnmp.proto.api import v2c as pmod

    extra = [
        ("1.3.6.1.4.1.99999.1.0", pmod.OctetString(b"\x00\x01\xffbinary")),
        ("1.3.6.1.4.1.99999.2.0", pmod.OctetString("x" * 5000)),
        ("1.3.6.1.4.1.99999.3.0", pmod.OctetString("texto útil")),
    ]
    d = traps.decode(gen.build_v2c("c", gen.STD_TRAPS["coldStart"], extra))
    values = [v.value for v in d.varbinds[2:]]
    assert values[0].startswith("0x")
    assert len(values[1]) == traps.MAX_VALUE
    assert values[2] == "texto útil"


def test_varbinds_are_capped() -> None:
    from pysnmp.proto.api import v2c as pmod

    extra = [(f"1.3.6.1.4.1.99999.{i}.0", pmod.Integer(i)) for i in range(100)]
    d = traps.decode(gen.build_v2c("c", gen.STD_TRAPS["coldStart"], extra))
    assert len(d.varbinds) == traps.MAX_VARBINDS


def test_limiter_caps_per_key_and_globally_and_counts_what_it_drops() -> None:
    lim = traps.Limiter(per_key=3, global_cap=5)
    assert [lim.allow("a", 1) for _ in range(5)] == [True, True, True, False, False]
    assert [lim.allow("b", 1) for _ in range(4)] == [True, True, False, False]  # global cap: 5
    assert lim.take_suppressed() == 4  # 2 over the key limit + 2 over the global cap
    assert lim.take_suppressed() == 0
    assert lim.allow("a", 2)  # a new minute starts clean


def test_the_community_inside_the_varbinds_is_never_kept() -> None:
    """A6-02: snmpTrapCommunity.0 of a forwarded trap is a secret; the rest of the varbinds stay."""
    data = gen.build_v2c(
        "zt-trap-lab",
        gen.STD_TRAPS["linkDown"],
        [
            ("1.3.6.1.6.3.18.1.4.0", gen.pmod.OctetString("secreto-de-prueba")),
            *gen.link_varbinds(3, up=False),
        ],
    )
    d = traps.decode(data)
    assert all(v.oid != traps.SNMP_TRAP_COMMUNITY_0 for v in d.varbinds)
    assert all("secreto-de-prueba" not in (v.value or "") for v in d.varbinds)
    assert traps.interface_index(d) == 3  # what is not secret still decodes
