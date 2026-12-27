"""Pre-update check (``core/preflight``): pure analysis on synthetic snapshots (no database).

Addresses are from 198.18.0.0/15; nothing here comes from a real network.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

import pytest

from ztnms.core import preflight as pf
from ztnms.core.preflight_cli import (
    assert_no_secrets,
    coverage_of,
    post_exit_code,
    reference_matches_its_id,
    reference_usable,
)


def node(i: int, ip: str, **kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": i,
        "origin": "manual",
        "site_id": 1,
        "mgmt_ip": ip,
        "sys_name": f"N{i}",
        "display_name": None,
        "role": "acsr",
        "snmp_credential_id": None,
        "cli_method": "ssh",
        "cli_port": None,
        "console_server_id": None,
        "console_port": None,
        "console_credential_id": None,
    }
    return base | kw


def snap(revision: str, version: str, nodes: list[dict[str, object]], **kw: object) -> pf.Snapshot:
    s = pf.Snapshot(
        revisions=[revision, "about_0001"],
        version=version,
        nodes=nodes,
        sites={1: {"id": 1, "snmp_credential_id": None, "cli_method": None, "cli_port": None}},
        cli_links=[{"id": 1, "scope": "default", "scope_id": 0, "credential_id": 7, "position": 0}],
        snmp_profiles={1: {"id": 1, "version": "v2c", "use_for_traps": True}},
        settings={pf.DEFAULT_SNMP_KEY: 1},
        ssh_transition_until="2099-12-31",  # a «report» transition enabled for nodes up to id 100
        ssh_transition_max_node=100,
    )
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def run(s: pf.Snapshot, version: str | None = None) -> pf.Report:
    return pf.analyze(
        s, old_version=version or s.version, target_version="0.21.5", target_revision=52
    )


def test_ssh_without_verified_key_is_a_loss_from_before_the_identity_rules() -> None:
    r = run(snap("0046", "0.18.0", [node(1, "198.18.0.1")]))
    assert r.exit_code == pf.EXIT_LOSS
    [f] = [f for f in r.findings if f["purpose"] == "ssh"]
    assert (f["severity"], f["before"], f["after"]) == ("loss", "operativo", "pendiente")
    assert "198.18.0.1:22" in f["message"]
    assert f["evidence"] == "ausente" and f["observed"] == "unknown"


def test_a_trusted_key_for_that_exact_port_keeps_the_access() -> None:
    keys = [{"node_id": 1, "port": 22, "state": "trusted"}]
    r = run(snap("0046", "0.18.0", [node(1, "198.18.0.1")], host_keys=keys))
    assert not [f for f in r.findings if f["purpose"] == "ssh"]
    other_port = [{"node_id": 1, "port": 2222, "state": "trusted"}]
    r = run(snap("0046", "0.18.0", [node(1, "198.18.0.1")], host_keys=other_port))
    assert [f for f in r.findings if f["purpose"] == "ssh"]


def test_a_key_on_the_console_line_port_does_not_keep_the_management_access() -> None:
    """A3-02: from 0053 a key of the console server is not the device's. An older database has no
    scope: the migration files a key on the node's console-line port under the console."""
    line = node(1, "198.18.0.1", console_server_id=5, console_port=22)
    keys = [{"node_id": 1, "port": 22, "state": "trusted"}]  # no scope: before 0053
    r = run(snap("0046", "0.18.0", [line], host_keys=keys))
    assert [f for f in r.findings if f["purpose"] == "ssh"]  # the device must be verified again
    # ... and it is a LOSS the operator must accept: with the old code that key kept the session working
    assert [f["severity"] for f in r.findings if f["purpose"] == "ssh"] == ["loss"]
    assert r.exit_code == 20
    explicit = [{"node_id": 1, "port": 22, "state": "trusted", "scope": "mgmt"}]  # from 0053
    r = run(snap("0053", "0.21.5", [line], host_keys=explicit))
    assert not [f for f in r.findings if f["purpose"] == "ssh"]
    other = [{"node_id": 1, "port": 22, "state": "trusted", "scope": "console"}]
    r = run(snap("0053", "0.21.5", [line], host_keys=other))
    assert [f for f in r.findings if f["purpose"] == "ssh"]


