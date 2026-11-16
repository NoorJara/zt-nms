"""The POP state rule (D1): down only if every measured node is down; partial if some is."""

import pytest

from ztnms.core.site_status import classify


@pytest.mark.parametrize(
    ("counts", "state"),
    [
        ({"up": 0, "warning": 0, "down": 0, "unmonitored": 0, "alerts": 0}, "empty"),
        ({"up": 0, "warning": 0, "down": 0, "unmonitored": 3, "alerts": 0}, "unknown"),
        ({"up": 0, "warning": 0, "down": 2, "unmonitored": 0, "alerts": 0}, "down"),
        (
            {"up": 0, "warning": 0, "down": 1, "unmonitored": 4, "alerts": 0},
            "down",
        ),
        ({"up": 1, "warning": 0, "down": 1, "unmonitored": 0, "alerts": 0}, "partial"),
        ({"up": 0, "warning": 1, "down": 1, "unmonitored": 0, "alerts": 0}, "partial"),
        ({"up": 2, "warning": 1, "down": 0, "unmonitored": 0, "alerts": 0}, "warn"),
        ({"up": 2, "warning": 0, "down": 0, "unmonitored": 0, "alerts": 1}, "warn"),
        ({"up": 2, "warning": 0, "down": 0, "unmonitored": 1, "alerts": 0}, "ok"),
    ],
)
def test_the_rule(counts: dict[str, int], state: str) -> None:
    assert classify(**counts).state == state


def test_labels_and_detail() -> None:
    st = classify(up=1, warning=0, down=1, unmonitored=1, alerts=2)
    assert (st.label, st.level) == ("Parcial", "down")
    assert "1 caídos" in st.detail
    assert "2 alerta(s) abierta(s)" in st.detail
    assert (
        classify(up=0, warning=0, down=0, unmonitored=0, alerts=0).detail
        == "El POP no tiene nodos."
    )
