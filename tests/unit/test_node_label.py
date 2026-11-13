"""``Node.label``: display_name, else sys_name, else the management IP."""

from ztnms.core.models import Node


def node(**kw: object) -> Node:
    return Node(mgmt_ip="198.18.84.1", **kw)


def test_priority_display_name_then_sys_name_then_ip() -> None:
    assert node(display_name="Mi nombre", sys_name="sysname").label == "Mi nombre"
    assert node(display_name=None, sys_name="sysname").label == "sysname"
    assert node(display_name="", sys_name="sysname").label == "sysname"  # empty is not a name
    assert node(display_name=None, sys_name=None).label == "198.18.84.1"
    assert node(display_name="", sys_name="").label == "198.18.84.1"
