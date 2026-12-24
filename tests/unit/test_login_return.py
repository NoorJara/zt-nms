"""Returning after the session expired: never to a background fragment (bug: bare unstyled HTML)."""

from starlette.requests import Request

from ztnms.web.app import login_return_path


def _request(path: str, query: str = "", headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": query.encode(),
        "headers": raw,
    }
    return Request(scope)


def test_plain_request_returns_to_its_own_path_and_query() -> None:
    assert (
        login_return_path(_request("/inventory/nodes", "site=ZZ1")) == "/inventory/nodes?site=ZZ1"
    )
    assert login_return_path(_request("/")) == "/"


def test_background_request_returns_to_the_page_that_issued_it() -> None:
    request = _request(
        "/ui/home/panels",
        headers={
            "HX-Request": "true",
            "HX-Current-URL": "http://host:8480/m/alerting/?tab=activas",
        },
    )
    assert login_return_path(request) == "/m/alerting/?tab=activas"


def test_background_request_without_current_url_goes_home() -> None:
    assert login_return_path(_request("/ui/home/panels", headers={"HX-Request": "true"})) == "/"


def test_fragments_and_api_are_never_a_return_target() -> None:
    assert login_return_path(_request("/ui/home/panels")) == "/"
    assert login_return_path(_request("/static/css/app.css")) == "/"
    request = _request(
        "/x", headers={"HX-Request": "true", "HX-Current-URL": "http://h/ui/home/failures"}
    )
    assert login_return_path(request) == "/"
