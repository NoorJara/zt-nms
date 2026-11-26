"""LSP trace over a synthetic LFIB capture: the complete path and every way a trace can stop."""

import json
from pathlib import Path

from ztnms.modules.topology.lsp import TraceRequest, trace

FIXTURE = Path(__file__).resolve().parents[2] / "lab/import/lsp-m13.json"


def run(mutate=None):  # type: ignore[no-untyped-def]
    doc = json.loads(FIXTURE.read_text())
    if mutate:
        mutate(doc)
    return trace(TraceRequest.model_validate(doc))


def test_a_complete_lsp_is_followed_hop_by_hop() -> None:
    res = run()
    assert res["outcome"] == "complete"
    actions = [(h["router"], h["action"]) for h in res["hops"]]  # type: ignore[attr-defined]
    assert actions == [
        ("192.0.2.1", "push"),
        ("192.0.2.2", "swap"),
        ("192.0.2.3", "egress"),  # implicit null: the penultimate hop pops
    ]
    assert res["hops"][1]["in_label"] == 100  # type: ignore[index]
    assert res["hops"][1]["out_label"] == 200  # type: ignore[index]


def test_a_missing_entry_says_where_the_lsp_breaks() -> None:
    def drop(doc):  # type: ignore[no-untyped-def]
        doc["snapshot"]["routers"][1]["lfib"] = []

    res = run(drop)
    assert res["outcome"] == "no_entry"
    assert "192.0.2.2" in str(res["detail"])


def test_a_label_loop_is_detected() -> None:
    def loop(doc):  # type: ignore[no-untyped-def]
        doc["snapshot"]["routers"][2]["lfib"] = [
            {"in_label": 200, "out_label": 100, "next_hop": "192.0.2.2"}
        ]

    assert run(loop)["outcome"] == "loop"


def test_unknown_origin_binding_and_hop() -> None:
    assert run(lambda d: d.update(origin="192.0.2.99"))["outcome"] == "unknown_origin"
    assert run(lambda d: d.update(fec="203.0.113.0/24"))["outcome"] == "no_binding"

    def gone(doc):  # type: ignore[no-untyped-def]
        doc["snapshot"]["routers"][1]["lfib"][0]["next_hop"] = "192.0.2.77"

    assert run(gone)["outcome"] == "unknown_hop"


def test_a_capture_with_repeated_routers_or_labels_is_rejected() -> None:
    import pytest
    from pydantic import ValidationError

    doc = json.loads(FIXTURE.read_text())
    doc["snapshot"]["routers"].append(doc["snapshot"]["routers"][0])
    with pytest.raises(ValidationError):
        TraceRequest.model_validate(doc)
    doc = json.loads(FIXTURE.read_text())
    doc["snapshot"]["routers"][1]["lfib"].append(doc["snapshot"]["routers"][1]["lfib"][0])
    with pytest.raises(ValidationError):
        TraceRequest.model_validate(doc)