def test_destinations_are_compared_one_by_one_not_by_totals() -> None:
    """Two installations with the same total of trusted keys: different nodes lose their access."""
    nodes = [node(1, "198.18.0.1"), node(2, "198.18.0.2")]
    a = run(
        snap("0046", "0.18.0", nodes, host_keys=[{"node_id": 1, "port": 22, "state": "trusted"}])
    )
    b = run(
        snap("0046", "0.18.0", nodes, host_keys=[{"node_id": 2, "port": 22, "state": "trusted"}])
    )
    assert a.totals["loss"] == b.totals["loss"] == 1
    assert [f["node_id"] for f in a.findings if f["severity"] == "loss"] == [2]
    assert [f["node_id"] for f in b.findings if f["severity"] == "loss"] == [1]
    assert a.report_id != b.report_id


def test_a_trusted_safe_key_does_not_cover_the_unverified_management_access_of_the_node() -> None:
    server = {1: {"id": 1, "name": "cs1", "host": "198.18.1.1", "method": "ssh"}}
    n = node(1, "198.18.0.1", console_server_id=1, console_port=2001, console_credential_id=8)
    binding = pf.safe_binding(n, server[1])
    consent = [{"node_id": 1, "kind": "safe", "binding": binding, "username": "ana"}]
    r = run(snap("0048", "0.19.0", [n], console_servers=server, consents=consent))
    purposes = {f["purpose"] for f in r.findings}
    assert "ssh" in purposes and "safe" not in purposes  # the console stays; management does not


def test_a_changed_or_revoked_key_is_left_out_of_the_check() -> None:
    keys = [{"node_id": 1, "port": 22, "state": "revoked"}]
    r = run(snap("0046", "0.18.0", [node(1, "198.18.0.1")], host_keys=keys))
    assert r.totals["loss"] == 0
    [f] = r.findings
    assert f["severity"] == "existing" and "revocada" in f["note"]


def test_a_previous_login_is_not_evidence_of_identity() -> None:
    """Observed activity never turns into a verified key."""
    s = snap("0046", "0.18.0", [node(1, "198.18.0.1")], cli_reach={1: {"state": "ready"}})
    [f] = run(s).findings
    assert f["observed"] == "yes" and f["after"] == "pendiente" and f["severity"] == "loss"


def trusted_key(node_id: int, fp: str = "SHA256:a") -> dict[str, object]:
    return {"node_id": node_id, "port": 22, "state": "trusted", "fingerprint": fp}


def ssh_finding(r: pf.Report) -> dict[str, object]:
    [f] = [f for f in r.findings if f["purpose"] == "ssh"]
    return f


def test_case_1_unverified_but_operative_through_the_report_transition_is_a_loss() -> None:
    f = ssh_finding(run(snap("0046", "0.18.0", [node(1, "198.18.0.1")])))
    assert (f["severity"], f["before_reason"]) == ("loss", "transition")
    assert "transición «report» vigente" in str(f["message"])


def test_case_2_unverified_and_blocked_by_enforce_is_not_a_new_loss() -> None:
    s = snap(
        "0046",
        "0.18.0",
        [node(1, "198.18.0.1")],
        ssh_transition_until=None,
        ssh_transition_max_node=None,
    )
    f = ssh_finding(run(s))
    assert (f["severity"], f["before_reason"], f["before"]) == ("existing", "enforce", "pendiente")
    assert run(s).exit_code == pf.EXIT_COMPATIBLE


def test_case_3_a_previously_verified_key_keeps_working() -> None:
    r = run(snap("0046", "0.18.0", [node(1, "198.18.0.1")], host_keys=[trusted_key(1)]))
    assert not r.findings


def test_case_4_a_changed_key_was_already_stopped_and_is_left_out() -> None:
    keys = [
        trusted_key(1),
        {"node_id": 1, "port": 22, "state": "pending", "fingerprint": "SHA256:other"},
    ]
    f = ssh_finding(run(snap("0046", "0.18.0", [node(1, "198.18.0.1")], host_keys=keys)))
    assert (f["severity"], f["before_reason"]) == ("existing", "changed")


