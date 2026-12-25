"""Interface language infrastructure: Spanish is the source, a language is one catalog directory."""

import pytest
from fastapi.testclient import TestClient
from jinja2 import DictLoader

from ztnms import i18n
from ztnms.web.app import _jinja_env, create_app


def test_spanish_is_the_default_and_english_is_available() -> None:
    assert i18n.DEFAULT_LANGUAGE == "es"
    assert i18n.available_languages()[0] == "es"
    assert "en" in i18n.available_languages()
    names = dict(i18n.language_choices())
    assert names["es"] == "Español"
    assert names["en"] == "English"


def test_untranslated_text_stays_in_spanish_and_translated_text_changes() -> None:
    token = i18n.set_language("en")
    try:
        assert i18n.gettext("Salir") == "Sign out"
        assert i18n.gettext("Texto que nadie ha traducido") == "Texto que nadie ha traducido"
    finally:
        i18n.reset_language(token)
    assert i18n.gettext("Salir") == "Salir"  # back to the default language outside the request


def test_unknown_language_falls_back_to_the_default() -> None:
    token = i18n.set_language("xx")
    try:
        assert i18n.current_language() == "es"
    finally:
        i18n.reset_language(token)


@pytest.mark.parametrize(
    ("cookie", "header", "expected"),
    [
        (None, None, "es"),
        (None, "en-US,en;q=0.9,es;q=0.8", "en"),
        (None, "fr-FR,fr;q=0.9", "es"),
        (None, "es-CL,es;q=0.9,en;q=0.8", "es"),
        (None, "en;q=0.4,es;q=0.9", "es"),
        ("es", "en-US,en;q=0.9", "es"),  # the explicit choice beats the browser
        ("en", None, "en"),
        ("xx", "en", "en"),  # an unknown cookie is ignored
        (None, "en;q=abc, *;q=0.5, ;;", "es"),
    ],
)
def test_negotiation(cookie: str | None, header: str | None, expected: str) -> None:
    assert i18n.negotiate(cookie, header) == expected


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/m/alerting/", "/m/alerting/"),
        ("//evil.example/x", "/"),
        ("/\\evil.example", "/"),
        ("https://evil.example", "/"),
        ("", "/"),
        (None, "/"),
        ("/ok\nSet-Cookie: a=b", "/"),
    ],
)
def test_redirect_target_is_always_local(target: str | None, expected: str) -> None:
    assert i18n.safe_next(target) == expected


def test_jinja_translates_with_the_request_language() -> None:
    env = _jinja_env(DictLoader({"t": "{{ _('Salir') }}|{{ current_language() }}"}))
    template = env.get_template("t")
    token = i18n.set_language("en")
    try:
        assert template.render() == "Sign out|en"
    finally:
        i18n.reset_language(token)
    assert template.render() == "Salir|es"


def test_every_catalog_has_the_same_messages_as_the_template() -> None:
    """A new text added with ``make i18n-extract`` must reach every language file."""
    from babel.messages.pofile import read_po

    pot = read_po((i18n.LOCALE_DIR / "messages.pot").open("rb"))
    ids = {m.id for m in pot if m.id}
    for code in i18n.available_languages():
        if code == i18n.DEFAULT_LANGUAGE:
            continue
        po = read_po(
            (i18n.LOCALE_DIR / code / "LC_MESSAGES" / "messages.po").open("rb"), locale=code
        )
        assert ids <= {m.id for m in po}, f"{code}: run `make i18n-extract`"


def test_language_selector_sets_the_cookie_and_redirects_locally() -> None:
    client = TestClient(create_app(), follow_redirects=False)
    ok = client.get("/ui/language", params={"lang": "en", "next": "/login"})
    assert ok.status_code == 303
    assert ok.headers["location"] == "/login"
    assert "ztnms_lang=en" in ok.headers["set-cookie"]
    bad = client.get("/ui/language", params={"lang": "en", "next": "//evil.example"})
    assert bad.headers["location"] == "/"
    unknown = client.get("/ui/language", params={"lang": "xx"})
    assert "set-cookie" not in unknown.headers


def test_an_empty_text_stays_empty_in_every_language() -> None:
    """gettext('') returns the catalog header: it must never reach a page."""
    token = i18n._current.set("en")
    try:
        assert i18n.gettext("") == ""
        assert i18n.translate_text("") == ""
        # a pattern whose last placeholder is empty still translates
        assert i18n.translate_text("Cerrada sin recuperación confirmada, el hoy: ok.").startswith(
            "Closed without confirmed recovery"
        )
    finally:
        i18n._current.reset(token)


def test_state_labels_and_catalog_bar_words_have_english() -> None:
    """The labels that code and templates build as plain Spanish words reach the English catalog."""
    from ztnms.i18n import translate_text

    expected = {
        "completo": "complete",
        "programado": "scheduled",
        "correcto": "successful",
        "modo de catálogo de fábrica": "factory catalog mode",
        "Environment (fuentes, ventiladores)": "Environment (power supplies, fans)",
        "Encontrados": "Found",
        "por activar": "to activate",
    }
    token = i18n.set_language("en")
    try:
        for spanish, english in expected.items():
            assert translate_text(spanish) == english
    finally:
        i18n.reset_language(token)


def test_built_summaries_and_chat_json_are_translated() -> None:
    """A summary that appends a second sentence, a text with a trailing period built apart and the
    JSON the chat draws all reach English; codes and links are left alone."""
    token = i18n.set_language("en")
    try:
        summary = (
            "N1 (172.31.10.9) responde al chequeo de alcanzabilidad (hace 3 min)."
            " Además, 2 hallazgo(s) con evidencia."
        )
        out = i18n.translate_text(summary)
        assert "reachability check" in out
        assert "In addition, 2 finding(s)" in out
        assert i18n.translate_text(
            "Sitio S1: 1 de 3 nodos responden, 1 sin respuesta, 1 con aviso y 0 sin monitoreo."
        ) == (
            "Site S1: 1 of 3 nodes respond, 1 with no response, 1 with warning and 0 unmonitored."
        )
        payload = {
            "scope": "Alcance: x",
            "href": "/inventory/nodes/1",
            "kind": "observed",
            "list": ["Cerrar"],
            "n": 3,
        }
        done = i18n.translate_json(payload)
        assert done["href"] == "/inventory/nodes/1"
        assert done["kind"] == "observed"
        assert done["list"] == ["Close"]
        assert done["n"] == 3
    finally:
        i18n.reset_language(token)


def test_operator_text_is_not_translated_by_the_literal_filter() -> None:
    """A document's own words must stay as written even when they equal a catalog entry."""
    from jinja2 import Environment

    env = Environment(autoescape=True, finalize=i18n.finalize)
    i18n.install_jinja(env)
    token = i18n.set_language("en")
    try:
        plain = env.from_string("{{ t }}").render(t="Potencia")
        literal = env.from_string("{{ t|literal }}").render(t="Potencia <b>")
    finally:
        i18n.reset_language(token)
    assert plain == "Power"
    assert literal == "Potencia &lt;b&gt;"
