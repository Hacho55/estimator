"""Contratos de la estimación con histórico (sesión 9, ADR 0014): ficha, presupuestos recuperados, borrador y respuesta."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from app.config import get_settings
from app.domain.labels import PROJECT_TYPES, SECTORS
from app.domain.normalize import canonical_role
from app.domain.rates import RATE_CARD
from app.schemas.estimation import UsageInfo

Scale = Literal["small", "medium", "large", "unknown"]
Confidence = Literal["high", "medium", "low", "insufficient"]
Relevance = Literal["primary", "supporting", "tangential"]
Impact = Literal["high", "medium", "low"]


def _known(labels: frozenset[str]):
    """Una etiqueta fuera del vocabulario no sirve de filtro: vale como «no se sabe»."""
    return lambda value: value if isinstance(value, str) and value in labels else None


def _role(value: object) -> object:
    return (canonical_role(value) or value) if isinstance(value, str) else value


SectorLabel = Annotated[str | None, BeforeValidator(_known(SECTORS)), Field(json_schema_extra={"enum": [*sorted(SECTORS), None]})]
ProjectTypeLabel = Annotated[
    str | None, BeforeValidator(_known(PROJECT_TYPES)), Field(json_schema_extra={"enum": [*sorted(PROJECT_TYPES), None]})
]
RoleLabel = Annotated[
    str, BeforeValidator(_role), Field(pattern=f"^({'|'.join(RATE_CARD)})$", json_schema_extra={"enum": list(RATE_CARD)})
]


class EstimationQuery(BaseModel):
    """La ficha: lo que la transcripción dice del proyecto. Un campo sin evidencia queda vacío."""

    function: Annotated[str, BeforeValidator(lambda value: value or "")] = Field(
        default="", description="Qué quiere construir el cliente, en una frase corta y técnica. Vacío si no lo dice."
    )
    features: Annotated[list[str], AfterValidator(lambda items: [item.strip() for item in items if item.strip()])] = Field(
        default_factory=list, description="Funcionalidades pedidas, de 2 a 6 palabras cada una."
    )
    technologies: list[str] = Field(default_factory=list)
    sector: SectorLabel = None
    project_type: ProjectTypeLabel = None
    scale: Scale = "unknown"
    country: str | None = None
    regulations: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)


class PhaseHours(BaseModel):
    name: str
    hours: float


class RetrievedSource(BaseModel):
    """Un presupuesto histórico encontrado, sin su texto. ``source_id`` es lo que se cita."""

    source_id: int = Field(description="Id del documento en el almacén (`document_id` en `/search`).")
    title: str
    sector: str | None = None
    project_type: str | None = None
    year: int | None = None
    hours: float = Field(description="Horas totales del presupuesto.")
    phases: list[PhaseHours] = Field(default_factory=list, description="Horas de cada fase, leídas del histórico.")
    distance: float = Field(description="Distancia coseno a la ficha: menor es más parecido.")


class RetrievedBudget(RetrievedSource):
    content: str


class RetrievalResult(BaseModel):
    budgets: list[RetrievedBudget]
    low_confidence: bool = Field(description="Ningún presupuesto quedó dentro del umbral.")
    candidates: int = Field(ge=0, description="Presupuestos comparados antes de aplicar el umbral.")
    sector: str | None = Field(default=None, description="Sector por el que se filtró, si la ficha lo traía.")


class SourceCitation(BaseModel):
    source_id: int
    relevance: Relevance
    used_for: str = Field(description="Qué aportó este presupuesto a la estimación.")


class Assumption(BaseModel):
    description: str
    impact: Impact
    rationale: str


class DraftGroundedTask(BaseModel):
    phase: str
    name: str
    role: RoleLabel
    hours: float = Field(gt=0, le=10_000)  # Más que cualquier presupuesto entero del histórico: es un error del modelo.
    sources: list[int] = Field(default_factory=list, description="source_id de los presupuestos en que se apoya.")


class GroundedDraft(BaseModel):
    """Lo que propone el modelo. Sin costes ni totales: los calcula el código."""

    confidence: Confidence
    reasoning: str
    tasks: list[DraftGroundedTask] = Field(default_factory=list)
    sources: list[SourceCitation] = Field(default_factory=list)
    assumptions: list[Assumption] = Field(default_factory=list)
    insufficient_context_explanation: str | None = None


class GroundedTask(DraftGroundedTask):
    cost_eur: float


class GroundedEstimate(BaseModel):
    confidence: Confidence = Field(description="`insufficient`: no hay histórico suficiente y no se estima.")
    total_hours: float | None = None
    total_cost_eur: float | None = None
    tasks: list[GroundedTask] = Field(default_factory=list)
    sources: list[SourceCitation] = Field(default_factory=list)
    assumptions: list[Assumption] = Field(default_factory=list)
    reasoning: str
    insufficient_context_explanation: str | None = None


class TranscriptEstimateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transcript: str = Field(
        min_length=100, max_length=get_settings().TRANSCRIPTION_MAX_CHARS, description="Transcripción de la reunión, tal cual."
    )


class TranscriptEstimateResponse(BaseModel):
    estimate: GroundedEstimate
    query: EstimationQuery = Field(description="Ficha extraída de la transcripción.")
    search_text: str = Field(description="Texto con el que se buscó en el histórico.")
    retrieved: list[RetrievedSource] = Field(description="Presupuestos entregados al generador, del más parecido al menos.")
    low_confidence: bool = Field(description="Ningún presupuesto quedó dentro del umbral: no se llamó al generador.")
    warnings: list[str] = Field(default_factory=list, description="Lo que corrigió o avisa el código.")
    model: str
    usage: UsageInfo
    cost_usd: float | None = Field(description="Llamadas al modelo de texto; `null` si el proxy no informa de alguna.")
    latency_ms: float