def test_case_5_an_expired_transition_means_it_was_already_blocked() -> None:
    s = snap("0046", "0.18.0", [node(1, "198.18.0.1")], ssh_transition_until="2026-01-01")
    f = ssh_finding(
        pf.analyze(
            s,
            old_version="0.18.0",
            target_version="0.21.5",
            target_revision=52,
            today=date(2026, 12, 26),
        )
    )
    assert (f["severity"], f["before_reason"]) == ("existing", "transition_expired")
    live = pf.analyze(
        s,
        old_version="0.18.0",
        target_version="0.21.5",
        target_revision=52,
        today=date(2025, 12, 26),
    )
    assert (
        ssh_finding(live)["severity"] == "loss"
    )  # the same data is a loss while the transition is live


def test_a_node_created_after_the_transition_was_enabled_was_never_covered() -> None:
    s = snap("0046", "0.18.0", [node(7, "198.18.0.7")], ssh_transition_max_node=5)
    assert ssh_finding(run(s))["before_reason"] == "transition_not_covered"


def test_case_6_telnet_operative_without_the_consent_requirement_is_a_loss() -> None:
    n = node(1, "198.18.0.1", cli_method="telnet")
    [f] = run(snap("0046", "0.18.0", [n])).findings
    assert (f["purpose"], f["severity"], f["before"]) == ("telnet", "loss", "operativo")


def test_pending_before_and_after_does_not_block() -> None:
    keys = [{"node_id": 1, "port": 22, "state": "pending"}]
    r = run(snap("0052", "0.21.2", [node(1, "198.18.0.1")], host_keys=keys))
    assert r.exit_code == pf.EXIT_COMPATIBLE
    assert r.totals["existing"] == 1 and r.totals["loss"] == 0


def test_telnet_authorization_lost_in_the_jump_from_0047_to_0048() -> None:
    n = node(1, "198.18.0.1", cli_method="telnet")
    binding = pf.telnet_binding("198.18.0.1", 23, [7])
    consent = [{"node_id": 1, "kind": "telnet", "binding": binding, "username": "ana"}]
    from_0047 = run(snap("0047", "0.19.0", [n], consents=consent))
    assert [f["severity"] for f in from_0047.findings if f["purpose"] == "telnet"] == ["loss"]
    from_0048 = run(snap("0048", "0.19.0", [n], consents=consent))
    assert not [f for f in from_0048.findings if f["purpose"] == "telnet"]


def test_a_consent_that_was_already_voided_is_not_restored_or_counted_as_new() -> None:
    n = node(1, "198.18.0.1", cli_method="telnet")
    voided = [{"node_id": 1, "kind": "telnet", "binding": None, "username": None}]
    r = run(snap("0050", "0.19.2", [n], consents=voided))
    [f] = r.findings
    assert f["severity"] == "existing" and f["before"] == "pendiente"


def test_a_consent_for_another_address_does_not_cover_the_node() -> None:
    n = node(1, "198.18.0.1", cli_method="telnet")
    other = pf.telnet_binding("198.18.0.99", 23, [7])
    consent = [{"node_id": 1, "kind": "telnet", "binding": other, "username": "ana"}]
    r = run(snap("0050", "0.19.2", [n], consents=consent))
    assert [f["severity"] for f in r.findings] == ["existing"]


def test_traps_dedicated_shared_and_inherited_profiles() -> None:
    profiles = {
        1: {"id": 1, "version": "v2c", "use_for_traps": True},  # shared community, flagged
        2: {"id": 2, "version": "v2c", "use_for_traps": False},  # query-only profile
    }
    nodes = [
        node(1, "198.18.0.1", snmp_credential_id=1),  # dedicated, flagged: fine
        node(2, "198.18.0.2", snmp_credential_id=2),  # own profile not flagged: loses traps
        node(3, "198.18.0.3"),  # inherits the default (1): fine
    ]
    s = snap("0052", "0.19.0", nodes, snmp_profiles=profiles)
    r = run(s)  # from before ADR-112: any flagged community was accepted from any node
    lost = [f for f in r.findings if f["purpose"] == "trap"]
    assert [(f["node_id"], f["severity"]) for f in lost] == [(2, "loss")]
    again = run(snap("0052", "0.19.1", nodes, snmp_profiles=profiles))
    assert [
        f for f in again.findings if f["purpose"] == "trap"
    ] == []  # nothing changes from 0.19.1 on


