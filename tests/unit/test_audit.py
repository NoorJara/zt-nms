from ztnms.core.audit import MASK, _csv_safe, changes, scrub


def test_scrub_masks_secret_fields_at_any_depth() -> None:
    data = {
        "name": "perfil",
        "community": "public",
        "auth_key": "k1",
        "nested": {"priv_key": "k2", "password_hash": "h", "ok": 1, "list": [{"token": "t"}]},
        "secret_enc": b"\x00\x01",
    }
    out = scrub(data)
    assert out["name"] == "perfil"
    assert out["community"] == MASK
    assert out["auth_key"] == MASK
    assert out["nested"]["priv_key"] == MASK
    assert out["nested"]["password_hash"] == MASK
    assert out["nested"]["ok"] == 1
    assert out["nested"]["list"][0]["token"] == MASK
    assert out["secret_enc"] == MASK


def test_scrub_is_json_safe_and_bounded() -> None:
    out = scrub({"ip": object(), "blob": b"abc", "long": "x" * 5000})
    assert isinstance(out["ip"], str)
    assert out["blob"] == "<3 bytes>"
    assert len(out["long"]) == 500


def test_changes_keeps_only_modified_fields() -> None:
    before = {"role": "viewer", "active": True, "gone": 1}
    after = {"role": "admin", "active": True}
    assert changes(before, after) == (
        {"role": "viewer", "gone": 1},
        {"role": "admin", "gone": None},
    )


def test_csv_formula_injection_neutralised() -> None:
    assert _csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _csv_safe("normal") == "normal"
