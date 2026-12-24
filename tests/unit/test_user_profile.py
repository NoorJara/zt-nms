import pytest

from ztnms.core import auth


def test_profile_fields_are_normalised() -> None:
    assert auth.clean_profile("  Ana   Pérez ", " Ana@Example.COM ") == (
        "Ana Pérez",
        "ana@example.com",
    )
    assert auth.clean_profile("", "") == (None, None)
    assert auth.clean_profile(None, None) == (None, None)


@pytest.mark.parametrize("mail", ["sin-arroba", "a@b", "@x.com", "a b@x.com", "a@@x.com", "a@x."])
def test_invalid_email_is_rejected(mail: str) -> None:
    with pytest.raises(auth.AuthError):
        auth.clean_profile(None, mail)


def test_a_very_long_name_is_rejected() -> None:
    with pytest.raises(auth.AuthError):
        auth.clean_profile("x" * 121, None)
