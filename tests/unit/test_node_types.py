"""Node type -> default role: ATN and ACSR access, R6K aggregation, PE PE."""

from ztnms.core import inventory as inv


def test_each_node_type_gives_its_default_role() -> None:
    assert inv.role_for_tipo("ATN") is inv.NodeRole.ACCESS
    assert inv.role_for_tipo("acsr") is inv.NodeRole.ACCESS  # any case
    assert inv.role_for_tipo(" R6K ") is inv.NodeRole.AGGREGATION
    assert inv.role_for_tipo("PE") is inv.NodeRole.PE
    assert inv.role_for_tipo("OTRO") is inv.NodeRole.OTHER
    assert inv.role_for_tipo("") is None
    assert inv.role_for_tipo(None) is None
    assert inv.role_for_tipo("XYZ") is None  # unknown: no guess
