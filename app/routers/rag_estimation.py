"""Estimación apoyada en el histórico (sesión 9, ADR 0014)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.routers.vector_search import get_vector_searcher
from app.schemas.estimation import ErrorResponse
from app.schemas.rag import TranscriptEstimateRequest, TranscriptEstimateResponse
from app.security.caller import get_caller
from app.services.rag_estimator import estimate_from_transcript
from app.services.vector_search import VectorSearcher

router = APIRouter(tags=["estimations"])


@router.post(
    "/estimate/from-transcript",
    operation_id="estimate_from_transcript",
    response_model=TranscriptEstimateResponse,
    summary="Estimar con presupuestos históricos (pago)",
    description=(
        "Recibe la transcripción de una reunión (de 100 a 40.000 caracteres) y devuelve una estimación que cita los presupuestos "
        "históricos en que se apoya.\n\n"
        "Pasos, visibles en la respuesta: extrae una ficha del proyecto (`query`), busca con ella presupuestos parecidos "
        "(`search_text`, `retrieved`, con su distancia) y genera las tareas con sus horas y sus fuentes (`estimate`). Los costes y "
        "los totales los calcula el código. Los datos personales se tachan antes de llamar al modelo.\n\n"
        "Si nada del histórico se parece lo suficiente, no estima: `confidence` es `insufficient`, sin tareas ni totales, y "
        "`insufficient_context_explanation` dice por qué. `POST /estimate` estima siempre, pero sin mirar el histórico."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "`unauthorized`: sin token válido (con `AUTH_MODE=jwt`)."},
        409: {"model": ErrorResponse, "description": "`index_identity_mismatch`: el índice es de otro modelo o estrategia."},
        422: {"model": ErrorResponse, "description": "`validation_error` o `input_rejected`."},
        502: {"model": ErrorResponse, "description": "`llm_unavailable`, `invalid_llm_output` o `llm_output_truncated`."},
        503: {"model": ErrorResponse, "description": "`embedding_unavailable`: no hay clave del modelo. `pii_unavailable`: sin detector de nombres."},
        504: {"model": ErrorResponse, "description": "`llm_timeout`."},
    },
    dependencies=[Depends(get_caller)],
)
async def from_transcript(
    request: TranscriptEstimateRequest, searcher: VectorSearcher = Depends(get_vector_searcher)
) -> TranscriptEstimateResponse:
    return await estimate_from_transcript(request.transcript, searcher)
