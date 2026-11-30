"""Ingesta al almacén vectorial (sesión 8, ADR 0010): corpus → chunks → un lote de embeddings → una transacción.

Recibe el almacén y la lectura del corpus como dependencias: este paquete no importa ``persistence`` ni ``ingestion``.
El cuerpo de la petición solo se compara con el registro canónico; lo que se trocea es siempre el canónico.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any, Protocol

import structlog

from app.errors import (
    CorpusNotRegisteredError,
    DocumentAlreadyIngested,
    ForgetPendingError,
    IndexIdentityMismatchError,
    IngestConflictError,
    NotInCorpusError,
)
from app.rag.chunking.registry import build
from app.rag.chunking.source import build_sources
from app.rag.embedding.embedder import Embedder, EmbedMany
from app.schemas.chunking import Chunk
from app.schemas.embedding import EmbeddingIdentity
from app.schemas.ingestion import Document
from app.schemas.vector_search import IngestRequest, IngestResponse

log = structlog.get_logger(__name__)

CorpusReader = Callable[[str], Document | None]

# Unidades de ADR 0009: el proyecto entero y cada fase, separadas por ``chunk_type``.
PROJECT_STRATEGY, COMPONENT_STRATEGY = "whole", "structural"


class VectorTransaction(Protocol):
    dimensions: int

    async def lock_for_ingest(self) -> None: ...
    async def find_document_id(self, source_path: str) -> int | None: ...
    async def forget_pending(self, source_id: str) -> bool: ...
    async def corpus_registered(self, source_name: str, ingested_at: datetime) -> bool: ...
    async def index_fingerprints(self) -> list[dict[str, Any] | None]: ...
    async def insert_document(self, source_path: str, document_type: str, metadata: dict[str, Any]) -> int | None: ...
    async def add_chunks(self, document_id: int, rows: Sequence[dict[str, Any]]) -> None: ...


class VectorStore(Protocol):
    dimensions: int

    def transaction(self) -> AbstractAsyncContextManager[VectorTransaction]: ...
    async def find_document_id(self, source_path: str) -> int | None: ...


class _Lost(Exception):
    """Otra ingesta ganó el ``source_path``: se sale de la transacción (rollback) y se lee el id ganador."""


def index_fingerprint(identity: EmbeddingIdentity) -> dict[str, Any]:
    return {
        "model": identity.model,
        "dimensions": identity.dimensions,
        "strategies": {"project": build(PROJECT_STRATEGY).key, "budget_component": build(COMPONENT_STRATEGY).key},
    }


def _document_metadata(document: Document) -> dict[str, Any]:
    meta = document.metadata
    return {
        "corpus_id": document.id, "source_id": meta.source_id, "authority": meta.authority, "sector": meta.sector,
        "project_type": meta.project_type, "title": meta.title, "valid_from": meta.valid_from.isoformat() if meta.valid_from else None,
    }


class VectorIndexer:
    def __init__(self, store: VectorStore, read_corpus: CorpusReader, embed_many: EmbedMany, identity: EmbeddingIdentity) -> None:
        self._store = store
        self._read_corpus = read_corpus
        self._embedder = Embedder(embed_many, identity)
        self._identity = identity

    async def ingest(self, request: IngestRequest) -> IngestResponse:
        started = time.perf_counter()
        try:
            response = await self._ingest(request, started)
        except _Lost:
            winner = await self._store.find_document_id(request.source_path)
            if winner is None:  # El ganador desapareció (olvido): que reintente.
                raise IngestConflictError from None
            raise DocumentAlreadyIngested(winner) from None
        log.info(
            "vector_ingest_done", document_id=response.document_id, chunks_created=response.chunks_created,
            ingestion_time_ms=response.ingestion_time_ms,
        )
        return response

    async def _ingest(self, request: IngestRequest, started: float) -> IngestResponse:
        source_path = request.source_path
        async with self._store.transaction() as tx:
            await tx.lock_for_ingest()
            # Primero el corpus: un duplicado solo es un 409 si el cuerpo que llega es el canónico.
            canonical = await asyncio.to_thread(self._read_corpus, source_path)
            if canonical is None or request.content.id != source_path or request.content != canonical:
                raise NotInCorpusError
            if await tx.forget_pending(canonical.metadata.source_id):
                raise ForgetPendingError
            if not await tx.corpus_registered(canonical.metadata.source_name, canonical.metadata.ingested_at):
                raise CorpusNotRegisteredError
            if (existing := await tx.find_document_id(source_path)) is not None:
                raise DocumentAlreadyIngested(existing)
            fingerprint = index_fingerprint(self._identity)
            stored = await tx.index_fingerprints()
            # Vacía: primera ingesta. Una huella igual: sigue. Varias, un nulo u otra: el índice no es de esta configuración.
            if self._identity.dimensions != self._store.dimensions or (stored and stored != [fingerprint]):
                raise IndexIdentityMismatchError
            document_id = await tx.insert_document(source_path, request.document_type, _document_metadata(canonical))
            if document_id is None:
                raise _Lost
            sources = build_sources([canonical])
            typed: list[tuple[str, Chunk]] = []
            for strategy, chunk_type in ((PROJECT_STRATEGY, "project"), (COMPONENT_STRATEGY, "budget_component")):
                typed += [(chunk_type, chunk) for chunk in build(strategy).chunk(sources).chunks]
            run = await self._embedder.embed([chunk for _, chunk in typed])
            rows = [
                {
                    "chunk_type": chunk_type, "content": embedded.chunk.text, "embedding": embedded.embedding,
                    "metadata": embedded.chunk.metadata.model_dump(mode="json") | {"chunk_id": embedded.chunk.chunk_id, "index": fingerprint},
                }
                for (chunk_type, _), embedded in zip(typed, run.chunks, strict=True)
            ]
            await tx.add_chunks(document_id, rows)
        return IngestResponse(
            document_id=document_id, chunks_created=len(rows), embedding_dimension=self._identity.dimensions,
            ingestion_time_ms=round((time.perf_counter() - started) * 1000),
        )
