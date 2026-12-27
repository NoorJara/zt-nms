"""Controls proposed by the independent review of 39118c12 (2026-12-26), kept as received.

The first three express the wanted result and fail on 39118c12; the fourth is the healthy control.
No PostgreSQL, Docker, network or equipment: synthetic data only. The last test was added by us: the
id of a report must tell apart «one affected node» from «the same node plus five healthy ones».
"""

# ruff: noqa: C408, PT018
from __future__ import annotations

from ztnms.core import preflight as pf


def report(current=False, count=6, alternate=True, marked=False):
    version = "0.21.5" if current else "0.18.0"
    nodes = [
        dict(
            id=i,
            origin="manual",
            site_id=1,
            mgmt_ip=f"198.18.0.{i}",
            role="acsr",
            sys_name=f"ATN-{i:02}",
            cli_method="ssh",
            snmp_credential_id=2 if i == 4 and alternate else 1,
        )
        for i in range(4, 4 + count)
    ]
    snapshot = pf.Snapshot(
        revisions=["0052" if current else "0046", "about_0001"],
        version=version,
        nodes=nodes,
        sites={1: {"id": 1}},
        cli_links=[dict(id=1, scope="default", scope_id=0, credential_id=7, position=0)],
        host_keys=[
            dict(node_id=n["id"], port=22, state="trusted", fingerprint="SHA256:synthetic")
            for n in nodes
        ],
        snmp_profiles={
            1: dict(id=1, version="v2c", use_for_traps=True),
            2: dict(id=2, version="v2c", use_for_traps=marked),
        },
        settings={pf.DEFAULT_SNMP_KEY: 1},
    )
    return pf.analyze(snapshot, old_version=version, target_version="0.21.5", target_revision=52)


def test_only_trap_lost():
    before = report(count=1)
    assert before.exit_code == 20
    result = pf.compare_after(before.to_json(), report(True, count=1))
    assert result["confirmed_loss"]
    assert [(d["purpose"], d["node_id"]) for d in result["foreseen"]] == [("trap", 4)]
    assert not result["unexpected"]


def test_five_healthy_cannot_hide_sixth():
    result = pf.compare_after(report().to_json(), report(True))
    assert [(d["purpose"], d["node_id"]) for d in result["foreseen"]] == [("trap", 4)]


def test_unexpected_loss_after_compatible_preflight():
    before = report(alternate=False)
    assert before.exit_code == 0
    result = pf.compare_after(before.to_json(), report(True))
    assert [(d["purpose"], d["node_id"]) for d in result["unexpected"]] == [("trap", 4)]


def test_control_all_healthy():
    before = report(alternate=False)
    result = pf.compare_after(before.to_json(), report(True, alternate=False))
    assert not result["confirmed_loss"]
    assert not result["unexpected"] and not result["foreseen"]


def test_the_report_id_tells_apart_one_node_from_the_same_node_with_five_healthy_ones():
    assert report(count=1).report_id != report(count=6).report_id
    assert (
        report(count=1).to_json()["destinations_digest"]
        != report(count=6).to_json()["destinations_digest"]
    )