def test_several_flagged_profiles_before_adr_112_is_reported_as_a_risk_not_resolved() -> None:
    profiles = {
        1: {"id": 1, "version": "v2c", "use_for_traps": True},
        2: {"id": 2, "version": "v2c", "use_for_traps": True},
        3: {"id": 3, "version": "v2c", "use_for_traps": False},
    }
    s = snap(
        "0052", "0.19.0", [node(1, "198.18.0.1", snmp_credential_id=3)], snmp_profiles=profiles
    )
    [f] = [f for f in run(s).findings if f["purpose"] == "trap"]
    assert f["severity"] == "loss"
    assert "no hay evidencia de cuál" in f["message"]
    assert f["observed"] == "unknown"


def test_report_is_idempotent_and_has_no_volatile_data() -> None:
    s = snap("0046", "0.18.0", [node(1, "198.18.0.1"), node(2, "198.18.0.2")])
    a, b = run(s), run(s)
    assert a.report_id == b.report_id
    assert json.dumps(a.to_json(), sort_keys=True) == json.dumps(b.to_json(), sort_keys=True)
    assert "generated_at" not in json.dumps(a.to_json())


def test_the_json_contains_no_secret_fields() -> None:
    s = snap("0046", "0.18.0", [node(1, "198.18.0.1")])
    text = json.dumps(run(s).to_json())
    assert_no_secrets(text)
    for word in ("password", "community", "secret_enc", "private"):
        assert word not in text.lower()


def test_unreadable_schema_or_unknown_version_is_incomplete_not_guessed() -> None:
    s = snap("0046", "0.18.0", [node(1, "198.18.0.1")])
    s.revisions = []
    assert run(s).exit_code == pf.EXIT_INCOMPLETE
    s2 = snap("0046", "desconocida", [node(1, "198.18.0.1")])
    assert run(s2).exit_code == pf.EXIT_INCOMPLETE
    s3 = snap(
        "0099", "0.99.0", [node(1, "198.18.0.1")]
    )  # a newer database: not a downgrade analysis
    assert run(s3).exit_code == pf.EXIT_INCOMPLETE
    s4 = pf.Snapshot(problems=["no se pudo leer"])
    assert run(s4).exit_code == pf.EXIT_INCOMPLETE


def test_compatible_when_nothing_is_lost() -> None:
    keys = [{"node_id": 1, "port": 22, "state": "trusted"}]
    r = run(snap("0046", "0.19.1", [node(1, "198.18.0.1")], host_keys=keys))
    assert r.exit_code == pf.EXIT_COMPATIBLE and not r.findings


def test_after_the_update_foreseen_unexpected_and_pending_are_told_apart() -> None:
    before = run(snap("0046", "0.18.0", [node(1, "198.18.0.1"), node(2, "198.18.0.2")]))
    ref = before.to_json()
    # a loss the preflight never saw (a destination missing from the reference) and one it did
    ref["destinations"] = [d for d in ref["destinations"] if d["node_id"] == 1] + [
        {
            "key": "ssh:3:198.18.0.3:22",
            "purpose": "ssh",
            "node_id": 3,
            "target": "198.18.0.3:22",
            "before": True,
            "after": False,
            "observed": "unknown",
        }
    ]
    now = run(
        snap(
            "0052", "0.21.5", [node(1, "198.18.0.1"), node(2, "198.18.0.2"), node(3, "198.18.0.3")]
        ),
        version="0.21.5",
    )
    result = pf.compare_after(ref, now)
    assert [i["node_id"] for i in result["foreseen"]] == [1]
    assert [i["node_id"] for i in result["pending_no_evidence"]] == [2]  # absent from the reference
    assert [i["node_id"] for i in result["unexpected"]] == [
        3
    ]  # lost, never warned: a preflight bug
    assert result["confirmed_loss"] is True
    cov = coverage_of(now)
    assert cov["ssh"] == {"operative": 0, "total": 3}  # coverage, separate from service health


