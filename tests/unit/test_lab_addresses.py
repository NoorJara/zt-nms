"""The temporary bulk-node addresses must never overlap a fixed address of the lab network.

A leftover ``zt-lab-bulk`` once claimed 172.31.10.30, the static address of ``zt-lab-neo4j``:
Neo4j stayed "healthy" inside its container but unreachable, and 27 datasource tests errored.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.integration.test_web_bulk import _ip

ROOT = Path(__file__).parents[2]


def _fixed_addresses() -> set[str]:
    compose = (ROOT / "lab/docker-compose.lab.yml").read_text()
    topology = (ROOT / "lab/topo/topology.yaml").read_text()
    return set(re.findall(r"ipv4_address:\s*(172\.31\.10\.\d+)", compose)) | set(
        re.findall(r"\b(172\.31\.10\.\d+)\b", topology)
    )


def test_the_lab_fixes_the_addresses_this_guard_relies_on() -> None:
    fixed = _fixed_addresses()
    assert {"172.31.10.30", "172.31.10.100", "172.31.10.110"} <= fixed


def test_bulk_nodes_of_the_tests_do_not_collide() -> None:
    assert not {_ip(i) for i in range(50)} & _fixed_addresses()


def test_bulk_nodes_of_the_snmp_benchmark_do_not_collide() -> None:
    text = (ROOT / "scripts/bench_snmp.py").read_text()
    base = int(re.search(r"^BASE = (\d+)", text, re.M).group(1))  # type: ignore[union-attr]
    assert not {f"172.31.10.{base + i}" for i in range(50)} & _fixed_addresses()
