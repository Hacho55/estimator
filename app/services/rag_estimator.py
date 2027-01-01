"""Estimación apoyada en presupuestos históricos (sesión 9, ADR 0014). No conoce HTTP.

Transcripción → ficha → presupuestos parecidos → contexto → borrador del modelo → citas comprobadas y totales calculados.
Nunca se registra el texto de la transcripción ni el de los presupuestos.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from typing import Protocol

import structlog

from app.config import get_settings
from app.domain.rates import RATE_CARD
from app.errors import InvalidLLMOutputError, LLMOutputTruncatedError, PiiUnavailableError
from app.observability import log_event
from app.privacy.detector import redact_pii
from app.prompts.loader import render_grounded_prompt
from app.schemas.estimation import UsageInfo
from app.schemas.rag import (
    EstimationQuery,
    GroundedDraft,
    GroundedEstimate,
    GroundedTask,
    RetrievalResult,
    RetrievedBudget,
    RetrievedSource,
    TranscriptEstimateResponse,
)
from app.services import guardrails, llm_client
from app.services.query_reformulator import compose_search_text, reformulate
from app.services.structured import parse, response_format
from app.tokens import count_tokens

log = structlog.get_logger(__name__)

MAX_ATTEMPTS = 2  # El borrador y una corrección.


class BudgetFinder(Protocol):
    async def find_budgets(self, query: str, *, k: int, max_distance: float, sector: str | None = None) -> RetrievalResult: ...


async def redact_or_refuse(text: str) -> str:
    """Solo Presidio ve los nombres: con el respaldo de regex uno saldría al proveedor, así que no se envía nada (503)."""
    redacted, _, engine = await asyncio.to_thread(redact_pii, text)
    if engine != "presidio":
        raise PiiUnavailableError
    return redacted


async def _without_personal_data(budget: RetrievedBudget) -> RetrievedBudget:
    names = (await redact_or_refuse("\n".join(phase.name for phase in budget.phases))).split("\n")
    phases = [phase.model_copy(update={"name": name}) for phase, name in zip(budget.phases, names, strict=True)] if budget.phases else []
    return budget.model_copy(update={"content": await redact_or_refuse(budget.content), "phases": phases})


def fit_to_budget(budgets: Sequence[RetrievedBudget], max_tokens: int) -> list[RetrievedBudget]:
    """Presupuestos enteros, del más parecido al menos, mientras quepa su texto. El primero entra siempre: sin él no hay contexto."""
    kept: list[RetrievedBudget] = []
    used = 0
    for budget in budgets:
        used += count_tokens(budget.content)
        if kept and used > max_tokens:
            break
        kept.append(budget)
    return kept


def draft_problems(draft: GroundedDraft, known: set[int]) -> list[str]:
    """Lo que el modelo tiene que corregir: citas inventadas o una confianza que no cuadra con el contenido."""
    problems = []
    if invented := sorted(cited_ids(draft) - known):
        problems.append(f"citas fuentes que no existen: {invented}. Las que hay son {sorted(known)}.")
    if draft.confidence == "insufficient":
        if draft.tasks or not draft.insufficient_context_explanation:
            problems.append("con confidence «insufficient», tasks va vacío e insufficient_context_explanation explica qué falta.")
    elif not draft.tasks:
        problems.append("faltan las tareas; si las fuentes no bastan, usa confidence «insufficient».")
    elif not is_grounded(draft, known):
        problems.append("ninguna tarea cita una fuente; si las fuentes no sirven, usa confidence «insufficient».")
    return problems


def is_grounded(draft: GroundedDraft, known: set[int]) -> bool:
    return any(source in known for task in draft.tasks for source in task.sources)


def cited_ids(draft: GroundedDraft) -> set[int]:
    return {citation.source_id for citation in draft.sources} | {source for task in draft.tasks for source in task.sources}


def finish(draft: GroundedDraft, known: set[int]) -> tuple[GroundedEstimate, list[str]]:
    """Costes y totales por código. Tras la corrección, las citas inventadas se quitan y la confianza baja a ``low``; sin ninguna
    válida no hay respaldo, así que tampoco cifras."""
    if draft.confidence == "insufficient":
        return insufficient(draft.reasoning, draft.insufficient_context_explanation or ""), []
    if not is_grounded(draft, known):
        return insufficient(
            "El modelo propuso tareas sin apoyarlas en ningún presupuesto histórico, tampoco tras pedirle la corrección.",
            "Ninguna tarea tiene respaldo en los presupuestos encontrados. Hace falta una estimación manual.",
        ), []
    warnings = []
    if invented := sorted(cited_ids(draft) - known):
        warnings.append(f"Se quitaron citas a fuentes que no se habían entregado: {invented}. La confianza baja a low.")
    tasks = [
        GroundedTask(
            **{**task.model_dump(), "sources": [s for s in dict.fromkeys(task.sources) if s in known]},
            cost_eur=round(task.hours * RATE_CARD[task.role]["rate_eur_hour"], 2),
        )
        for task in draft.tasks
    ]
    if unsupported := [task.name for task in tasks if not task.sources]:
        warnings.append(f"Tareas sin respaldo en el histórico: {', '.join(unsupported)}.")
    estimate = GroundedEstimate(
        confidence="low" if invented else draft.confidence, reasoning=draft.reasoning, tasks=tasks, assumptions=draft.assumptions,
        sources=[citation for citation in draft.sources if citation.source_id in known],
        total_hours=round(sum(task.hours for task in tasks), 2), total_cost_eur=round(sum(task.cost_eur for task in tasks), 2),
    )
    return estimate, warnings


def insufficient(reasoning: str, explanation: str) -> GroundedEstimate:
    return GroundedEstimate(confidence="insufficient", reasoning=reasoning, insufficient_context_explanation=explanation)


async def _generate(
    query: EstimationQuery, budgets: Sequence[RetrievedBudget], calls: list[llm_client.LLMResult]
) -> tuple[GroundedEstimate, list[str]]:
    settings = get_settings()
    known = {budget.source_id for budget in budgets}
    draft: GroundedDraft | None = None
    problems: list[str] = []
    for _ in range(MAX_ATTEMPTS):
        system, user = render_grounded_prompt(query, budgets, roles=list(RATE_CARD), correction=" ".join(problems))
        # Sin Langfuse: el texto del histórico no sale a una traza.
        result = await llm_client.complete_untraced(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format("grounded_estimate", GroundedDraft), model=settings.LLM_MODEL, max_tokens=settings.LLM_MAX_TOKENS,
        )
        calls.append(result)
        if result.finish_reason == "length":  # Aunque el JSON valga, faltan tareas. Repetir no lo alarga.
            raise LLMOutputTruncatedError
        try:
            draft = parse(GroundedDraft, result.content)
        except ValueError:
            draft, problems = None, ["el JSON no cumple el formato pedido o trae tildes mal codificadas."]
            continue
        problems = draft_problems(draft, known)
        if not problems:
            break
    # Las citas se pueden quitar; una estimación sin tareas o incoherente no se arregla.
    if draft is None or (draft.confidence == "insufficient") == bool(draft.tasks) or (
        draft.confidence == "insufficient" and not draft.insufficient_context_explanation
    ):
        raise InvalidLLMOutputError("El modelo no devolvió una estimación válida tras una corrección. Repite la petición.")
    return finish(draft, known)


async def estimate_from_transcript(transcript: str, finder: BudgetFinder) -> TranscriptEstimateResponse:
    settings = get_settings()
    started = time.perf_counter()
    text = await redact_or_refuse(transcript)
    guardrails.guard_input(text)  # Inyección: registra o rechaza según GUARDRAILS_MODE.

    query, calls = await reformulate(text)
    search_text = compose_search_text(query)
    if search_text:
        found = await finder.find_budgets(search_text, k=settings.RAG_TOP_K, max_distance=settings.RAG_MAX_DISTANCE, sector=query.sector)
    else:
        found = RetrievalResult(budgets=[], low_confidence=True, candidates=0)
    budgets = fit_to_budget(found.budgets, settings.RAG_MAX_CONTEXT_TOKENS)
    if budgets:
        # Los seudónimos parecen datos reales y no aportan nada a la estimación.
        budgets = [await _without_personal_data(budget) for budget in budgets]
        estimate, warnings = await _generate(query, budgets, calls)
    elif not search_text:
        estimate, warnings = insufficient(
            "La transcripción no dice qué se quiere construir, así que no se buscó en el histórico.",
            "Falta el alcance: qué tiene que hacer el producto y para quién.",
        ), []
    else:
        scope = f" en el sector {query.sector}" if query.sector else ""
        estimate, warnings = insufficient(
            "La búsqueda no encontró presupuestos históricos parecidos, así que no se llamó al generador.",
            f"No hay presupuestos históricos lo bastante parecidos{scope}. Hace falta una estimación manual.",
        ), []

    costs = [call.cost_usd for call in calls]
    response = TranscriptEstimateResponse(
        estimate=estimate, query=query, search_text=search_text, warnings=warnings, low_confidence=found.low_confidence,
        retrieved=[RetrievedSource(**budget.model_dump(exclude={"content"})) for budget in budgets],
        model=calls[-1].model, usage=_usage(calls), cost_usd=None if None in costs else sum(costs),
        latency_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    log_event(
        "rag_estimate_done", confidence=estimate.confidence, candidates=found.candidates, sources=len(budgets), sector=query.sector,
        llm_calls=len(calls), warnings=len(warnings), cost_usd=response.cost_usd, latency_ms=response.latency_ms,
    )
    return response


def _usage(calls: Sequence[llm_client.LLMResult]) -> UsageInfo:
    return UsageInfo(
        input_tokens=sum(c.input_tokens for c in calls), output_tokens=sum(c.output_tokens for c in calls),
        total_tokens=sum(c.total_tokens for c in calls), cached_tokens=sum(c.cached_tokens for c in calls),
    )