def atn04_only_pair() -> tuple[pf.Report, pf.Report]:
    """The `loss` lab case reduced to ATN-04: SSH verified on both nodes, so the ONLY loss is the trap
    of the node whose own profile is not flagged (any flagged community was accepted before 0.19.1)."""
    profiles = {
        1: {"id": 1, "version": "v2c", "use_for_traps": True},
        2: {"id": 2, "version": "v2c", "use_for_traps": False},
    }
    keys = [{"node_id": i, "port": 22, "state": "trusted", "fingerprint": f"f{i}"} for i in (1, 2)]
    nodes = [node(1, "198.18.0.1"), node(2, "198.18.0.2", snmp_credential_id=2)]
    before = run(snap("0046", "0.18.0", nodes, snmp_profiles=profiles, host_keys=keys))
    now = run(
        snap("0052", "0.21.5", nodes, snmp_profiles=profiles, host_keys=keys), version="0.21.5"
    )
    return before, now


def test_atn04_as_the_only_loss_is_foreseen_counted_and_makes_recheck_exit_50() -> None:
    before, now = atn04_only_pair()
    assert [(f["purpose"], f["severity"]) for f in before.findings] == [("trap", "loss")]
    assert not [
        d for d in now.destinations if d["purpose"] == "trap" and d["node_id"] == 2
    ]  # the new rules no longer list it
    result = pf.compare_after(before.to_json(), now)
    assert [(i["purpose"], i["node_id"]) for i in result["foreseen"]] == [("trap", 2)]
    assert result["unexpected"] == [] and result["confirmed_loss"] is True
    assert coverage_of(now, before.to_json())["trap"] == {
        "operative": 1,
        "total": 2,
    }  # 1/2, never 1/1
    assert coverage_of(now)["trap"] == {
        "operative": 1,
        "total": 1,
    }  # why the old number said «all fine»
    assert post_exit_code(result, accepted=False) == pf.EXIT_APPLIED_WITH_LOSS  # --recheck
    assert (
        post_exit_code(result, accepted=True) == pf.EXIT_COMPATIBLE
    )  # right after the accepted update


def test_every_accepted_loss_must_come_back_as_foreseen() -> None:
    """The check the lab script missed: accepted set == foreseen set (3 accepted, 2 shown passed)."""
    before, now = atn04_only_pair()
    accepted = {
        (f["purpose"], f["node_id"], f["target"])
        for f in before.findings
        if f["severity"] == "loss"
    }
    result = pf.compare_after(before.to_json(), now)
    shown = {(i["purpose"], i["node_id"], i["target"]) for i in result["foreseen"]}
    assert shown == accepted


def test_a_destination_that_vanishes_while_its_node_lives_is_an_unexpected_loss() -> None:
    before = run(snap("0046", "0.18.0", [node(1, "198.18.0.1", cli_method="telnet")]))
    # the node still exists but the new analysis has no destination for it (no CLI method any more)
    now = run(snap("0052", "0.21.5", [node(1, "198.18.0.1", cli_method=None)]), version="0.21.5")
    ref = before.to_json()
    ref["findings"] = []  # not warned
    result = pf.compare_after(ref, now)
    assert [(i["purpose"], i["node_id"]) for i in result["unexpected"]] == [("telnet", 1)]
    assert post_exit_code(result, accepted=True) == pf.EXIT_APPLIED_WITH_LOSS


def test_a_removed_node_is_not_a_loss_of_the_update() -> None:
    before = run(snap("0046", "0.18.0", [node(1, "198.18.0.1", cli_method="telnet")]))
    now = run(snap("0052", "0.21.5", []), version="0.21.5")  # the operator deleted the node
    result = pf.compare_after(before.to_json(), now)
    assert ("telnet", 1) in [(i["purpose"], i["node_id"]) for i in result["removed"]]
    assert (
        result["foreseen"] == []
        and result["unexpected"] == []
        and result["confirmed_loss"] is False
    )
    assert coverage_of(now, before.to_json()) == {}


