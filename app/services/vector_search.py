"""Búsqueda por coseno en el almacén vectorial (sesión 8, ADR 0010, D-8.5) y de presupuestos enteros (sesión 9, ADR 0014).

Orden: almacén vacío (200 sin modelo) → huella guardada (409 sin pagar el embedding) → embedding de la consulta →
una transacción con una sola instantánea que relee la huella y hace el ranking. El almacén llega como ``Protocol``.
Nunca se registra el texto de la consulta ni el de los chunks.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol, TypeVar

import structlog

from app.errors import IndexIdentityMismatchError, PiiUnavailableError
from app.privacy.detector import redact_pii
from app.rag.embedding.embedder import EmbedMany
from app.schemas.embedding import EmbeddingIdentity
from app.schemas.rag import PhaseHours, RetrievalResult, RetrievedBudget
from app.schemas.vector_search import SearchRequest, SearchResponse, SearchResult
from app.services.vector_index import index_fingerprint

log = structlog.get_logger(__name__)

T = TypeVar("T")


class VectorSnapshot(Protocol):
    async def vector_fingerprints(self) -> list[dict[str, Any] | None]: ...
    async def nearest(self, vector: Sequence[float], k: int) -> list[SearchResult]: ...
    async def nearest_budgets(self, vector: Sequence[float], k: int, *, sector: str | None = None) -> list[SearchResult]: ...
    async def phase_hours(self, document_ids: Sequence[int]) -> dict[int, dict[str, float]]: ...


class SearchStore(Protocol):
    dimensions: int

    def snapshot(self) -> AbstractAsyncContextManager[VectorSnapshot]: ...
    async def vector_fingerprints(self) -> list[dict[str, Any] | None]: ...


class VectorSearcher:
    def __init__(self, store: SearchStore, embed_many: EmbedMany, identity: EmbeddingIdentity) -> None:
        self._store, self._embed_many, self._identity = store, embed_many, identity
        self._fingerprint = index_fingerprint(identity)

    def _check(self, stored: list[dict[str, Any] | None]) -> None:
        # Una sola huella y la configurada: cualquier otra (varias, nula, otro modelo) no se puede comparar.
        if self._identity.dimensions != self._store.dimensions or stored != [self._fingerprint]:
            raise IndexIdentityMismatchError("El índice se hizo con otro modelo, dimensión o estrategia: no se comparan sus distancias.")

    async def _read(self, query: str, read: Callable[[VectorSnapshot, list[float]], Awaitable[T]], empty: T) -> T:
        """Embebe la consulta tachada y lee el almacén en una sola instantánea; ``empty`` si no hay vectores."""
        stored = await self._store.vector_fingerprints()  # Una sola lectura: [] es un almacén sin vectores.
        if not stored:
            return empty
        self._check(stored)
        # La consulta puede traer datos personales: se embebe tachada. Solo Presidio ve los nombres; con el respaldo de regex
        # uno saldría al proveedor, así que no se envía nada (503). spaCy es CPU: fuera del event loop.
        redacted, _, engine = await asyncio.to_thread(redact_pii, query)
        if engine != "presidio":
            raise PiiUnavailableError
        batch = await self._embed_many([redacted])
        if batch.identity != self._identity or len(batch.vectors) != 1:
            raise IndexIdentityMismatchError("El modelo respondió con otra identidad que la del índice.")
        async with self._store.snapshot() as snapshot:
            again = await snapshot.vector_fingerprints()  # Misma instantánea que el ranking.
            if not again:  # Se borró todo mientras se embebía; no hay nada que comparar.
                return empty
            self._check(again)
            return await read(snapshot, batch.vectors[0])

    async def search(self, request: SearchRequest) -> SearchResponse:
        started = time.perf_counter()
        results: list[SearchResult] = await self._read(request.query, lambda snapshot, vector: snapshot.nearest(vector, request.k), [])
        elapsed = round((time.perf_counter() - started) * 1000)
        log.info("vector_search_done", k=request.k, results=len(results), search_time_ms=elapsed)
        return SearchResponse(query=request.query, k=request.k, search_time_ms=elapsed, results=results)

    async def find_budgets(self, query: str, *, k: int, max_distance: float, sector: str | None = None) -> RetrievalResult:
        """Hasta ``k`` presupuestos enteros a ``max_distance`` o menos, con las horas de cada fase. Ninguno es una respuesta válida."""
        started = time.perf_counter()

        async def read(snapshot: VectorSnapshot, vector: list[float]) -> tuple[list[SearchResult], dict[int, dict[str, float]]]:
            ranked = await snapshot.nearest_budgets(vector, k, sector=sector)
            close = [r for r in ranked if r.distance <= max_distance]
            return ranked, await snapshot.phase_hours([r.document_id for r in close]) if close else {}

        ranked, phases = await self._read(query, read, ([], {}))
        budgets = [_budget(r, phases[r.document_id]) for r in ranked if r.document_id in phases]
        log.info(
            "budget_retrieval_done", k=k, sector=sector, candidates=len(ranked), results=len(budgets), max_distance=max_distance,
            search_time_ms=round((time.perf_counter() - started) * 1000),
        )
        return RetrievalResult(budgets=budgets, low_confidence=not budgets, candidates=len(ranked), sector=sector)


def _budget(result: SearchResult, phases: dict[str, float]) -> RetrievedBudget:
    metadata = result.metadata
    year = str(metadata.get("valid_from") or "")[:4]
    return RetrievedBudget(
        source_id=result.document_id, title=metadata["title"], sector=metadata.get("sector"), project_type=metadata.get("project_type"),
        year=int(year) if year.isdigit() else None, hours=metadata["hours"], distance=result.distance, content=result.content,
        phases=[PhaseHours(name=name, hours=hours) for name, hours in phases.items()],
    )
