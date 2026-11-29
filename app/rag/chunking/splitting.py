"""Cortes de texto puros, medidos en tokens del modelo de embeddings. Sin pérdida: con solape 0, unir los trozos da el original."""

from __future__ import annotations

import re
from itertools import pairwise

from app.rag.tokens import count_tokens, token_offsets

SEPARATORS = ("\n\n", "\n", ". ", "; ", " ")  # De más a menos: solo se baja un nivel si el trozo no cabe.
_SENTENCE = re.compile(r"(?<=[.!?…])\s+(?=[\"'«¿¡(]?[A-ZÁÉÍÓÚÜÑ0-9])|\n+")


Span = tuple[int, int]  # Inicio y fin en caracteres del original: saber de dónde sale cada trozo, sin buscarlo después.


def fixed_spans(text: str, size: int, step: int | None = None) -> list[Span]:
    """Ventanas de ``size`` tokens cada ``step`` (``size - step`` de solape). Se para al cubrir el final: sin cola repetida."""
    step = size if step is None else step
    if size < 1 or not 1 <= step <= size:
        raise ValueError("hace falta 1 <= step <= size")
    starts = token_offsets(text)
    ends = [*starts, len(text)]
    spans: list[Span] = []
    for first in range(0, len(starts), step):
        last = min(first + size, len(starts))
        span = (ends[first], ends[last])
        # Un carácter de varios tokens no se parte: sale entero, aunque se pase, y no se repite la ventana.
        if span[1] > span[0] and (not spans or span[0] > spans[-1][0]):
            spans.append(span)
        elif spans and span[1] > spans[-1][1]:
            spans[-1] = (spans[-1][0], span[1])
        if last == len(starts):
            break
    return spans


def _atoms(text: str, start: int, end: int, size: int, separators: tuple[str, ...]) -> list[Span]:
    """Fragmentos contiguos que caben, cortados por el separador más fuerte posible, que queda al final de cada uno."""
    piece = text[start:end]
    if not piece:
        return []
    if count_tokens(piece) <= size:
        return [(start, end)]
    if not separators:
        return [(start + a, start + b) for a, b in fixed_spans(piece, size)]
    head, *rest = separators
    cuts = [start + m.end() for m in re.finditer(re.escape(head), piece)]
    limits = list(dict.fromkeys([start, *cuts, end]))
    return [atom for a, b in pairwise(limits) for atom in _atoms(text, a, b, size, tuple(rest))]


def recursive_spans(text: str, size: int, overlap: int = 0) -> list[Span]:
    """Une fragmentos contiguos hasta llenar ``size``; el solape repite los últimos que quepan en ``overlap`` tokens."""
    if size < 1 or not 0 <= overlap < size:
        raise ValueError("hace falta 0 <= overlap < size")
    atoms = _atoms(text, 0, len(text), size, SEPARATORS)
    spans: list[Span] = []
    first = 0
    for i, (_, stop) in enumerate(atoms):
        if i > first and count_tokens(text[atoms[first][0] : stop]) > size:
            spans.append((atoms[first][0], atoms[i - 1][1]))
            next_first = i
            while next_first - 1 > first and count_tokens(text[atoms[next_first - 1][0] : atoms[i - 1][1]]) <= overlap:
                next_first -= 1
            while next_first < i and count_tokens(text[atoms[next_first][0] : stop]) > size:
                next_first += 1
            first = next_first
    if atoms:
        spans.append((atoms[first][0], atoms[-1][1]))
    return spans


def sentence_spans(text: str) -> list[Span]:
    """Frases con su posición, sin los espacios que las separan."""
    spans: list[Span] = []
    start = 0
    for cut in [*_SENTENCE.finditer(text), None]:
        end = cut.start() if cut else len(text)
        piece = text[start:end]
        if piece.strip():
            lead = len(piece) - len(piece.lstrip())
            spans.append((start + lead, start + lead + len(piece.strip())))
        start = cut.end() if cut else end
    return spans


def sentences(text: str) -> list[str]:
    return [text[a:b] for a, b in sentence_spans(text)]
