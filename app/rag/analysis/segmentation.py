"""Segmentación por temas a partir de la cohesión entre ventanas contiguas. Pura: no sabe de dónde sale la similitud.

Vale para palabras (*TextTiling*, gratis) y para vectores. Se compara una ventana de varias unidades con la siguiente: entre
dos intervenciones sueltas, un «sí, claro» baja la similitud sin que cambie el tema.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Sequence

from app.domain.similarity import VectorError, cosine_similarity
from app.rag.analysis.bm25 import tokenize
from app.rag.analysis.stats import percentile


def gap_scores(count: int, window: int, similarity: Callable[[range, range], float]) -> list[float]:
    """Similitud en cada hueco ``i`` (entre las unidades ``i`` e ``i + 1``) de las ``window`` anteriores con las siguientes."""
    return [similarity(range(max(0, i + 1 - window), i + 1), range(i + 1, min(count, i + 1 + window))) for i in range(count - 1)]


def depths(scores: Sequence[float]) -> list[float]:
    """Cuánto cae cada hueco respecto a los picos a sus lados: un valle profundo es un cambio de tema, sea cual sea la escala."""
    left, right = list(scores), list(scores)
    for i in range(1, len(scores)):
        if scores[i - 1] >= scores[i]:
            left[i] = left[i - 1]
    for i in range(len(scores) - 2, -1, -1):
        if scores[i + 1] >= scores[i]:
            right[i] = right[i + 1]
    return [(a - s) + (b - s) for a, b, s in zip(left, right, scores, strict=True)]


def boundaries(scores: Sequence[float], sizes: Sequence[int], *, minimum: int, maximum: int, pct: float) -> list[int]:
    """Índices donde empieza cada segmento (sin el 0). Corta en los valles por encima del percentil, del más hondo al menos,
    respetando ``minimum`` tokens; después parte lo que pase de ``maximum`` por su hueco más hondo."""
    if len(sizes) != len(scores) + 1:
        raise ValueError("hace falta un tamaño por unidad y una similitud por hueco")
    depth = depths(scores)
    threshold = percentile(depth, pct)
    totals = [0]
    for size in sizes:
        totals.append(totals[-1] + size)

    def weight(start: int, end: int) -> int:
        return totals[end] - totals[start]

    cuts = [0, len(sizes)]
    for i in sorted(range(len(depth)), key=lambda g: (-depth[g], g)):
        if depth[i] <= 0 or depth[i] < threshold:
            break
        at = i + 1
        before, after = max(c for c in cuts if c <= at), min(c for c in cuts if c >= at)
        if before < at < after and weight(before, at) >= minimum and weight(at, after) >= minimum:
            cuts = sorted([*cuts, at])
    return _limit(cuts, depth, weight, maximum)[1:-1]


def _limit(cuts: list[int], depth: Sequence[float], weight: Callable[[int, int], int], maximum: int) -> list[int]:
    pending = list(zip(cuts, cuts[1:], strict=False))
    done = {cuts[0], cuts[-1], *cuts}
    while pending:
        start, end = pending.pop()
        if weight(start, end) <= maximum or end - start < 2:
            continue
        middle = (start + end) / 2
        at = max(range(start + 1, end), key=lambda c: (depth[c - 1], -abs(c - middle), -c))
        done.add(at)
        pending += [(start, at), (at, end)]
    return sorted(done)


# ----------------------------------------------------------------------------- dos similitudes


def lexical(texts: Sequence[str]) -> Callable[[range, range], float]:
    """Coseno entre recuentos de palabras. Sin palabras en común, 0: aquí es una medida, no un fallo."""
    bags = [Counter(tokenize(text)) for text in texts]

    def similarity(left: range, right: range) -> float:
        a, b = sum((bags[i] for i in left), Counter()), sum((bags[i] for i in right), Counter())
        length = math.sqrt(sum(x * x for x in a.values()) * sum(x * x for x in b.values()))
        return sum(a[w] * b[w] for w in a.keys() & b.keys()) / length if length else 0.0

    return similarity


def dense(vectors: Sequence[Sequence[float]]) -> Callable[[range, range], float]:
    """Coseno entre las medias de los vectores de cada ventana."""

    def mean(indexes: range) -> list[float]:
        return [math.fsum(column) / len(indexes) for column in zip(*(vectors[i] for i in indexes), strict=True)]

    def similarity(left: range, right: range) -> float:
        try:
            return cosine_similarity(mean(left), mean(right))
        except VectorError:  # Dos medias opuestas pueden anularse: sin dirección no hay cohesión que medir.
            return 0.0

    return similarity
