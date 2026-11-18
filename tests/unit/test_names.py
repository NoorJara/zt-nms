"""A sysName that is a placeholder (anonymised lab recordings answer «<private>») is no name."""

from ztnms.core.models import Node
from ztnms.core.names import clean_name, tidy_message


def test_placeholders_are_not_names() -> None:
    for value in (
        "<private>",
        "<PRIVATE>",
        " <redacted> ",
        "",
        None,
        "(none)",
        "N/A",
        "unknown",
        "null",
    ):
        assert clean_name(value) is None, value
    assert clean_name(" CSG-NOMBRE-ZL508 ") == "CSG-NOMBRE-ZL508"
    assert clean_name("router<1>") == "router<1>"  # only a value that is entirely a placeholder
    assert clean_name("<img src=x>") == "<img src=x>"  # markup is shown (escaped), never hidden


def test_the_node_label_falls_back_to_the_ip() -> None:
    node = Node(mgmt_ip="198.18.242.9", sys_name="<private>", display_name=None)
    assert node.label == "198.18.242.9"
    assert (
        Node(mgmt_ip="198.18.242.9", sys_name="<private>", display_name="Torre A").label
        == "Torre A"
    )
    assert Node(mgmt_ip="198.18.242.9", sys_name="sw-1", display_name=None).label == "sw-1"


def test_old_event_text_with_the_placeholder_shows_the_name_the_user_can_see() -> None:
    old = "Discovery de <private>: 126 componentes"
    assert tidy_message(old, "198.18.242.9") == "Discovery de 198.18.242.9: 126 componentes"
    assert tidy_message(old, None) == "Discovery de (nodo sin nombre): 126 componentes"
    assert tidy_message("Nodo 198.18.242.9 agregado", "x") == "Nodo 198.18.242.9 agregado"
    assert (
        tidy_message("sin cambios <UP>", "x") == "sin cambios <UP>"
    )  # only the known placeholders
