import pytest

from ztnms.core.bus import BusError, check_channel, check_payload


@pytest.mark.parametrize("name", ["documents", "mibdb_compile", "a"])
def test_valid_channels(name: str) -> None:
    assert check_channel(name) == name


@pytest.mark.parametrize("name", ["", "Docs", "1x", "a-b", "a;drop", "x" * 64])
def test_invalid_channels(name: str) -> None:
    with pytest.raises(BusError):
        check_channel(name)


def test_payload_limit() -> None:
    assert check_payload("x" * 7999)
    with pytest.raises(BusError):
        check_payload("x" * 8000)
    with pytest.raises(BusError):
        check_payload("ñ" * 4000)  # 8000 bytes in UTF-8
