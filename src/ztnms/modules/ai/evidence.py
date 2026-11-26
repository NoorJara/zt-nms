"""Explainable local analysis with fixed read-only tools and stored citations."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from statistics import fmean, pstdev

MIN_BASELINE = 12
MAX_BASELINE = 60
SIGMAS = 3.0


@dataclass(frozen=True, slots=True)
class Detection:
    state: str
    reason: str
    n: int
    current: float | None = None
    mean: float | None = None
    deviation: float | None = None
    score: float | None = None


def detect(current: float | None, baseline: list[float]) -> Detection:
    values = [value for value in baseline[-MAX_BASELINE:] if math.isfinite(value)]
    n = len(values)
    if n < MIN_BASELINE or current is None or not math.isfinite(current):
        return Detection(
            "insufficient", f"Se requieren {MIN_BASELINE} muestras anteriores válidas.", n
        )
    if min(values) == max(values):
        different = current != values[0]
        return Detection(
            "departure" if different else "normal",
            "La referencia es constante. Se compara el valor exacto, sin calcular z-score.",
            n, current, values[0], 0.0,
        )  # fmt: skip
    magnitude = max(abs(min(values)), abs(max(values)), abs(current))
    scaled = [value / magnitude for value in values]
    mean, deviation = fmean(scaled), pstdev(scaled)
    if deviation == 0:
        return Detection(
            "insufficient", "La dispersión queda por debajo de la precisión numérica.", n
        )
    score = abs(current / magnitude - mean) / deviation
    if not math.isfinite(score):
        return Detection("insufficient", "La escala no permite calcular una distancia finita.", n)
    return Detection(
        "departure" if score >= SIGMAS else "normal",
        f"Distancia de la última muestra respecto de la media: umbral de {SIGMAS:g} desviaciones.",
        n, current, mean * magnitude, deviation * magnitude, score,
    )  # fmt: skip


# --- additional detectors (no new dependencies: the product image has no numeric stack) ----------
# Z-score above stays the explainable primary signal. These two give a second and third opinion:
# an isolation forest (how easy is it to isolate the last value among the baseline) and a
# seasonal profile (what is usual at this hour of the day, the part of a Prophet-style decomposition
# that matters for network gauges). Prophet itself is not used: it needs a heavy numeric stack that
# an offline bundle should not carry (ADR-081 addendum).

IFOREST_TREES = 60
IFOREST_SAMPLE = 48
IFOREST_THRESHOLD = 0.65
SEASON_MIN_PER_HOUR = 4
SEASON_SIGMAS = 3.5


def _c(n: int) -> float:
    """Average path length of an unsuccessful search in a binary tree of ``n`` points."""
    if n <= 1:
        return 0.0
    return 2.0 * (math.log(n - 1) + 0.5772156649) - 2.0 * (n - 1) / n


def _path(x: float, points: list[float], rng: random.Random, depth: int, limit: int) -> float:
    """Depth at which ``x`` ends alone among ``points`` (which include ``x``) in one random tree."""
    if len(points) <= 1:
        return float(depth)
    if depth >= limit:
        return depth + _c(len(points))
    low, high = min(points), max(points)
    if low == high:
        return depth + _c(len(points))
    cut = rng.uniform(low, high)
    side = [p for p in points if (p < cut) == (x < cut)]
    return _path(x, side, rng, depth + 1, limit)


def isolation_score(current: float, baseline: list[float]) -> float | None:
    """Isolation-forest anomaly score in (0, 1] of ``current`` against ``baseline`` (deterministic:
    same inputs, same score). Near 0.5 is ordinary, towards 1 is easy to isolate."""
    values = [v for v in baseline[-MAX_BASELINE:] if math.isfinite(v)]
    if len(values) < MIN_BASELINE or not math.isfinite(current):
        return None
    rng = random.Random(len(values) * 7919 + 17)  # fixed seed: explainable, repeatable  # noqa: S311
    size = min(IFOREST_SAMPLE, len(values))
    limit = math.ceil(math.log2(size + 1))
    lengths = [
        _path(current, [*rng.sample(values, size), current], rng, 0, limit)
        for _ in range(IFOREST_TREES)
    ]
    norm = _c(size + 1)
    return 2.0 ** (-fmean(lengths) / norm) if norm else None


def seasonal_detect(
    current: float | None, hour: int, history: list[tuple[int, float]]
) -> Detection:
    """Compare ``current`` with what the same hour of the day usually shows (``history`` are
    ``(hour, value)`` pairs from earlier days). A robust median/MAD score, not the mean."""
    same = [v for h, v in history if h == hour and math.isfinite(v)]
    n = len(same)
    if current is None or not math.isfinite(current) or n < SEASON_MIN_PER_HOUR:
        return Detection(
            "insufficient", f"Se requieren {SEASON_MIN_PER_HOUR} muestras de esa hora del día.", n
        )
    ordered = sorted(same)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    mad = sorted(abs(v - median) for v in same)[n // 2]
    scale = 1.4826 * mad
    if scale == 0:
        different = current != median
        return Detection(
            "departure" if different else "normal",
            "A esa hora el valor suele ser constante: se compara el valor exacto.",
            n, current, median, 0.0,
        )  # fmt: skip
    score = abs(current - median) / scale
    return Detection(
        "departure" if score >= SEASON_SIGMAS else "normal",
        f"Distancia respecto de lo habitual a las {hour:02d} h: umbral de {SEASON_SIGMAS:g}.",
        n, current, median, scale, score,
    )  # fmt: skip


def ensemble(
    current: float | None,
    baseline: list[float],
    hour: int,
    history: list[tuple[int, float]],
) -> dict[str, object]:
    """The three detectors side by side; ``consensus`` is «departure» when at least two of the
    detectors that could run agree, «normal» when none dissents, otherwise «mixed»."""
    z = detect(current, baseline)
    iso = isolation_score(current, baseline) if current is not None else None
    season = seasonal_detect(current, hour, history)
    methods: list[dict[str, object]] = [
        {"name": "z-score", "state": z.state, "score": z.score, "detail": z.reason},
        {
            "name": "isolation-forest",
            "state": "insufficient"
            if iso is None
            else "departure"
            if iso >= IFOREST_THRESHOLD
            else "normal",
            "score": iso,
            "detail": f"Puntuación de aislamiento; umbral {IFOREST_THRESHOLD:g}.",
        },
        {"name": "seasonal", "state": season.state, "score": season.score, "detail": season.reason},
    ]
    ran = [m for m in methods if m["state"] != "insufficient"]
    departures = sum(m["state"] == "departure" for m in ran)
    if not ran:
        consensus = "insufficient"
    elif departures >= 2 or (len(ran) == 1 and departures == 1):
        consensus = "departure"
    elif departures == 0:
        consensus = "normal"
    else:
        consensus = "mixed"
    return {"methods": methods, "consensus": consensus}
