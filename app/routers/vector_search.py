"""Almacén vectorial (sesión 8, ADR 0010). Rutas sin versión, como las del enunciado del curso."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.errors import DocumentAlreadyIngested, EmbeddingUnavailableError
from app.ingestion.corpus import find_corpus_document
from app.persistence.database import get_async_session_factory
from app.persistence.vector_store import SqlVectorStore
from app.routers.ingestion import require_service_token
from app.schemas.embedding import EmbeddingBatch, EmbeddingIdentity
from app.schemas.estimation import ErrorResponse
from app.schemas.vector_search import (
    DuplicateDocumentResponse,
    IngestRequest,
    IngestResponse,
    SearchRequest,
    SearchResponse,
    ServiceTokenErrorResponse,
)
from app.security.caller import get_caller
from app.services import llm_client
from app.services.vector_index import VectorIndexer
from app.services.vector_search import VectorSearcher

router = APIRouter(tags=["vector-search"])


async def _embed_many(texts: list[str]) -> EmbeddingBatch:
    """La clave se comprueba al embeber, no al construir: un duplicado o un 422 no la necesitan."""
    if not get_settings().LITELLM_API_KEY.get_secret_value().strip():
        raise EmbeddingUnavailableError
    return await llm_client.embed_many(texts)


def get_vector_indexer() -> VectorIndexer:
    settings = get_settings()
    return VectorIndexer(
        SqlVectorStore(get_async_session_factory()),
        partial(find_corpus_document, Path(settings.INGESTION_DOCUMENTS_DIR)),
        _embed_many,
        EmbeddingIdentity(model=settings.EMBEDDING_MODEL, dimensions=settings.EMBEDDING_DIMS),
    )


def get_vector_searcher() -> VectorSearcher:
    settings = get_settings()
    return VectorSearcher(
        SqlVectorStore(get_async_session_factory()),
        _embed_many,
        EmbeddingIdentity(model=settings.EMBEDDING_MODEL, dimensions=settings.EMBEDDING_DIMS),
    )


@router.post(
    "/embeddings/ingest",
    operation_id="ingest_embeddings",
    response_model=IngestResponse,
    responses={
        401: {"model": ServiceTokenErrorResponse, "description": "`unauthorized`: falta el token de servicio o no es válido."},
        422: {"model": ErrorResponse, "description": "`validation_error` o `not_in_corpus`."},
        503: {
            "model": ServiceTokenErrorResponse | ErrorResponse,
            "description": (
                "`{error: 'ingestion_disabled'}` (sin token de servicio configurado) "
                "o `ErrorResponse` con `embedding_unavailable` (sin clave del modelo)."
            ),
        },
        409: {
            "model": DuplicateDocumentResponse | ErrorResponse,
            "description": (
                "Duplicado: `{detail: 'Document already ingested', document_id}`. "
                "Otro conflicto: `{error: 'index_identity_mismatch' | 'ingest_conflict' | 'forget_pending' | 'corpus_not_registered', detail}`."
            ),
        },
    },
    dependencies=[Depends(require_service_token)],
)
async def ingest_embeddings(request: IngestRequest, indexer: VectorIndexer = Depends(get_vector_indexer)):
    try:
        return await indexer.ingest(request)
    except DocumentAlreadyIngested as exc:
        return JSONResponse(status_code=409, content={"detail": "Document already ingested", "document_id": exc.document_id})


@router.post(
    "/search",
    operation_id="search_chunks",
    response_model=SearchResponse,
    responses={
        401: {"model": ErrorResponse, "description": "`unauthorized`: sin token válido (con `AUTH_MODE=jwt`)."},
        409: {"model": ErrorResponse, "description": "`index_identity_mismatch`: el índice es de otro modelo o estrategia."},
        422: {"model": ErrorResponse, "description": "`validation_error`: consulta vacía o `k` fuera de 1–50."},
        503: {"model": ErrorResponse, "description": "`embedding_unavailable`: no hay clave del modelo. `pii_unavailable`: sin detector de nombres."},
    },
    dependencies=[Depends(get_caller)],
)
async def search_chunks(request: SearchRequest, searcher: VectorSearcher = Depends(get_vector_searcher)):
    return await searcher.search(request)
