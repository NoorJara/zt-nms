import pytest

from ztnms.core.auth import (
    MIN_PASSWORD_LENGTH,
    AuthError,
    check_password_policy,
    generate_password,
    hash_password,
    verify_password,
)
from ztnms.core.roles import UserRole


def test_hash_is_argon2id_and_verifies() -> None:
    h = hash_password("correct horse battery")
    assert h.startswith("$argon2id$")
    assert "correct horse" not in h
    assert verify_password(h, "correct horse battery")
    assert not verify_password(h, "wrong password!!")


def test_verify_never_raises_on_garbage() -> None:
    assert not verify_password("not-a-hash", "whatever")


def test_policy() -> None:
    with pytest.raises(AuthError, match="al menos"):
        check_password_policy("x" * (MIN_PASSWORD_LENGTH - 1))
    with pytest.raises(AuthError, match="igual al usuario"):
        check_password_policy("operador01", username="Operador01")
    check_password_policy("x" * MIN_PASSWORD_LENGTH)


def test_generated_password_meets_policy() -> None:
    check_password_policy(generate_password())


def test_roles_order() -> None:
    assert UserRole.ADMIN.at_least(UserRole.OPERATOR)
    assert UserRole.OPERATOR.at_least(UserRole.VIEWER)
    assert not UserRole.VIEWER.at_least(UserRole.OPERATOR)
    assert UserRole.VIEWER.label == "lectura"
