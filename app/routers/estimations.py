"""Endpoints de estimación (un turno) y diagnóstico de contexto."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.config import get_settings
from app.errors import PromptVersionError, ServiceError
from app.prompts.loader import available_versions
from app.schemas.context import ContextInfo
from app.schemas.estimation import (
    ErrorResponse,
    EstimationResponse,
    FormEstimationRequest,
    PromptPreview,
)
from app.services.llm_service import (
    ContextOverrides,
    generate_estimation,
    get_context_info,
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
)
async def estimate_stream(
    request: FormEstimationRequest,
    prompt_version: str = Depends(_resolved_prompt_version),
):
    """Sesión 3 · sse: cada token es el markdown visible. El POST completo no cambia."""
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


@router.get("/context", response_model=ContextInfo, operation_id="get_context_info")
async def context_info(include_text: bool = False) -> ContextInfo:
    return get_context_info(include_text=include_text)
