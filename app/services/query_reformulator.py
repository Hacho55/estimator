"""De la transcripción a la ficha con la que se busca en el histórico (sesión 9, ADR 0014).

Una transcripción no es una consulta: su embedding promedia los temas y la charla. Una llamada al modelo extrae lo que se pide y el
código compone un texto corto con la misma forma que los presupuestos del almacén.
"""

from __future__ import annotations

import structlog

from app.domain.labels import PROJECT_TYPES, SECTORS
from app.errors import InvalidLLMOutputError, LLMOutputTruncatedError
from app.prompts.loader import render_reformulation_prompt
from app.schemas.rag import EstimationQuery
from app.services import llm_client
from app.services.structured import parse, response_format

log = structlog.get_logger(__name__)

MAX_ATTEMPTS = 2


async def reformulate(transcript: str) -> tuple[EstimationQuery, list[llm_client.LLMResult]]:
    """La ficha y las llamadas que costó. ``transcript`` llega ya tachada. Una respuesta que no vale se repite una vez."""
    system, user = render_reformulation_prompt(transcript, sectors=sorted(SECTORS), project_types=sorted(PROJECT_TYPES))
    calls: list[llm_client.LLMResult] = []
    for _ in range(MAX_ATTEMPTS):
        result = await llm_client.complete(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format("estimation_query", EstimationQuery), name="reformulate-query",
        )
        calls.append(result)
        if result.finish_reason == "length":
            raise LLMOutputTruncatedError
        try:
            return parse(EstimationQuery, result.content), calls
        except ValueError:
            log.warning("reformulation_invalid", attempt=len(calls), model=result.model)  # Sin el contenido: repite la transcripción.
    raise InvalidLLMOutputError("El modelo no devolvió una ficha válida del proyecto. Repite la petición.")


def compose_search_text(query: EstimationQuery) -> str:
    """La ficha con la forma de un presupuesto del almacén (``app/rag/chunking/source.py``). Lo que falta no se escribe.

    Vacío si no se sabe qué construir: buscar solo por sector o tecnología daría precedentes de cualquier cosa."""
    if not query.function.strip() and not query.features:
        return ""
    labels = [f"Sector: {query.sector}." if query.sector else "", f"Tipo de proyecto: {query.project_type}." if query.project_type else ""]
    conditions = [*query.constraints, *query.regulations]
    lines = [
        f"{query.function.strip().rstrip('.')}." if query.function.strip() else "",
        " ".join(label for label in labels if label),
        f"Funcionalidades: {', '.join(query.features)}." if query.features else "",
        f"Condicionante principal: {'; '.join(conditions)}." if conditions else "",
        f"Tecnologías: {', '.join(query.technologies)}." if query.technologies else "",
    ]
    return "\n".join(line for line in lines if line)
