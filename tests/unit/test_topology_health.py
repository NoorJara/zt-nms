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


# --- the verdict: colour, word and WHY ---------------------------------------------------------

from ztnms.core.models import Node  # noqa: E402
from ztnms.modules.topology import graph  # noqa: E402


def node(status: str = "up", name: str = "r1", detail: str | None = None) -> Node:
    return Node(mgmt_ip="198.18.89.1", sys_name=name, mon_status=status, mon_detail=detail)


OK, NA = h.Health("ok", ""), h.Health("na", "")


def verdict(a: Node, b: Node | None, ea: h.Health, eb: h.Health, **kw: bool) -> graph.Verdict:
    return graph.judge(a, b, ea, eb, **{"active": True, "both_sides": True, **kw})


def test_a_warning_node_does_not_colour_a_link_judged_by_its_own_ports() -> None:
    wr = node("warning", "zt-atn-sim", "una etapa de incorporación falló")
    v = verdict(node(), wr, OK, OK)  # both ends have healthy port data
    assert (v.state, v.status) == ("ok", "OK")
    assert "zt-atn-sim" in v.reason
    assert "ajeno al enlace" in v.reason  # said, not hidden
    assert verdict(wr, wr, OK, OK).state == "ok"
    # but with no port data to judge it, WARNING paints it amber and says so
    v = verdict(node(), wr, NA, NA)
    assert (v.state, v.status) == ("warn", "DUDOSO")
    assert "nodo zt-atn-sim en WARNING (una etapa de incorporación falló)" in v.reason
    assert "sin datos de puerto" in v.reason
    # one end with data is not "both ends": still doubtful
    assert verdict(node(), wr, OK, NA).state == "warn"


def test_doubtful_reasons_are_explicit() -> None:
    v = verdict(node(), node(), OK, OK, both_sides=False)
    assert (v.state, v.reason) == ("warn", "visto por un solo extremo")
    v = verdict(node(), node(), OK, OK, active=False)
    assert v.state == "warn"
    assert "LLDP perdido" in v.reason
    v = verdict(node(), node(), OK, OK, active=False, both_sides=False)
    assert "LLDP perdido" in v.reason
    assert "un solo extremo" in v.reason


def test_priority_red_orange_amber_green_grey() -> None:
    down = h.Health("down", "Gi1: operStatus down")
    deg = h.Health("degraded", "Gi1: Rx -28.0", -28.0)
    wr = node("warning")
    assert verdict(node(), node(), down, OK).state == "down"
    assert verdict(node(), node(), deg, OK).state == "degraded"
    assert verdict(node(), node(), deg, OK).headline == "DEGRADADO (Rx -28.0 dBm)"
    assert verdict(node(), wr, deg, OK).state == "degraded"  # orange beats a warning node
    assert verdict(wr, node(), down, deg).state == "down"  # red beats everything
    dead = verdict(node(), node("down", "caido"), OK, OK)
    assert dead.state == "down"
    assert "nodo caido DOWN: no responde por SNMP" in dead.reason
    unmon = verdict(node(), node("unmonitored", "cli"), NA, NA)
    assert (unmon.state, unmon.status) == ("unknown", "SIN DATOS")
    assert "nodo cli sin monitorear" in unmon.reason
    ghost = graph.judge(node(), None, OK, NA, active=True, both_sides=True)
    assert (ghost.state, ghost.status) == ("unknown", "SIN DATOS")
    assert "fuera de zt-nms" in ghost.reason