def safe_snap(server_name: str) -> pf.Snapshot:
    nodes = [node(1, "198.18.0.1", console_server_id=7, console_port=2001, console_credential_id=3)]
    server = {"id": 7, "name": server_name, "host": "198.18.0.50", "method": "telnet"}
    binding = {
        "server_id": 7,
        "host": "198.18.0.50",
        "method": "telnet",
        "line": 2001,
        "credential_id": 3,
    }
    consent = [{"node_id": 1, "kind": "safe", "binding": binding, "username": "ana"}]
    return snap("0052", "0.21.5", nodes, console_servers={7: server}, consents=consent)


def test_renaming_a_console_server_is_not_a_loss() -> None:
    """The destination is the server's id and the line; the name is only what is shown."""
    before = run(safe_snap("consola-a"), version="0.21.5")
    now = run(safe_snap("consola-b"), version="0.21.5")
    result = pf.compare_after(before.to_json(), now)
    assert result["unexpected"] == []
    assert result["confirmed_loss"] is False
    assert coverage_of(now, before.to_json())["safe"] == {"operative": 1, "total": 1}


def test_a_reference_must_say_what_its_id_says_and_list_destinations() -> None:
    ref = atn04_only_pair()[0].to_json()
    assert reference_matches_its_id(ref)
    assert not reference_matches_its_id({**ref, "findings": []})  # edited body
    assert not reference_matches_its_id({k: v for k, v in ref.items() if k != "report_id"})


def test_editing_a_destination_of_the_reference_breaks_its_id() -> None:
    before, _ = atn04_only_pair()
    ref = before.to_json()
    assert reference_usable(ref)
    edited = json.loads(json.dumps(ref))
    row = next(d for d in edited["destinations"] if d["before"])
    row["before"] = False  # a loss turned into «it never worked»: the id still said otherwise
    assert not reference_matches_its_id(edited)
    assert not reference_usable(edited)
    assert not reference_usable({**ref, "schema": 1})  # a reference of another version of the check


@pytest.mark.parametrize("field", ["purpose", "node_id", "target", "before", "after", "key"])
def test_every_field_the_comparison_reads_is_covered_by_the_id(field: str) -> None:
    ref = atn04_only_pair()[0].to_json()
    edited = json.loads(json.dumps(ref))
    row = edited["destinations"][0]
    row[field] = (not row[field]) if isinstance(row[field], bool) else f"{row[field]}-x"
    assert not reference_matches_its_id(edited)
    assert not reference_usable(edited)


def test_an_older_schema_is_refused_even_when_its_id_is_consistent() -> None:
    ref = atn04_only_pair()[0].to_json()
    older = json.loads(json.dumps(ref))
    older["schema"] = pf.SCHEMA_VERSION - 1
    body = {
        k: older.get(k)
        for k in (
            "destinations_digest",
            "schema",
            "source",
            "target",
            "config",
            "findings",
            "incomplete",
        )
    }
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    older["report_id"] = hashlib.sha256(canon.encode()).hexdigest()[:16]
    assert reference_matches_its_id(older)  # internally consistent...
    assert not reference_usable(older)  # ...but not of this version of the check


def test_a_legitimate_report_without_destinations_is_still_usable() -> None:
    empty = run(snap("0046", "0.18.0", []))
    assert empty.to_json()["destinations"] == []
    assert reference_usable(empty.to_json())


def test_a_foreseen_safe_loss_stays_foreseen_when_the_server_is_renamed() -> None:
    old = safe_snap("consola-a")
    old.revisions, old.consents, old.version = (
        ["0046", "about_0001"],
        [],
        "0.18.0",
    )  # no consent then
    before = run(old, version="0.18.0")
    assert "safe" in [f["purpose"] for f in before.findings if f["severity"] == "loss"]
    renamed = safe_snap("consola-b")
    renamed.consents = []  # 0048 voided the authorization: it is the foreseen loss
    result = pf.compare_after(before.to_json(), run(renamed, version="0.21.5"))
    assert "safe" in [i["purpose"] for i in result["foreseen"]]
    assert "safe" not in [i["purpose"] for i in result["unexpected"]]


def test_two_rows_with_the_same_key_make_the_comparison_ambiguous() -> None:
    before, now = atn04_only_pair()
    ref = before.to_json()
    ref["destinations"] = [*ref["destinations"], dict(ref["destinations"][0])]
    with pytest.raises(pf.AmbiguousReportError):
        pf.compare_after(ref, now)


