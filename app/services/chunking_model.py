"""Modelos que usan las estrategias de troceado de pago. ``app/rag`` los recibe inyectados y no conoce el cliente."""

from __future__ import annotations

from typing import TypeVar

import structlog
from pydantic import BaseModel

from app.config import get_settings
from app.prompts.loader import CHUNKING_PROMPT_VERSION, render_chunking_prompt
from app.rag.chunking.model_strategies import Answer
from app.schemas.chunking import Propositions, SituatingContext
from app.schemas.embedding import EmbeddingBatch
from app.services import llm_client

log = structlog.get_logger(__name__)


T = TypeVar("T", bound=BaseModel)
MAX_ANSWER_TOKENS = 800


async def _ask(kind: str, schema: type[T], *, document: str, header: str, fragment: str) -> tuple[T | None, Answer]:
    """Una llamada. Si falla o no valida, respuesta vacía: la estrategia sigue con la unidad tal cual y lo cuenta."""
    settings = get_settings()
    system, user = render_chunking_prompt(kind, document=document, header=header, fragment=fragment)
    wants_schema = settings.LLM_RESPONSE_FORMAT == "json_schema"
    response_format = (
        {"type": "json_schema", "json_schema": {"name": kind, "schema": schema.model_json_schema(), "strict": False}}
        if wants_schema
        else {"type": "json_object"}
    )
    try:
        result = await llm_client.complete_untraced(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format, model=settings.CHUNKING_MODEL, max_tokens=MAX_ANSWER_TOKENS,
        )
    except Exception as exc:  # noqa: BLE001 - un fallo no tira el lote; se cuenta como degradado
        log.warning("chunking_model_failed", kind=kind, error_type=type(exc).__name__)
        return None, Answer([], 0, None)  # No se sabe si el proveedor cobró.
    spent = Answer([], result.total_tokens, result.cost_usd)
    try:
        return schema.model_validate_json(result.content), spent
    except ValueError:  # Sin el contenido: es texto del corpus.
        log.warning("chunking_model_invalid", kind=kind)
        return None, spent


async def decompose(header: str, fragment: str) -> Answer:
    parsed, spent = await _ask("propositions", Propositions, document="", header=header, fragment=fragment)
    return Answer(parsed.propositions if parsed else [], spent.tokens, spent.cost_usd)


async def situate(document: str, fragment: str) -> Answer:
    parsed, spent = await _ask("context", SituatingContext, document=document, header="", fragment=fragment)
    return Answer([parsed.context] if parsed else [], spent.tokens, spent.cost_usd)


async def embed_many(texts: list[str]) -> EmbeddingBatch:
    return await llm_client.embed_many(texts)


def models_for(strategy: str) -> dict:
    """Lo que hay que pasar a ``registry.build`` para una estrategia de pago; vacío si es gratuita."""
    settings = get_settings()
    embedder = {"embed_many": embed_many, "model_id": f"{_model_key(settings.EMBEDDING_MODEL)}.{settings.EMBEDDING_DIMS}"}
    writer = {"model_id": f"{_model_key(settings.CHUNKING_MODEL)}.{CHUNKING_PROMPT_VERSION}"}
    return {
        "topic": embedder, "semantic": embedder, "propositional": {"ask": decompose, **writer}, "contextual": {"ask": situate, **writer},
    }.get(strategy, {})


def _model_key(model: str) -> str:
    return model.replace("/", "_")  # Entero: el mismo nombre en otro proveedor es otro modelo.
