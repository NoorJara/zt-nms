"""Explainable local analysis with fixed read-only tools and stored citations."""

from __future__ import annotations

import math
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