def test_when_no_node_of_the_reference_is_left_the_result_is_not_called_compatible() -> None:
    before = run(snap("0046", "0.18.0", [node(1, "198.18.0.1", cli_method="telnet")]))
    now = run(snap("0052", "0.21.5", []), version="0.21.5")
    assert pf.compare_after(before.to_json(), now)["reference_nodes_left"] == []


# ruff: noqa: PT018, E501


def _two_flagged_profiles(effective: int, *, row_order_reversed: bool = False) -> pf.Snapshot:
    nodes = [
        node(1, "198.18.0.1", cli_method="telnet", snmp_credential_id=effective),
        node(2, "198.18.0.2", cli_method="telnet", snmp_credential_id=1),
    ]
    if row_order_reversed:
        nodes.reverse()
    profiles = {
        1: {"id": 1, "version": "v2c", "use_for_traps": True},
        2: {"id": 2, "version": "v2c", "use_for_traps": True},
    }
    return snap("0046", "0.18.0", nodes, snmp_profiles=profiles)


def test_changing_the_effective_profile_of_a_destination_changes_the_report_id() -> None:
    """F-05 (external review, closure of lot 1): same rows, same findings, another profile that sends."""
    a = run(_two_flagged_profiles(effective=1))
    b = run(_two_flagged_profiles(effective=2))
    assert [f["purpose"] for f in a.findings] == [f["purpose"] for f in b.findings]  # same findings
    assert a.report_id != b.report_id


def test_only_the_order_of_the_rows_does_not_change_the_report_id() -> None:
    a = run(_two_flagged_profiles(effective=1))
    b = run(_two_flagged_profiles(effective=1, row_order_reversed=True))
    assert a.report_id == b.report_id


def test_the_same_state_gives_the_same_id_and_scope_holds_no_secret() -> None:
    a = run(_two_flagged_profiles(effective=1))
    assert a.report_id == run(_two_flagged_profiles(effective=1)).report_id
    scopes = {d["scope"] for d in a.to_json()["destinations"] if d["purpose"] == "trap"}
    assert scopes == {"snmp-profile:1:nodo"} or all(s.startswith("snmp-profile:") for s in scopes)


def test_a_shared_port_key_from_0052_is_reported_as_a_loss_with_its_reason() -> None:
    """Management and the console line both use port 22 and one trusted key exists (0052, no scope). The
    old code accepted it for the device; the migration files it under the console, so the device must
    be verified again: that is a loss the operator accepts, never an «already pending» item (exit 0)."""
    line = node(1, "198.18.0.1", console_server_id=5, console_port=22)
    keys = [{"node_id": 1, "port": 22, "state": "trusted", "fingerprint": "SHA256:lab"}]
    r = run(snap("0052", "0.21.4", [line], host_keys=keys))
    ssh = [f for f in r.findings if f["purpose"] == "ssh"]
    assert [(f["severity"], f["before"], f["after"]) for f in ssh] == [
        ("loss", "operativo", "pendiente")
    ]
    assert "no distingue si es del equipo o de la consola" in ssh[0]["message"]
    assert r.exit_code == 20
    # a distinct console port keeps the management key and the update needs nothing
    distinct = node(1, "198.18.0.1", console_server_id=5, console_port=2001)
    r = run(snap("0052", "0.21.4", [distinct], host_keys=keys))
    assert r.exit_code == 0 and not [f for f in r.findings if f["purpose"] == "ssh"]


def test_a_database_that_already_has_scope_is_not_reinterpreted() -> None:
    """From 0053 the stored scope is the truth for BEFORE too: a console key alone leaves the device pending
    both before and after (an old, not a new, problem) and a management key keeps the access."""
    line = node(1, "198.18.0.1", console_server_id=5, console_port=22)
    only_console = [{"node_id": 1, "port": 22, "state": "trusted", "scope": "console"}]
    r = run(snap("0053", "0.21.5", [line], host_keys=only_console))
    assert [f["severity"] for f in r.findings if f["purpose"] == "ssh"] == ["existing"]
