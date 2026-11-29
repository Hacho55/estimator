"""Prueba de cordura de un modelo de embeddings: parejas con expectativa y margen. Pura: recibe los vectores."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.domain.similarity import cosine_similarity
from app.schemas.sanity import Expect, Pair


@dataclass(frozen=True)
class Margin:
    group: str
    against: Expect
    near: float
    other: float

    @property
    def value(self) -> float:
        return self.near - self.other


@dataclass(frozen=True)
class SanityReport:
    similarities: dict[str, float]
    margins: list[Margin]

    @property
    def failures(self) -> list[Margin]:
        """Donde la pareja cercana no queda por encima: el modelo no separa en ese caso."""
        return [margin for margin in self.margins if margin.value <= 0]


def check(pairs: Sequence[Pair], vectors: Mapping[str, Sequence[float]]) -> SanityReport:
    similarities = {pair.id: cosine_similarity(vectors[pair.a], vectors[pair.b]) for pair in pairs}
    near = {pair.group: similarities[pair.id] for pair in pairs if pair.expect == "near"}
    margins = [
        Margin(pair.group, pair.expect, near[pair.group], similarities[pair.id]) for pair in pairs if pair.expect in ("hard", "far")
    ]
    return SanityReport(similarities, margins)
