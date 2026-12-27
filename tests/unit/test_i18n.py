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


def test_alarm_summary_and_correlation_report_lines_are_translated() -> None:
    from ztnms.i18n import translate_text

    expected = {
        "Qué": "What",
        "Tendencia": "Trend",
        "Potencia fuera de los límites del transceptor (alarm-low) en N1 (198.18.0.1), "
        "interfaz Gi0/1.": "Transceiver power outside limits (alarm-low) on N1 (198.18.0.1), "
        "interface Gi0/1.",
        "Alarma abierta (hace 14 s), pendiente, sin responsable.": "Alarm open (14 s ago), "
        "pending, no owner.",
        "Tramo probable: A ↔ B.": "Probable segment: A ↔ B.",
        "No respondió ninguna vía; estado actual del equipo desconocido. Consola SAFE: La línea "
        "de consola no está confirmada: un administrador debe confirmar en la ficha CLI que va a "
        "este nodo antes de enviarle la credencial.": "No route responded; the device's current "
        "status is unknown. SAFE console: The console line is not confirmed: an administrator "
        "must confirm on the CLI detail page that it goes to this node before the credential is "
        "sent to it.",
    }
    token = i18n.set_language("en")
    try:
        for spanish, english in expected.items():
            assert translate_text(spanish) == english
        assert translate_text("hace 14 s") == "14 s ago"
    finally:
        i18n.reset_language(token)


def test_stored_node_diagnosis_texts_are_translated() -> None:
    from ztnms.i18n import translate_text

    spanish = (
        "2026-12-02 04:54:35 UTC · No se pudo comprobar el estado actual de N1: ninguna vía "
        "respondió. Estado actual del nodo: desconocido. Intentos: ICMP: sin respuesta (tiempo "
        "agotado); SSH en la IP de gestión: autenticación rechazada; consola SAFE: sin consola "
        "asignada."
    )
    token = i18n.set_language("en")
    try:
        said = translate_text(spanish)
    finally:
        i18n.reset_language(token)
    assert said == (
        "2026-12-02 04:54:35 UTC · Could not check the current status of N1: no route "
        "responded. Current state of the node: unknown. Attempts: ICMP: no response (timed "
        "out); SSH on the management IP: authentication rejected; SAFE console: no console "
        "assigned."
    )


def test_a_text_with_an_english_sentence_and_a_spanish_one_is_translated() -> None:
    from ztnms.i18n import translate_text

    token = i18n.set_language("en")
    try:
        said = translate_text(
            "Received power -22 dBm, 2026-12-26 00:29:33 UTC (9 s ago). En el mismo puerto: "
            "transmitted power 2.1 dBm (2026-12-26 00:25:29 UTC)."
        )
    finally:
        i18n.reset_language(token)
    assert "On the same port: transmitted power" in said


def test_alert_titles_stored_in_spanish_show_in_english() -> None:
    from ztnms.i18n import translate_text

    token = i18n.set_language("en")
    try:
        assert (
            translate_text("Interfaz caída — agg-demo-01 Gi0/1")
            == "Interface down — agg-demo-01 Gi0/1"
        )
        assert translate_text("Potencia Rx baja — 10GE1/0/1") == "Low Rx power — 10GE1/0/1"
        # a title the operator wrote stays as written
        assert translate_text("MAC flapping recurrente — SW-1") == "MAC flapping recurrente — SW-1"
    finally:
        i18n.reset_language(token)
