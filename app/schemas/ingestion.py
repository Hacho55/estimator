"""Contratos del pipeline offline de ingesta (sesión 6, ADR 0006 y 0007).

Tres familias:

* **Catálogo**: qué fuentes existen, a qué capa van y si entran (`DataCatalog`).
* **Registro limpio**: forma estricta de un presupuesto tras la limpieza (`BudgetRecord`).
* **Documento**: salida canónica de la ingesta (`Document`), lo único que verá el troceado.

Todo es ``extra="forbid"``: un campo desconocido es un error, no un silencio.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Layer = Literal["cag", "rag", "eval", "runtime", "none"]
Decision = Literal["include", "review", "exclude"]
Authority = Literal["draft", "proposal", "signed", "actual"]
AccessLevel = Literal["public", "internal", "confidential"]
SourceKind = Literal["filesystem", "http", "runtime"]
SourceFormat = Literal["json", "txt", "md", "docx", "pdf", "xlsx", "csv", "xml", "yaml", "python", "mixed"]
PdfClass = Literal["digital", "digital_with_tables", "scanned"]
JobStatus = Literal["pending", "running", "completed", "failed"]

AUTHORITY_RANK: dict[str, int] = {"draft": 0, "proposal": 1, "signed": 2, "actual": 3}
_SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# --------------------------------------------------------------------------- catálogo


class Quality(_Strict):
    """Cuatro dimensiones 1–5. No se promedian: basta una por debajo de 3 para no estar lista."""

    completeness: int = Field(ge=1, le=5)
    consistency: int = Field(ge=1, le=5)
    actuality: int = Field(ge=1, le=5)
    reliability: int = Field(ge=1, le=5)

    @property
    def rag_ready(self) -> bool:
        return min(self.completeness, self.consistency, self.actuality, self.reliability) >= 3


class Sensitivity(_Strict):
    contains_pii: bool
    pii_types: list[str] = Field(default_factory=list)
    access_level: AccessLevel = "internal"


class Refresh(_Strict):
    declared: str
    observed_last_update: date | None = None
    observed_note: str = ""


class Volume(_Strict):
    records: int | None = Field(default=None, ge=0)
    size_mb: float | None = Field(default=None, ge=0)
    note: str = ""


class Lineage(_Strict):
    upstream: str
    transformations: list[str] = Field(default_factory=list)


class CatalogSource(_Strict):
    name: str
    description: str
    kind: SourceKind
    location: str  # Ruta relativa a INGESTION_DATA_ROOT, URL o módulo.
    format: SourceFormat
    owner_technical: str  # Rol, no email personal.
    owner_business: str
    layer: Layer
    decision: Decision
    decision_reason: str = ""
    authority: Authority | Literal["mixed", "n/a"] = "n/a"
    source_id_field: str | None = None  # Campo del registro que identifica el original.
    coverage: list[str] = Field(default_factory=list)  # Sectores o tipos que cubre.
    pdf_class: PdfClass | None = None
    volume: Volume = Field(default_factory=Volume)
    refresh: Refresh
    quality: Quality
    sensitivity: Sensitivity
    lineage: Lineage
    notes: str = ""

    @field_validator("name")
    @classmethod
    def _snake_case(cls, value: str) -> str:
        if not _SNAKE.match(value):
            raise ValueError("name debe ser snake_case en minúsculas")
        return value

    @model_validator(mode="after")
    def _rules(self) -> CatalogSource:
        if self.decision != "include" and not self.decision_reason.strip():
            raise ValueError(f"{self.name}: una decisión '{self.decision}' necesita decision_reason")
        if self.layer == "eval" and self.decision == "include":
            raise ValueError(f"{self.name}: una fuente de evaluación nunca entra en el corpus")
        if self.layer == "rag" and self.decision == "include" and not self.quality.rag_ready:
            raise ValueError(f"{self.name}: incluida en RAG con una dimensión de calidad < 3")
        return self


class DataCatalog(_Strict):
    version: str
    last_audited: date
    sources: list[CatalogSource]

    @model_validator(mode="after")
    def _unique(self) -> DataCatalog:
        names = [source.name for source in self.sources]
        duplicated = sorted({name for name in names if names.count(name) > 1})
        if duplicated:
            raise ValueError(f"fuentes duplicadas: {duplicated}")
        return self

    def find(self, name: str) -> CatalogSource | None:
        return next((source for source in self.sources if source.name == name), None)

    def included_sources(self, layer: Layer | None = None) -> list[CatalogSource]:
        return [s for s in self.sources if s.decision == "include" and (layer is None or s.layer == layer)]


# --------------------------------------------------------------------------- registro limpio


class BudgetTask(_Strict):
    name: str = Field(min_length=1)
    role: str = Field(min_length=1)  # Canónico: clave de RATE_CARD.
    hours: float = Field(ge=0)


class BudgetPhase(_Strict):
    name: str = Field(min_length=1)
    tasks: list[BudgetTask] = Field(min_length=1)


class BudgetTeamMember(_Strict):
    role: str
    count: float = Field(gt=0)
    dedication: float = Field(gt=0, le=1)


class BudgetRecord(_Strict):
    """Presupuesto ya limpio (horas, moneda y fechas normalizadas). Se valida por registro.

    Los identificativos (cliente, contacto, margen, pago, notas) **no** están: la minimización
    ocurre al limpiar (ADR 0007). ``client_key`` solo sirve para cruzar, nunca se indexa.
    """

    budget_id: str = Field(pattern=r"^BUDGET-\d{4}-\d{4}$")
    version: int = Field(ge=1)
    authority: Authority
    status: Literal["completed", "cancelled", "in_progress"]
    client_key: str = Field(min_length=2)
    client_kind: Literal["company", "freelancer", "public"]
    client_profile: str
    sector: str
    project_type: str
    title: str
    summary: str
    currency: Literal["EUR", "USD", "GBP"]
    signed_at: date
    technologies: list[str]
    phases: list[BudgetPhase] = Field(min_length=1)
    team: list[BudgetTeamMember] = Field(min_length=1)
    duration_weeks_min: int = Field(gt=0)
    duration_weeks_max: int = Field(gt=0)
    total_hours: float = Field(gt=0)
    total_amount: float = Field(ge=0)
    estimated_hours: float | None = Field(default=None, gt=0)  # Solo en `actual`.
    assumptions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    materialized_risks: list[str] | None = None  # None = desconocido, [] = ninguno.
    related_transcript_ids: list[str] = Field(default_factory=list)

    @property
    def key(self) -> tuple[str, str, int]:
        """Clave única de un registro en todas las búsquedas por registro: ``(budget_id, authority, version)``."""
        return (self.budget_id, self.authority, self.version)

    @model_validator(mode="after")
    def _coherent(self) -> BudgetRecord:
        if self.duration_weeks_min > self.duration_weeks_max:
            raise ValueError("duration_weeks_min > duration_weeks_max")
        hours = round(sum(task.hours for phase in self.phases for task in phase.tasks), 2)
        if abs(hours - self.total_hours) > 0.5:
            raise ValueError(f"total_hours {self.total_hours} no cuadra con las tareas ({hours})")
        return self


# --------------------------------------------------------------------------- documento


class DocumentMetadata(_Strict):
    # Del catálogo (se aplican después del parser: el parser no puede falsearlos).
    source_name: str
    source_location: str
    layer: Layer
    access_level: AccessLevel
    contains_pii: bool
    catalog_version: str
    # Del parser.
    source_id: str  # Opaco (`ref-…`), citable y no sensible.
    authority: Authority | Literal["n/a"] = "n/a"
    valid_from: date | None = None
    title: str | None = None
    section_title: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    sector: str | None = None
    project_type: str | None = None
    # Del pipeline.
    ingested_at: datetime
    parser_name: str
    parser_version: str
    pseudonymized: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)  # Cifras, hablante, hora, etc.


class Document(_Strict):
    """Salida canónica de la ingesta. ``id`` es determinista: reindexar es un *upsert*."""

    id: str
    content: str = Field(min_length=1)
    metadata: DocumentMetadata


# --------------------------------------------------------------------------- API de ingesta


class IngestionRunRequest(_Strict):
    source_name: str = Field(
        min_length=1, max_length=128, description="Nombre de la fuente en `data/catalog/catalog.yaml`, p. ej. `historical_budgets`."
    )


class IngestionJob(_Strict):
    job_id: str
    source_name: str
    status: JobStatus
    documents_count: int = 0
    quarantined_count: int = 0
    discarded_count: int = 0
    error_code: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
