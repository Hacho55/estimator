"""Búsqueda por coseno en el almacén vectorial (sesión 8, ADR 0010, D-8.5).

Orden: almacén vacío (200 sin modelo) → huella guardada (409 sin pagar el embedding) → embedding de la consulta →
una transacción con una sola instantánea que relee la huella y hace el ranking. El almacén llega como ``Protocol``.
Nunca se registra el texto de la consulta ni el de los chunks.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

import structlog

from app.errors import IndexIdentityMismatchError, PiiUnavailableError
from app.privacy.detector import redact_pii
from app.rag.embedding.embedder import EmbedMany
from app.schemas.embedding import EmbeddingIdentity
from app.schemas.vector_search import SearchRequest, SearchResponse, SearchResult
from app.services.vector_index import index_fingerprint

log = structlog.get_logger(__name__)


class VectorSnapshot(Protocol):
    async def vector_fingerprints(self) -> list[dict[str, Any] | None]: ...
    async def nearest(self, vector: Sequence[float], k: int) -> list[SearchResult]: ...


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

    async def search(self, request: SearchRequest) -> SearchResponse:
        started = time.perf_counter()
        results: list[SearchResult] = []
        stored = await self._store.vector_fingerprints()  # Una sola lectura: [] es un almacén sin vectores.
        if stored:
            self._check(stored)
            # La consulta puede traer datos personales: se embebe tachada. Solo Presidio ve los nombres; con el respaldo de regex
            # uno saldría al proveedor, así que no se envía nada (503). spaCy es CPU: fuera del event loop.
            redacted, _, engine = await asyncio.to_thread(redact_pii, request.query)
            if engine != "presidio":
                raise PiiUnavailableError
            batch = await self._embed_many([redacted])
            if batch.identity != self._identity or len(batch.vectors) != 1:
                raise IndexIdentityMismatchError("El modelo respondió con otra identidad que la del índice.")
            async with self._store.snapshot() as snapshot:
                again = await snapshot.vector_fingerprints()  # Misma instantánea que el ranking.
                if again:  # Vacía: se borró todo mientras se embebía; no hay nada que comparar.
                    self._check(again)
                    results = await snapshot.nearest(batch.vectors[0], request.k)
        elapsed = round((time.perf_counter() - started) * 1000)
        log.info("vector_search_done", k=request.k, results=len(results), search_time_ms=elapsed)
        return SearchResponse(query=request.query, k=request.k, search_time_ms=elapsed, results=results)
