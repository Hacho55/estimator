"""Transporte genérico hacia LiteLLM. No sabe nada de estimaciones.

Un solo cliente, creado al importar el módulo. Si falta la clave, la aplicación
no arranca. Quien necesite embeddings más adelante reutiliza este cliente.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass

import httpx
from openai import APIConnectionError, APIError, APITimeoutError
from openai import AsyncOpenAI as PlainAsyncOpenAI
from openai.types import CreateEmbeddingResponse
from openai.types.chat import ChatCompletion
from pydantic import BaseModel

from app.config import derive_provider, get_settings
from app.domain.similarity import is_unit
from app.errors import EmbeddingInputError, InvalidEmbeddingsError, LLMTimeoutError, LLMUnavailableError
from app.observability import configure_langfuse, log_event, log_llm_completed, log_llm_failed, log_llm_started
from app.rag.tokens import MAX_INPUT_TOKENS
from app.rag.tokens import count_tokens as count_embedding_tokens
from app.schemas.embedding import EmbeddingBatch, EmbeddingIdentity

_settings = get_settings()

# Observabilidad: con claves, este cliente es el de Langfuse y abre la generación
# él solo a partir de name=. La llamada sigue siendo chat.completions. Sin claves,
# es el cliente de openai y no hay traza.
if _settings.langfuse_enabled:
    configure_langfuse(_settings)  # Las máscaras de PII se registran antes de importar el wrapper.
    from langfuse.openai import AsyncOpenAI
else:
    from openai import AsyncOpenAI


def _client_options() -> dict:
    settings = get_settings()
    return {
        "api_key": settings.LITELLM_API_KEY.get_secret_value(),
        "base_url": settings.LITELLM_BASE_URL,
        "timeout": settings.LLM_TIMEOUT_SECONDS,
        "max_retries": settings.LLM_MAX_RETRIES,
    }


def _build_client() -> AsyncOpenAI:
    return AsyncOpenAI(**_client_options())


def _build_embedding_client() -> PlainAsyncOpenAI:
    return PlainAsyncOpenAI(**_client_options())


client = _build_client()
# Para el trabajo offline sobre el corpus. Que no se trace depende de ``_untraced_post``, no del cliente.
embedding_client = _build_embedding_client()


def reset_client() -> None:
    """Nuevo cliente HTTP. El anterior queda atado al bucle de asyncio que ya se cerró."""
    global client, embedding_client
    client = _build_client()
    embedding_client = _build_embedding_client()


@dataclass
class LLMResult:
    content: str
    model: str
    finish_reason: str | None
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cached_tokens: int
    cache_creation_tokens: int | None
    cost_usd: float | None
    latency_ms: float


def _usage_details(usage: object) -> tuple[int, int, int, int, int | None]:
    input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    total_tokens = int(getattr(usage, "total_tokens", 0) or input_tokens + output_tokens)
    details = getattr(usage, "prompt_tokens_details", None)
    cached = int(getattr(details, "cached_tokens", 0) or 0) if details is not None else 0
    created = None
    if details is not None:
        created = getattr(details, "cache_creation_tokens", None)
        if created is None:
            created = getattr(details, "cache_creation_input_tokens", None)
        if created is not None:
            created = int(created)
    return input_tokens, output_tokens, total_tokens, cached, created


def _cost_from_header(headers: object) -> float | None:
    raw = None
    if hasattr(headers, "get"):
        raw = headers.get("x-litellm-response-cost")
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _fallback_name(name: str) -> str:
    """Sesión 3 · fallback: Langfuse separa la llamada al modelo de reserva."""
    if name.endswith("-fallback"):
        return name
    return f"{name}-fallback"


def _error_text(exc: Exception) -> str:
    parts = [str(exc)]
    body = getattr(exc, "body", None)
    if body is not None:
        parts.append(str(body))
    return " ".join(parts).lower()


def _fallback_reason(exc: Exception) -> str | None:
    """Sesión 3 · fallback: el tipo de error decide si hay un segundo modelo.

    Timeout, corte de conexión, 429 y 5xx pasan. Un 400 pasa solo si el mensaje
    dice que ese modelo rechazó el formato. 401, 403 y el resto de 400 no pasan:
    cambiar de modelo no los arregla.
    """
    if isinstance(exc, APITimeoutError):
        return "timeout"
    if isinstance(exc, APIConnectionError):
        return "connection"
    status = getattr(exc, "status_code", None)
    if status == 429:
        return "rate_limit"
    if isinstance(status, int) and status >= 500:
        return "server_error"
    if status == 400:
        text = _error_text(exc)
        markers = ("response_format", "json_schema", "formato de respuesta", "response format")
        if any(marker in text for marker in markers):
            return "response_format"
    return None


def _error_label(exc: Exception) -> str:
    """Sesión 3 · logs: el tipo que viaja en llm_call_failed."""
    reason = _fallback_reason(exc)
    if reason:
        return reason
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return "auth"
    if status == 400:
        return "bad_request"
    return type(exc).__name__


def _will_fallback(exc: Exception, chosen: str) -> bool:
    reserve = get_settings().LLM_FALLBACK_MODEL.strip()
    return bool(_fallback_reason(exc) and reserve and reserve != chosen)


def _log_ok(result: LLMResult, *, fallback_used: bool) -> None:
    log_llm_completed(
        model=result.model,
        provider=derive_provider(result.model),
        tokens_in=result.input_tokens,
        tokens_out=result.output_tokens,
        latency_ms=result.latency_ms,
        cost_usd=result.cost_usd,
        finish_reason=result.finish_reason,
        fallback_used=fallback_used,
        cache_hit=False,
    )


def _log_fail(
    exc: Exception,
    model: str,
    *,
    attempt: int,
    latency_ms: float,
    will_fallback: bool | None = None,
) -> None:
    if will_fallback is None:
        will_fallback = _will_fallback(exc, model) if attempt == 1 else False
    log_llm_failed(
        model=model,
        provider=derive_provider(model),
        error_type=_error_label(exc),
        will_fallback=will_fallback,
        attempt=attempt,
        latency_ms=latency_ms,
    )


def _as_service_error(exc: Exception) -> LLMTimeoutError | LLMUnavailableError:
    if isinstance(exc, APITimeoutError):
        return LLMTimeoutError(f"El modelo no respondió a tiempo: {exc}")
    return LLMUnavailableError(f"LiteLLM no pudo completar la llamada: {exc}")


async def _request(
    messages: list[dict],
    response_format: dict,
    *,
    name: str,
    metadata: dict | None,
    model: str,
) -> LLMResult:
    settings = get_settings()
    payload: dict = {
        "model": model,
        "messages": _public_messages(messages),
        "temperature": settings.LLM_TEMPERATURE,
        "max_tokens": settings.LLM_MAX_TOKENS,
        "response_format": response_format,
    }
    # Observabilidad: name y metadata solo los lee el wrapper de Langfuse.
    if settings.langfuse_enabled:
        payload["name"] = name
        payload["metadata"] = metadata or {}

    started = time.perf_counter()
    raw = await client.chat.completions.with_raw_response.create(**payload)
    latency_ms = (time.perf_counter() - started) * 1000
    parsed = raw.parse()
    choice = parsed.choices[0]
    content = choice.message.content or ""
    usage = parsed.usage
    input_tokens, output_tokens, total_tokens, cached, created = _usage_details(usage)
    return LLMResult(
        content=content,
        model=parsed.model or model,
        finish_reason=choice.finish_reason,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cached_tokens=cached,
        cache_creation_tokens=created,
        cost_usd=_cost_from_header(raw.headers),
        latency_ms=latency_ms,
    )


class TokenStream:
    """Sesión 3 · streaming: trozos con la forma de OpenAI, vía LiteLLM.

    Si falla antes del primer token, vale un solo intento con el modelo de reserva.
    Si ya salió texto, no se cambia de modelo a mitad de frase. El resultado queda
    en `result` cuando el generador termina.
    """

    def __init__(
        self,
        messages: list[dict],
        response_format: dict,
        *,
        name: str,
        metadata: dict | None = None,
        model: str | None = None,
        estimated_input_tokens: int | None = None,
    ) -> None:
        self.messages = messages
        self.response_format = response_format
        self.name = name
        self.metadata = metadata
        self.model = model
        self.estimated_input_tokens = estimated_input_tokens
        self.result: LLMResult | None = None

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        settings = get_settings()
        chosen = self.model or settings.LLM_MODEL
        emitted = False
        log_llm_started(
            model=chosen,
            provider=derive_provider(chosen),
            tokens_in=self.estimated_input_tokens,
            cache_hit=False,
            attempt=1,
        )
        started = time.perf_counter()
        try:
            async for piece in self._consume(chosen, self.name, self.metadata):
                emitted = True
                yield piece
            if self.result is not None:
                _log_ok(self.result, fallback_used=False)
            return
        except (APITimeoutError, APIConnectionError, APIError) as exc:
            failed_ms = (time.perf_counter() - started) * 1000
            _log_fail(
                exc,
                chosen,
                attempt=1,
                latency_ms=failed_ms,
                will_fallback=False if emitted else None,
            )
            if emitted:
                raise _as_service_error(exc) from exc
            reserve = settings.LLM_FALLBACK_MODEL.strip()
            reason = _fallback_reason(exc)
            if not (reason and reserve and reserve != chosen):
                raise _as_service_error(exc) from exc
            fallback_metadata = {**(self.metadata or {}), "fallback": True, "error_type": reason}
            log_llm_started(
                model=reserve,
                provider=derive_provider(reserve),
                tokens_in=self.estimated_input_tokens,
                cache_hit=False,
                attempt=2,
            )
            retry = time.perf_counter()
            try:
                async for piece in self._consume(reserve, _fallback_name(self.name), fallback_metadata):
                    yield piece
                if self.result is not None:
                    self.result.latency_ms += failed_ms
                    _log_ok(self.result, fallback_used=True)
            except (APITimeoutError, APIConnectionError, APIError) as second:
                _log_fail(second, reserve, attempt=2, latency_ms=(time.perf_counter() - retry) * 1000)
                raise _as_service_error(second) from second

    async def _consume(self, model: str, name: str, metadata: dict | None):
        settings = get_settings()
        payload: dict = {
            "model": model,
            "messages": _public_messages(self.messages),
            "temperature": settings.LLM_TEMPERATURE,
            "max_tokens": settings.LLM_MAX_TOKENS,
            "response_format": self.response_format,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if settings.langfuse_enabled:
            payload["name"] = name
            payload["metadata"] = metadata or {}

        started = time.perf_counter()
        stream = await client.chat.completions.create(**payload)
        parts: list[str] = []
        finish_reason = None
        usage = None
        answered = model
        async for chunk in stream:
            chunk_model = getattr(chunk, "model", None)
            if chunk_model:
                answered = chunk_model
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                usage = chunk_usage
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            choice = choices[0]
            if choice.finish_reason:
                finish_reason = choice.finish_reason
            delta = getattr(choice, "delta", None)
            text = getattr(delta, "content", None) or ""
            if text:
                parts.append(text)
                yield text

        input_tokens, output_tokens, total_tokens, cached, created = _usage_details(usage)
        self.result = LLMResult(
            content="".join(parts),
            model=answered,
            finish_reason=finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cached_tokens=cached,
            cache_creation_tokens=created,
            cost_usd=None,
            latency_ms=(time.perf_counter() - started) * 1000,
        )


async def complete(
    messages: list[dict],
    response_format: dict,
    *,
    name: str,
    metadata: dict | None = None,
    model: str | None = None,
    estimated_input_tokens: int | None = None,
) -> LLMResult:
    settings = get_settings()
    chosen = model or settings.LLM_MODEL
    log_llm_started(
        model=chosen,
        provider=derive_provider(chosen),
        tokens_in=estimated_input_tokens,
        cache_hit=False,
        attempt=1,
    )
    started = time.perf_counter()
    try:
        result = await _request(messages, response_format, name=name, metadata=metadata, model=chosen)
    except (APITimeoutError, APIConnectionError, APIError) as exc:
        failed_ms = (time.perf_counter() - started) * 1000
        _log_fail(exc, chosen, attempt=1, latency_ms=failed_ms)
        reserve = settings.LLM_FALLBACK_MODEL.strip()
        reason = _fallback_reason(exc)
        # Sesión 3 · fallback: un solo intento, y solo si el reserva es otro modelo.
        if reason and reserve and reserve != chosen:
            fallback_metadata = {**(metadata or {}), "fallback": True, "error_type": reason}
            log_llm_started(
                model=reserve,
                provider=derive_provider(reserve),
                tokens_in=estimated_input_tokens,
                cache_hit=False,
                attempt=2,
            )
            retry = time.perf_counter()
            try:
                result = await _request(
                    messages,
                    response_format,
                    name=_fallback_name(name),
                    metadata=fallback_metadata,
                    model=reserve,
                )
            except (APITimeoutError, APIConnectionError, APIError) as second:
                _log_fail(second, reserve, attempt=2, latency_ms=(time.perf_counter() - retry) * 1000)
                raise _as_service_error(second) from second
            result.latency_ms += failed_ms
            _log_ok(result, fallback_used=True)
            return result
        raise _as_service_error(exc) from exc
    _log_ok(result, fallback_used=False)
    return result


_PUBLIC_KEYS = {"role", "content", "tool_calls", "tool_call_id"}


def _public_messages(messages: list[dict]) -> list[dict]:
    """Quita claves internas (segments, kind) antes de enviarlas al proveedor.

    Conserva ``tool_calls`` y ``tool_call_id``: los mensajes de un bucle de herramientas.
    """
    cleaned = []
    for message in messages:
        cleaned.append({key: value for key, value in message.items() if key in _PUBLIC_KEYS})
    return cleaned


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON tal como lo devuelve el modelo; lo valida quien ejecuta la herramienta.


@dataclass
class ToolTurn:
    """Una vuelta del bucle de herramientas: lo que dijo el modelo y qué herramientas pidió."""

    result: LLMResult
    tool_calls: list[ToolCall]
    assistant_message: dict  # Para devolverlo al modelo en la vuelta siguiente.


async def complete_with_tools(
    messages: list[dict],
    tools: list[dict],
    *,
    name: str,
    model: str | None = None,
    max_tokens: int = 800,
) -> ToolTurn:
    """Llamada con *function calling* (fase 1, herramientas). Sin ``response_format``:
    el modelo elige si pide herramientas o contesta. La estimación sigue en ``complete``."""
    settings = get_settings()
    chosen = model or settings.LLM_MODEL
    log_llm_started(model=chosen, provider=derive_provider(chosen), tokens_in=None, cache_hit=False, attempt=1)
    payload: dict = {
        "model": chosen,
        "messages": _public_messages(messages),
        "tools": tools,
        "tool_choice": "auto",
        "temperature": settings.LLM_TEMPERATURE,
        "max_tokens": max_tokens,
    }
    if settings.langfuse_enabled:
        payload["name"] = name
        payload["metadata"] = {}
    started = time.perf_counter()
    try:
        raw = await client.chat.completions.with_raw_response.create(**payload)
    except (APITimeoutError, APIConnectionError, APIError) as exc:
        _log_fail(exc, chosen, attempt=1, latency_ms=(time.perf_counter() - started) * 1000)
        raise _as_service_error(exc) from exc
    latency_ms = (time.perf_counter() - started) * 1000
    parsed = raw.parse()
    choice = parsed.choices[0]
    message = choice.message
    input_tokens, output_tokens, total_tokens, cached, created = _usage_details(parsed.usage)
    result = LLMResult(
        content=message.content or "",
        model=parsed.model or chosen,
        finish_reason=choice.finish_reason,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cached_tokens=cached,
        cache_creation_tokens=created,
        cost_usd=_cost_from_header(raw.headers),
        latency_ms=latency_ms,
    )
    _log_ok(result, fallback_used=False)
    calls = [
        ToolCall(id=call.id, name=call.function.name, arguments=call.function.arguments or "{}")
        for call in (message.tool_calls or [])
        if getattr(call, "function", None) is not None
    ]
    assistant = {"role": "assistant", "content": message.content or ""}
    if calls:
        assistant["tool_calls"] = [
            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}
            for call in calls
        ]
    return ToolTurn(result=result, tool_calls=calls, assistant_message=assistant)


async def _untraced_post(path: str, schema: type[BaseModel], body: dict) -> tuple[BaseModel, Mapping[str, str]]:
    """Petición de bajo nivel. ``langfuse.openai`` parchea los métodos ``create`` de **toda** la librería, también los de un
    cliente normal: es la única forma de que el texto del corpus no acabe en una traza. Conserva los reintentos del SDK."""
    raw = await embedding_client.post(path, cast_to=httpx.Response, body=body)
    try:
        return schema.model_validate_json(raw.content), raw.headers
    except ValueError:
        raise MalformedResponse from None


class MalformedResponse(ValueError):
    """Respuesta 200 que no tiene la forma esperada. Sin el cuerpo: puede repetir el texto enviado."""


async def complete_untraced(messages: list[dict], response_format: dict, *, model: str, max_tokens: int) -> LLMResult:
    """Para trabajos offline sobre el corpus: sin Langfuse (no captura el texto) y sin modelo de reserva, que lo mandaría a otro
    proveedor y escondería el coste del primer intento. Registra modelo, tokens, coste y latencia."""
    started = time.perf_counter()
    try:
        response, headers = await _untraced_post(
            "/chat/completions", ChatCompletion,
            {"model": model, "messages": messages, "response_format": response_format, "max_tokens": max_tokens, "temperature": 0},
        )
        choice = response.choices[0]
    except (APITimeoutError, APIConnectionError, APIError, MalformedResponse, IndexError) as exc:
        log_event("offline_completion_failed", model=model, error_type=_error_label(exc))
        raise LLMUnavailableError(f"LiteLLM no pudo completar la llamada ({_error_label(exc)}).") from None
    tokens_in, tokens_out, total, cached, created = _usage_details(response.usage)
    result = LLMResult(
        content=choice.message.content or "", model=model, finish_reason=choice.finish_reason, input_tokens=tokens_in,
        output_tokens=tokens_out, total_tokens=total, cached_tokens=cached, cache_creation_tokens=created,
        cost_usd=_known_cost(headers), latency_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    _log_ok(result, fallback_used=False)
    return result


MAX_EMBEDDING_BATCH = 100  # Textos por petición.
MAX_EMBEDDING_BATCH_TOKENS = 200_000  # Por petición; el proveedor corta a 300.000.


def _embedding_batches(texts: list[str]) -> list[list[str]]:
    """Lotes por número y por tokens. Un texto vacío o que no cabe falla aquí, no tras pagar los anteriores."""
    batches: list[list[str]] = [[]]
    used = 0
    for position, text in enumerate(texts):
        tokens = count_embedding_tokens(text)
        if not text.strip() or tokens > MAX_INPUT_TOKENS:
            raise EmbeddingInputError(f"el texto {position} está vacío o supera {MAX_INPUT_TOKENS} tokens ({tokens})")
        if batches[-1] and (len(batches[-1]) >= MAX_EMBEDDING_BATCH or used + tokens > MAX_EMBEDDING_BATCH_TOKENS):
            batches.append([])
            used = 0
        batches[-1].append(text)
        used += tokens
    return batches if batches[0] else []


def _ordered_vectors(response: object, expected: int, dimensions: int | None) -> list[list[float]]:
    """Empareja por ``index`` y exige uno por texto: con ``zip`` a secas, un hueco desplaza todos los siguientes."""
    try:
        data = list(response.data or [])
        by_index = {item.index: [float(x) for x in item.embedding] for item in data}
    except (AttributeError, TypeError, ValueError):
        raise InvalidEmbeddingsError("la respuesta del proxy no tiene la forma esperada") from None
    if len(data) != expected or set(by_index) != set(range(expected)):
        raise InvalidEmbeddingsError(f"se esperaban {expected} vectores y llegaron {len(data)}")
    vectors = [by_index[i] for i in range(expected)]
    sizes = {len(vector) for vector in vectors}
    if len(sizes) != 1 or (dimensions and sizes != {dimensions}):
        raise InvalidEmbeddingsError(f"se esperaban {dimensions or 'las mismas'} dimensiones y llegaron {sorted(sizes)}")
    if not all(is_unit(vector) for vector in vectors):
        raise InvalidEmbeddingsError("el modelo no devuelve vectores normalizados")
    return vectors


def _known_cost(headers: object) -> float | None:
    cost = _cost_from_header(headers)
    return cost if cost is not None and math.isfinite(cost) and cost >= 0 else None


async def embed_many(texts: list[str], *, model: str | None = None, dimensions: int | None = None) -> EmbeddingBatch:
    """Embeddings por lotes vía LiteLLM, en el orden de entrada.

    Un solo nivel de reintentos: los del SDK (``LLM_MAX_RETRIES``, con espera exponencial ante 429 y 5xx). No registra
    textos ni el detalle del proveedor, que podría repetirlos. ``dimensions`` recorta en origen (Matryoshka). Cada lote se
    valida al llegar: uno malo no deja pagar los siguientes.
    """
    if dimensions is not None and (isinstance(dimensions, bool) or dimensions < 1):
        raise EmbeddingInputError("las dimensiones tienen que ser un número positivo")
    settings = get_settings()
    chosen = model or settings.EMBEDDING_MODEL
    expected = dimensions if dimensions is not None else (settings.EMBEDDING_DIMS if chosen == settings.EMBEDDING_MODEL else None)
    vectors: list[list[float]] = []
    tokens, served, known = 0, None, 0.0
    cost: float | None = 0.0
    started = time.perf_counter()
    batches = _embedding_batches(texts)
    for number, batch in enumerate(batches, start=1):
        call_started = time.perf_counter()
        call_cost: float | None = None
        try:
            response, headers = await _untraced_post(
                "/embeddings", CreateEmbeddingResponse,
                {"model": chosen, "input": batch, "encoding_format": "float", **({} if dimensions is None else {"dimensions": dimensions})},
            )
            # El coste, antes de validar: un lote rechazado también se ha pagado.
            call_cost = _known_cost(headers)
            known += call_cost or 0.0
            got = _ordered_vectors(response, len(batch), expected)
            answered = getattr(response, "model", None)
            if served is not None and answered != served:
                raise InvalidEmbeddingsError("el proxy sirvió lotes con modelos distintos: sus vectores no se comparan")
        except (MalformedResponse, InvalidEmbeddingsError, APITimeoutError, APIConnectionError, APIError) as exc:
            log_event("embedding_batch_failed", model=chosen, texts=len(batch), error_type=_error_label(exc), cost_usd=call_cost)
            failure = _as_embedding_error(exc)
            failure.attempted_calls, failure.known_cost_usd = number, known
            raise failure from None
        expected, served = len(got[0]), answered
        used = int(getattr(response.usage, "prompt_tokens", 0) or 0)
        vectors += got
        tokens += used
        cost = None if cost is None or call_cost is None else cost + call_cost
        log_event(
            "embedding_batch_done", model=chosen, texts=len(batch), tokens=used, cost_usd=call_cost,
            latency_ms=round((time.perf_counter() - call_started) * 1000, 1),
        )
    return EmbeddingBatch(
        identity=EmbeddingIdentity(model=chosen, dimensions=expected or settings.EMBEDDING_DIMS), vectors=vectors, input_tokens=tokens,
        cost_usd=cost, known_cost_usd=known, calls=len(batches), latency_ms=round((time.perf_counter() - started) * 1000, 1),
    )


def _as_embedding_error(exc: Exception) -> InvalidEmbeddingsError | LLMTimeoutError | LLMUnavailableError:
    """Como ``_as_service_error``, sin el mensaje del proveedor: puede citar el texto enviado."""
    if isinstance(exc, InvalidEmbeddingsError):
        return exc
    if isinstance(exc, MalformedResponse):
        return InvalidEmbeddingsError("la respuesta del proxy no tiene la forma esperada")
    if isinstance(exc, APITimeoutError):
        return LLMTimeoutError("El modelo de embeddings no respondió a tiempo.")
    return LLMUnavailableError(f"LiteLLM no pudo calcular los embeddings ({_error_label(exc)}).")


async def embed(text: str, *, model: str | None = None) -> list[float]:
    """Un solo texto. Si falla, quien llama degrada sin tumbar la estimación."""
    return (await embed_many([text], model=model)).vectors[0]
