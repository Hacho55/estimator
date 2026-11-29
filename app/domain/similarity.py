"""Similitud entre vectores con la biblioteca estándar. Una sola implementación, y un fallo se ve: nunca devuelve 0 por error."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

NORM_TOLERANCE = 1e-3  # Los vectores del proxy llegan con norma 0,9995–1,0006 (medido, nov-2026).


class VectorError(ValueError):
    """Vectores que no se pueden comparar: vacíos, de otra dimensión, de norma cero o con valores no finitos."""


def _check(a: Sequence[float], b: Sequence[float]) -> None:
    if len(a) != len(b):
        raise VectorError(f"dimensiones distintas: {len(a)} y {len(b)}")
    if not a or not all(map(math.isfinite, a)) or not all(map(math.isfinite, b)):
        raise VectorError("vector vacío o con valores no finitos")


def _fsum(values: Iterable[float]) -> float:
    try:
        return math.fsum(values)
    except (OverflowError, ValueError):  # Se sale de rango o suma infinitos de signo contrario.
        return math.nan


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise VectorError("los componentes son demasiado grandes para compararlos")
    return value


def dot_product(a: Sequence[float], b: Sequence[float]) -> float:
    _check(a, b)
    return _finite(_fsum(x * y for x, y in zip(a, b, strict=True)))


def norm(vector: Sequence[float]) -> float:
    return math.sqrt(_fsum(x * x for x in vector))


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    _check(a, b)
    length = norm(a) * norm(b)
    if length == 0:
        raise VectorError("la similitud de un vector nulo no existe")
    return _finite(dot_product(a, b) / length if math.isfinite(length) else math.nan)


def euclidean_distance(a: Sequence[float], b: Sequence[float]) -> float:
    _check(a, b)
    return _finite(math.sqrt(_fsum((x - y) * (x - y) for x, y in zip(a, b, strict=True))))


def normalize(vector: Sequence[float]) -> list[float]:
    length = norm(vector) if all(map(math.isfinite, vector)) else math.nan
    if length == 0 or not math.isfinite(length):
        raise VectorError("no se puede normalizar un vector nulo o no finito")
    return [x / length for x in vector]


def truncate(vector: Sequence[float], dimensions: int) -> list[float]:
    """Recorte Matryoshka: sin renormalizar, el producto escalar y todo lo que asume norma 1 salen mal."""
    if not 1 <= dimensions <= len(vector):
        raise VectorError(f"no se puede recortar {len(vector)} a {dimensions} dimensiones")
    return normalize(vector[:dimensions])


def is_unit(vector: Sequence[float]) -> bool:
    return abs(norm(vector) - 1) <= NORM_TOLERANCE
