from ztnms.core.models import Node, Site
from ztnms.modules.topology.classification import classify


def test_inventory_role_wins_and_location_is_separate() -> None:
    result = classify(
        Node(role="PE", tipo="ATN", family="atn", display_name="CSG-ATN"),
        Site(name="Estación Norte", tipo="RE"),
    )
    assert result["functional_role"] == "provider_edge"
    assert result["role_source"] == "explicit"
    assert result["location_type"] == "RE"
    assert result["location_name"] == "Estación Norte"


def test_atn_family_and_access_role_resolve_ambiguous_hostname() -> None:
    result = classify(
        Node(role="acceso", family="atn", model="ATN 910C-B", display_name="CSG-ATN"),
        None,
    )
    assert result["functional_role"] == "access_extension"
    assert result["functional_label"] == "Extensión ATN"
    assert result["role_source"] == "discovered"


def test_model_family_does_not_override_an_explicit_site_gateway() -> None:
    result = classify(Node(role="CSG", family="acsr"), None)
    assert result["functional_role"] == "site_gateway"
    assert result["role_source"] == "explicit"


def test_acsr_automatically_identified_remains_an_extension_at_onu() -> None:
    result = classify(
        Node(role="acceso", tipo="ACSR", attrs={"tipo_source": "auto"}),
        Site(name="ONU Norte", tipo="ONU"),
    )
    assert result["functional_role"] == "access_extension"
    assert result["functional_label"] == "Extensión ACSR"
    assert result["role_source"] == "discovered"
    assert result["location_type"] == "ONU"


def test_location_hostname_and_generic_access_role_do_not_establish_device_function() -> None:
    result = classify(
        Node(role="acceso", display_name="CSG-ONU-ATN"),
        Site(name="ONU Norte", tipo="ONU"),
    )
    assert result["functional_role"] == "unknown"
    assert result["role_source"] == "unknown"
