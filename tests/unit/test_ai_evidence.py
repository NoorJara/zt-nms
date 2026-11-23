from ztnms.modules.ai.evidence import detect


def test_detection_explains_the_numeric_baseline() -> None:
    baseline = [9.0, 11.0] * 8
    typical = detect(10.0, baseline)
    assert typical.state == "normal"
    odd = detect(16.0, baseline)
    assert odd.state == "departure"
    assert odd.mean == 10.0
    assert odd.deviation == 1.0
    assert odd.score == 6.0


def test_insufficient_and_constant_references_are_distinct() -> None:
    assert detect(16.0, [10.0] * 11 + [float("nan")]).state == "insufficient"
    fixed = detect(16.0, [10.0] * 12)
    assert fixed.state == "departure"
    assert fixed.score is None
    assert "constante" in fixed.reason
