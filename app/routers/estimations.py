"""Endpoints de estimación (un turno) y vista previa del prompt."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.config import get_settings
from app.errors import PromptVersionError, ServiceError
from app.prompts.loader import available_versions
from app.schemas.estimation import (
    ErrorResponse,
    EstimationResponse,
    FormEstimationRequest,
    PromptPreview,
)
from app.services.llm_service import (
    ContextOverrides,
    generate_estimation,
    preview_prompt,
    stream_estimation,
)

router = APIRouter(tags=["estimations"])

_ERRORS = {
    413: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    502: {"model": ErrorResponse},
    504: {"model": ErrorResponse},
}


def _resolved_prompt_version(prompt_version: str | None = Query(default=None)) -> str:
    """Valida la carpeta de prompt antes de abrir SSE o llamar al modelo."""
    settings = get_settings()
    version = prompt_version or settings.LLM_PROMPT_VERSION
    if version not in available_versions():
        raise PromptVersionError(f"No existe la versión de prompt '{version}'.")
    return version


def _development_only() -> None:
    """Va en el decorador: FastAPI la resuelve antes que la versión de prompt y que el cuerpo."""
    if get_settings().APP_ENV != "development":
        raise HTTPException(status_code=404, detail="Disponible solo en development.")


def _overrides(request: FormEstimationRequest, *, prompt_version: str) -> ContextOverrides:
    return ContextOverrides(
        prompt_version=prompt_version,
        form_detail_level=request.detail_level,
        output_format=request.output_format,
        project_type=request.project_type,
    )


def _estimate_event(result) -> dict:
    usage = result.usage
    payload = {
        "estimation": result.estimation_markdown,
        "model": result.model,
        "provider": result.provider,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "latency_ms": result.latency_ms,
        "finish_reason": result.finish_reason,
        "cache_hit": result.cache_hit,
        "cache_kind": getattr(result, "cache_kind", None),
        "cache_similarity": getattr(result, "cache_similarity", None),
        "prompt_version": result.prompt_version,
    }
    if result.estimation is not None:
        estimation = result.estimation
        payload["estimation_structured"] = (
            estimation.model_dump() if hasattr(estimation, "model_dump") else estimation
        )
    return payload


@router.post(
    "/estimate",
    response_model=EstimationResponse,
    operation_id="create_estimation",
    responses=_ERRORS,
    summary="Estimar una reunión (pago)",
    description=(
        "Envía la transcripción en `description` (mínimo 50 caracteres). Opcionales: `project_type`, `detail_level` y "
        "`output_format` en el cuerpo, y `?prompt_version=` para usar otra versión del prompt.\n\n"
        "Devuelve la estimación en Markdown (`estimation`), la misma en estructura (`estimation_structured`), las "
        "correcciones que hizo el código (`warnings`, con `original_value` y `corrected_value`), tokens (`usage`) y coste "
        "(`cost_usd`). Una petición idéntica sale de la caché, sin llamar al modelo (`cache_hit: true`).\n\n"
        "Errores: 413 si el prompt no cabe; 422 si los datos no son válidos o la versión de prompt no existe; "
        "502 o 504 si el modelo falla o tarda demasiado."
    ),
)
async def estimate(
    request: FormEstimationRequest,
    prompt_version: str = Depends(_resolved_prompt_version),
) -> EstimationResponse:
    overrides = _overrides(request, prompt_version=prompt_version)
    result = await generate_estimation(request.description, overrides=overrides)
    return result.to_estimation_response()


@router.post(
    "/estimate/stream",
    operation_id="stream_estimate",
    response_class=EventSourceResponse,
    responses=_ERRORS,
    summary="Estimar viendo el texto según se escribe (pago)",
    description=(
        "Mismo cuerpo que `POST /estimate`. Responde con eventos SSE: `token` con cada trozo del Markdown según lo "
        "escribe el modelo y, al final, `estimate` con el resultado completo (como `POST /estimate`) o `error`. "
        "Si la respuesta sale de la caché, solo llega `estimate`."
    ),
)
async def estimate_stream(
    request: FormEstimationRequest,
    prompt_version: str = Depends(_resolved_prompt_version),
):
    overrides = _overrides(request, prompt_version=prompt_version)
    stream = stream_estimation(request.description, overrides=overrides)
    try:
        async for piece in stream:
            if stream.from_cache:
                continue
            yield ServerSentEvent(data=piece, event="token")
        result = stream.result
        if result is None:
            yield ServerSentEvent(data={"error": "service_error", "detail": "Sin estimación."}, event="error")
            return
        yield ServerSentEvent(data=_estimate_event(result), event="estimate")
    except ServiceError as exc:
        yield ServerSentEvent(data={"error": exc.code, "detail": exc.message}, event="error")


@router.post(
    "/estimate/preview",
    response_model=PromptPreview,
    operation_id="preview_estimation_prompt",
    summary="Ver el prompt sin llamar al modelo (gratis)",
    description=(
        "Mismo cuerpo que `POST /estimate`. Devuelve los mensajes exactos que recibiría el modelo (`messages`: el de "
        "sistema con rol, formato, tarifas y ejemplos, y el del usuario con la reunión), la versión del prompt "
        "(`prompt_version`) y una cuenta aproximada de tokens (`token_budget`). Solo existe con `APP_ENV=development`; "
        "en otro entorno responde 404."
    ),
    include_in_schema=get_settings().APP_ENV == "development",
    dependencies=[Depends(_development_only)],
)
async def preview_estimation(
    request: FormEstimationRequest,
    prompt_version: str = Depends(_resolved_prompt_version),
) -> PromptPreview:
    overrides = _overrides(request, prompt_version=prompt_version)
    return preview_prompt(
        request.description,
        prompt_label=overrides.prompt_version or "v1",
        detail_level=request.detail_level,
        output_format=request.output_format,
        project_type=request.project_type,
    )

