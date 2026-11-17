"""Audit #4: the session cookie is Secure only when the web sits behind HTTPS (ZTNMS_WEB_HTTPS).
A Secure cookie is never sent back over plain HTTP, so with the flag on, a login over HTTP does not
work (the install guide says so); behind HTTPS it does."""

from fastapi.testclient import TestClient

from tests.integration.webtools import csrf_from, make_user
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.web.app import create_app


def test_the_session_cookie_is_secure_only_behind_https(settings: Settings) -> None:
    from tests.integration.webtools import PASSWORD

    mods = load_modules(["about"])
    for flag in (True, False):
        s = settings.model_copy(update={"web_https": flag})
        user = make_user(s, UserRole.VIEWER, tag=f"sec{int(flag)}")
        scheme = "https" if flag else "http"
        with TestClient(create_app(s, mods), base_url=f"{scheme}://testserver",
                        follow_redirects=False) as c:  # fmt: skip
            page = c.get("/login")
            r = c.post("/login", data={"username": user, "password": PASSWORD,
                                       "login_csrf": csrf_from(page.text)})  # fmt: skip
            assert r.status_code == 303
            set_cookie = " ".join(r.headers.get_list("set-cookie"))
            assert ("Secure" in set_cookie) is flag
            assert "HttpOnly" in set_cookie


def test_with_the_flag_on_a_login_over_plain_http_does_not_get_in(settings: Settings) -> None:
    from tests.integration.webtools import PASSWORD

    s = settings.model_copy(update={"web_https": True})
    user = make_user(s, UserRole.VIEWER, tag="sechttp")
    with TestClient(create_app(s, load_modules(["about"])), base_url="http://testserver",
                    follow_redirects=False) as c:  # fmt: skip
        page = c.get("/login")
        r = c.post("/login", data={"username": user, "password": PASSWORD,
                                   "login_csrf": csrf_from(page.text), "next": "/"})  # fmt: skip
        assert r.status_code != 303  # the Secure login-CSRF cookie never came back
