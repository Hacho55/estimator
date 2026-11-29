"""Estadísticos de un troceado: lo que se mira antes de pagar un solo embedding."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.rag.chunking.base import ORPHAN_TOKENS, OVERSIZED_TOKENS
from app.schemas.chunking import ChunkingResult


@dataclass(frozen=True)
class ChunkingStats:
    strategy: str
    documents: int
    chunks: int
    distinct_texts: int  # Si es mucho menor que ``chunks``, la unidad no identifica nada.
    distinct_bodies: int  # Sin cabecera: cuánto discrimina el cuerpo por sí solo.
    tokens: int
    minimum: int
    p50: float
    p95: float
    maximum: int
    orphans: int  # Por el cuerpo: la cabecera no rescata a un huérfano.
    oversized: int
    degraded: int
    extra_cost_usd: float | None
    extra_api_calls: int


def percentile(values: Sequence[float], pct: float) -> float:
    """Percentil con interpolación lineal. Lista vacía, 0."""
    if not 0 <= pct <= 100:
        raise ValueError("pct va de 0 a 100")
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = pct / 100 * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def chunking_stats(result: ChunkingResult) -> ChunkingStats:
    counts = [chunk.token_count for chunk in result.chunks]
    return ChunkingStats(
        strategy=result.strategy,
        documents=result.documents,
        chunks=len(counts),
        distinct_texts=len({chunk.text for chunk in result.chunks}),
        distinct_bodies=len({chunk.body for chunk in result.chunks}),
        tokens=sum(counts),
        minimum=min(counts, default=0),
        p50=round(percentile(counts, 50), 1),
        p95=round(percentile(counts, 95), 1),
        maximum=max(counts, default=0),
        orphans=sum(chunk.body_tokens < ORPHAN_TOKENS for chunk in result.chunks),
        oversized=sum(count > OVERSIZED_TOKENS for count in counts),
        degraded=result.degraded,
        extra_cost_usd=result.extra_cost_usd,
        extra_api_calls=result.extra_api_calls,
    )
