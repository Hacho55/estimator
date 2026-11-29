"""BM25 en memoria: la línea base que hay que batir antes de pagar un embedding. Puro y determinista."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence

_TOKEN = re.compile(r"[a-záéíóúüñ0-9+#.]+")
STOPWORDS = frozenset(
    "de la el en y a los las del un una con para por se que es al lo su no más o como sus si pero este esta esto eso ese esa muy ya "
    "hay ser son le les te me qué cuando entonces porque también".split()
)


def tokenize(text: str) -> list[str]:
    words = (word.strip(".") for word in _TOKEN.findall(text.lower()))
    return [word for word in words if len(word) > 1 and word not in STOPWORDS]


class Bm25:
    def __init__(self, texts: Sequence[str], *, k1: float = 1.5, b: float = 0.75) -> None:
        self._k1, self._b, self._size = k1, b, len(texts)
        self._postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self._lengths: list[int] = []
        for position, text in enumerate(texts):
            counts = Counter(tokenize(text))
            self._lengths.append(sum(counts.values()))
            for word, count in counts.items():
                self._postings[word].append((position, count))
        self._average = (sum(self._lengths) / self._size if self._size else 0.0) or 1.0

    def rank(self, query: str, limit: int) -> list[tuple[int, float]]:
        """``(posición, puntuación)`` de mayor a menor; a igualdad, por posición. Lo que no comparte palabras no aparece."""
        scores: dict[int, float] = defaultdict(float)
        for word in dict.fromkeys(tokenize(query)):
            postings = self._postings.get(word, [])
            idf = math.log(1 + (self._size - len(postings) + 0.5) / (len(postings) + 0.5))
            for position, count in postings:
                length = 1 - self._b + self._b * self._lengths[position] / self._average
                scores[position] += idf * count * (self._k1 + 1) / (count + self._k1 * length)
        return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:limit]
