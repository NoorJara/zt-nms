"""LLDP parsers: synthetic fixtures (and, when present, anonymized real samples) per family."""

from pathlib import Path

import pytest

from ztnms.modules.cli.parsers import ParseError, get_parser
from ztnms.modules.cli.parsers.lldp import canon_if, normalize_chassis

FIX = Path(__file__).parents[1] / "fixtures" / "cli"


def parse(name: str, family: str, file: str = "lldp_neighbor.txt"):  # type: ignore[no-untyped-def]
    return get_parser(name)((FIX / family / file).read_text())


def test_huawei_vrp_lab_output() -> None:
    recs = parse("huawei_vrp.lldp_neighbor", "huawei_vrp")
    assert [(r.local_if, r.sys_name, r.remote_if) for r in recs] == [
        ("GigabitEthernet0/0/1", "zt-xr-sim", "GigabitEthernet0/0/0/1"),
        ("GigabitEthernet0/0/2", "zt-xe-sim", "GigabitEthernet0/0/1"),
        ("GigabitEthernet0/0/3", "zt-ext-sim", "Ethernet1/1"),
    ]
    assert recs[0].chassis_id == "00:e0:fc:10:01:02"
    assert recs[0].mgmt_ip == "172.31.10.102"
    assert recs[0].ttl == 107


def test_huawei_vrp_two_neighbours_on_a_port_ipv4_first_and_mac_port_id() -> None:
    recs = parse("huawei_vrp.lldp_neighbor", "huawei_vrp", "lldp_neighbor_multi.txt")
    assert len(recs) == 2
    assert recs[0].mgmt_ip == "10.9.9.1"  # the IPv4, not the IPv6
    assert recs[0].remote_if == "Gig 1"  # port id is a MAC: the description names the port
    assert recs[1].sys_name is None  # an empty value is "not advertised", never ""


def test_cisco_iosxe_and_iosxr_lab_output() -> None:
    xe = parse("cisco_iosxe.lldp_neighbor", "cisco_iosxe")
    assert [(r.local_if, r.sys_name, r.remote_if, r.mgmt_ip) for r in xe] == [
        ("Gi0/0/1", "zt-atn-sim", "GigabitEthernet0/0/2", "172.31.10.101"),
        ("Gi0/0/2", "zt-xr-sim", "GigabitEthernet0/0/0/2", "172.31.10.102"),
    ]
    xr = parse("cisco_iosxr.lldp_neighbor", "cisco_iosxr")
    assert [(r.local_if, r.sys_name, r.ttl) for r in xr] == [
        ("GigabitEthernet0/0/0/1", "zt-atn-sim", 102),
        ("GigabitEthernet0/0/0/2", "zt-xe-sim", 99),
    ]
    assert xr[0].chassis_id == "00:e0:fc:10:01:01"


def test_cisco_empty_output_is_no_neighbours() -> None:
    assert parse("cisco_iosxe.lldp_neighbor", "cisco_iosxe", "lldp_neighbor_empty.txt") == []


def test_raisecom_synthetic_fixture() -> None:
    recs = parse("raisecom_ros.lldp_neighbor", "raisecom_ros")
    assert recs[0].remote_if == "gigaethernet1/1/2"
    assert recs[0].chassis_id == "00:0e:5e:12:34:56"
    assert recs[1].remote_if == "customer-edge"
    assert recs[1].sys_name is None
    assert recs[1].mgmt_ip is None


@pytest.mark.parametrize(
    "name", ["huawei_vrp.lldp_neighbor", "cisco_iosxe.lldp_neighbor", "cisco_iosxr.lldp_neighbor"]
)
def test_unrecognised_output_is_a_parse_error_naming_the_line(name: str) -> None:
    with pytest.raises(ParseError) as err:
        get_parser(name)("Error: Unrecognized command found at '^' position.\n")
    assert "Unrecognized command" in err.value.line


def test_block_without_ids_is_an_error_not_invented_data() -> None:
    with pytest.raises(ParseError):
        get_parser("huawei_vrp.lldp_neighbor")(
            "GE0/0/1 has 1 neighbor(s):\n\nNeighbor index :1\nSystem name :x\n"
        )


def test_normalizers() -> None:
    assert normalize_chassis("00e0-fc10-0102") == "00:e0:fc:10:01:02"
    assert normalize_chassis("00E0.FC10.0102") == "00:e0:fc:10:01:02"
    assert normalize_chassis("Switch-A") == "switch-a"
    assert canon_if("Gi0/0/1") == canon_if("GE0/0/1") == canon_if("GigabitEthernet0/0/1")
    assert canon_if("Ten0/1") == "ten0/1"  # unknown abbreviations are left alone


def test_every_profile_parser_is_registered() -> None:
    from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog

    for profile in load_catalog(default_profiles_dir()).profiles:
        for item in profile.cli.allowed.values() if profile.cli else ():
            if item.parser:
                assert callable(get_parser(item.parser))
