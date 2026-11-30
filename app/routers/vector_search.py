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
from app.schemas.vector_search import DuplicateDocumentResponse, IngestRequest, IngestResponse
from app.services import llm_client
from app.services.vector_index import VectorIndexer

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


@router.post(
    "/embeddings/ingest",
    operation_id="ingest_embeddings",
    response_model=IngestResponse,
    responses={
        409: {
            "model": DuplicateDocumentResponse | ErrorResponse,
            "description": (
                "Duplicado: `{detail: 'Document already ingested', document_id}`. "
                "Otro conflicto: `{error: 'index_identity_mismatch' | 'ingest_conflict', detail}`."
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
