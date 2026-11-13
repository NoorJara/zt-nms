"""Link state from the two ends (operStatus, Rx): red > orange > green > grey."""

from ztnms.modules.topology import health as h

LIM = h.Limits()  # warn -25, dead -35


def end(
    oper: str | None = "up", rx: float | None = None, warn_low: float | None = None
) -> h.EndData:
    return h.EndData(oper, rx, warn_low)


def test_classify_one_end() -> None:
    assert h.classify_end("Gi1", None, LIM).level == "na"
    assert h.classify_end("Gi1", end(None), LIM).level == "na"  # no data at all
    assert h.classify_end("Gi1", end("up"), LIM).level == "ok"
    down = h.classify_end("Gi1", end("down"), LIM)
    assert (down.level, down.label) == ("down", "DOWN")
    assert "Gi1" in down.reason
    assert h.classify_end("Gi1", end("up", rx=-8.0), LIM).level == "ok"
    assert h.classify_end("Gi1", end("up", rx=-25.0), LIM).level == "ok"  # the limit itself is fine
    deg = h.classify_end("Gi1", end("up", rx=-28.4), LIM)
    assert (deg.level, deg.headline()) == ("degraded", "DEGRADADO (Rx -28.4 dBm)")
    dark = h.classify_end("Gi1", end("up", rx=-38.2), LIM)
    assert (dark.level, dark.label) == ("down", "DOWN")  # no light = broken, same as down
    assert "sin luz" in dark.reason
    assert h.classify_end("Gi1", end("up", rx=-35.0), LIM).level == "degraded"  # -35 is not "below"


def test_the_transceivers_own_limit_wins_over_the_default() -> None:
    assert h.classify_end("Gi1", end(rx=-13.0, warn_low=-12.0), LIM).level == "degraded"
    assert h.classify_end("Gi1", end(rx=-13.0, warn_low=-20.0), LIM).level == "ok"
    assert h.classify_end("Gi1", end(rx=-36.0, warn_low=-40.0), LIM).level == "down"  # dead is dead
    custom = h.Limits(rx_warn_dbm=-18.0, rx_dead_dbm=-30.0)
    assert h.classify_end("Gi1", end(rx=-20.0), custom).level == "degraded"
    assert h.classify_end("Gi1", end(rx=-31.0), custom).level == "down"


def test_combine_priority_and_labels() -> None:
    ok, na = h.Health("ok", ""), h.Health("na", "")
    deg = h.Health("degraded", "Gi1: Rx -28.0", -28.0)
    down = h.Health("down", "Gi2: operStatus down")
    assert h.combine([ok, ok]).level == "ok"
    assert h.combine([ok, na]).level == "ok"  # one end with data is enough to say OK
    assert h.combine([na, na]).level == "na"
    assert h.combine([ok, deg]).level == "degraded"
    assert h.combine([deg, down]).level == "down"  # red beats orange
    assert h.combine([down, ok]).reason == "Gi2: operStatus down"
    both = h.combine([h.Health("degraded", "a", -27.0), h.Health("degraded", "b", -31.0)])
    assert both.rx_dbm == -31.0  # the worst Rx is the one shown
    assert h.combine([]).level == "na"
    assert [h.LABELS[x] for x in h.LEVELS] == ["DOWN", "DEGRADADO", "OK", "SIN DATOS"]
