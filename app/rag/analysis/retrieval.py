"""Evaluación de una recuperación: acierto a presupuesto de contexto fijo, MRR y comparación con una línea base. Pura."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from app.rag.chunking.source import SourceDocument
from app.rag.tokens import count_tokens
from app.schemas.chunking import Chunk
from app.schemas.retrieval_eval import Baseline, EvalFingerprint, QuestionResult, RetrievalRun

Retriever = Callable[[str, int], Sequence[Chunk]]
"""Consulta y límite → chunks de mejor a peor."""


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    relevant: frozenset[str]  # ``document_id`` (o ``source_id``) que responden.
    exclude: frozenset[str] = frozenset()  # ``source_id`` que no pueden contar: la propia fuente de la consulta.
    by_label: bool = False  # Relevancia por etiqueta compartida: se mide precisión, no solo acierto.


class Incomparable(ValueError):
    """Las dos ejecuciones no miden lo mismo."""


def digest(parts: Iterable[str]) -> str:
    total = hashlib.sha256()
    for part in parts:
        total.update(part.encode())
        total.update(b"\x1e")
    return total.hexdigest()[:16]


def corpus_digest(sources: Sequence[SourceDocument]) -> str:
    """Con los documentos de cada bloque: de ellos depende qué cuenta como acierto."""
    return digest(
        "\x1f".join((s.source_id, s.header, s.header_document_id or "", *(f"{b.document_id}\x1d{b.text}" for b in s.blocks))) for s in sources
    )


def questions_digest(questions: Sequence[Question]) -> str:
    return digest(f"{q.id}\x1f{q.text}\x1f{sorted(q.relevant)}\x1f{sorted(q.exclude)}\x1f{q.by_label}" for q in questions)


def is_relevant(chunk: Chunk, question: Question) -> bool:
    return chunk.metadata.source_id in question.relevant or not question.relevant.isdisjoint(chunk.metadata.content_ids)


def evaluate(
    retriever: Retriever,
    questions: Sequence[Question],
    *,
    name: str,
    corpus_name: str,
    retriever_name: str,
    strategy: str,
    chunks: int,
    corpus: str,
    budgets: Sequence[int],
    k: int = 5,
    depth: int = 100,
) -> RetrievalRun:
    """``budgets``: tokens de contexto que se pueden gastar. A igual ``k`` ganaría siempre el chunk más grande."""
    results = []
    for question in questions:
        # Se excluye antes de cortar: si no, la profundidad dependería de cuántos chunks propios produce la estrategia.
        found = [c for c in retriever(question.text, max(chunks, depth)) if c.metadata.source_id not in question.exclude][:depth]
        hits = [is_relevant(chunk, question) for chunk in found]
        precision = sum(hits[:k]) / k if question.by_label else None
        results.append(
            QuestionResult(
                id=question.id,
                first_hit=hits.index(True) + 1 if True in hits else None,
                hit_at={budget: any(hits[: _affordable(found, budget)]) for budget in budgets},
                precision=precision,
            )
        )
    fingerprint = EvalFingerprint(corpus=corpus, questions=questions_digest(questions), budgets=list(budgets), k=k, depth=depth)
    return RetrievalRun(
        name=name, corpus_name=corpus_name, retriever=retriever_name, strategy=strategy, fingerprint=fingerprint, chunks=chunks,
        questions=results,
    )


@lru_cache(maxsize=50_000)
def _tokens(text: str) -> int:
    return count_tokens(text)


def _affordable(chunks: Sequence[Chunk], budget: int) -> int:
    """Cuántos de los primeros caben en el presupuesto. Se para en el primero que no cabe: no se salta al siguiente."""
    used = 0
    for position, chunk in enumerate(chunks):
        # Lo que se devolvería, no lo que se indexa: una afirmación de 30 tokens puede traer un párrafo entero.
        used += chunk.token_count if chunk.return_text is None else _tokens(chunk.return_text)
        if used > budget:
            return position
    return len(chunks)


@dataclass(frozen=True)
class Comparison:
    points: float  # Diferencia de acierto, en puntos.
    lost: list[str]
    gained: list[str]
    margin: float

    @property
    def regressed(self) -> bool:
        return self.points < -self.margin


def to_baseline(run: RetrievalRun, budget: int) -> Baseline:
    return Baseline(
        name=run.name, fingerprint=run.fingerprint, strategy=run.strategy, retriever=run.retriever, budget=budget,
        hit_rate=run.hit_rate(budget), mrr=run.mrr, hits=sorted(q.id for q in run.questions if q.hit_at[budget]),
    )


def compare(run: RetrievalRun, baseline: Baseline, *, margin: float = 2.0) -> Comparison:
    """Qué preguntas se pierden y se ganan. Un cero en el total puede esconder una mejora y un retroceso."""
    if run.fingerprint != baseline.fingerprint:
        raise Incomparable("cambió el corpus, las preguntas o los presupuestos: la diferencia no significaría nada")
    now = {q.id for q in run.questions if q.hit_at[baseline.budget]}
    before = set(baseline.hits)
    points = 100 * (len(now) - len(before)) / run.answered if run.answered else 0.0  # Sin redondear: decide el aviso.
    return Comparison(points, sorted(before - now), sorted(now - before), margin)
