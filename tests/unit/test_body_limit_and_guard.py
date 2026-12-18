"""Sign-in throttle and log rotation (audit 2026-12-18)."""

from pathlib import Path

import yaml

from ztnms.web.login_guard import AUDIT_PER_MINUTE, PAIR_MAX, SOURCE_MAX, WINDOW_S, LoginGuard

ROOT = Path(__file__).resolve().parents[2]


def test_only_the_source_that_fails_has_to_wait() -> None:
    now = [1000.0]
    guard = LoginGuard(clock=lambda: now[0])
    for _ in range(PAIR_MAX):
        assert not guard.blocked("admin", "10.0.0.9")
        guard.failed("Admin", "10.0.0.9")
    assert guard.blocked("admin", "10.0.0.9")
    assert not guard.blocked("admin", "10.0.0.1")
    assert guard.unsuspected("10.0.0.1")
    assert not guard.unsuspected("10.0.0.9")
    now[0] += WINDOW_S + 1
    assert not guard.blocked("admin", "10.0.0.9")


def test_one_source_cannot_try_many_names_and_the_audit_is_bounded() -> None:
    now = [1000.0]
    guard = LoginGuard(clock=lambda: now[0])
    for i in range(SOURCE_MAX):
        guard.failed(f"user{i}", "10.0.0.9")
    assert guard.blocked("someone-else", "10.0.0.9")
    assert sum(guard.may_audit() for _ in range(AUDIT_PER_MINUTE * 3)) == AUDIT_PER_MINUTE
    now[0] += 61
    assert guard.may_audit()


def test_every_service_rotates_its_logs() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for name, service in compose["services"].items():
        assert service["logging"]["options"]["max-size"], name


def test_a_good_sign_in_leaves_nothing_counted_against_the_source() -> None:
    guard = LoginGuard(clock=lambda: 1000.0)
    for _ in range(SOURCE_MAX * 2):
        assert not guard.blocked("ana", "10.0.0.1")
        guard.failed("ana", "10.0.0.1")  # counted before the check
        guard.succeeded("ana", "10.0.0.1")
    assert guard.unsuspected("10.0.0.1")
