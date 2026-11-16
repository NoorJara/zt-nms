"""Audit #5: the situations a node's SNMP coverage can be in (pure rule)."""

from ztnms.core.coverage import classify


def cov(**kw: object):  # type: ignore[no-untyped-def]
    base = {
        "snmp_items": 3, "cli_items": 0, "shard_alive": True, "mon_status": "up",
        "last_ok_age_s": 30.0, "min_interval_s": 60,
    }  # fmt: skip
    return classify(**{**base, **kw})  # type: ignore[arg-type]


def test_each_situation_is_told_apart() -> None:
    assert cov().state == "ok"
    assert cov(shard_alive=False).state == "collector_down"
    assert cov(mon_status="down").state == "no_answer"
    assert cov(last_ok_age_s=5000.0).state == "stale"
    assert cov(last_ok_age_s=None).state == "pending"  # no evidence: not verified
    assert cov(snmp_items=0, cli_items=2).state == "cli_only"
    assert cov(snmp_items=0).state == "none"


def test_a_dead_collector_wins_over_what_the_node_status_says() -> None:
    # with the shard down the status comes from the fallback check, and that is said first
    assert cov(shard_alive=False, mon_status="down").state == "collector_down"


def test_stale_is_relative_to_the_items_own_interval() -> None:
    assert cov(last_ok_age_s=700.0, min_interval_s=60).state == "stale"  # > 600 s floor
    assert cov(last_ok_age_s=700.0, min_interval_s=300).state == "ok"  # < 3 x 300 s


def test_the_wording_says_what_could_not_be_verified() -> None:
    assert "no se pudo verificar" in cov(last_ok_age_s=None).detail
    assert cov().quiet
    assert not cov(shard_alive=False).quiet
