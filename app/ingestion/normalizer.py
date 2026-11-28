"""De registros limpios y unidades de texto a ``Document`` (plan de la sesión 6, §3.2 y §3.3).

Lo que se indexa no es lo que se inyecta: el ``content`` de un presupuesto es prosa semántica
sin horas ni importes; las cifras viajan en ``metadata.extra``. Los metadatos del catálogo se
aplican **después** de lo que proponga el parser, así que este no puede falsearlos.
Función pura: sin red, sin disco, sin PII sin tratar (la seudonimización va después).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any

from app.ingestion.parsers.base import ParsedUnit
from app.ingestion.pii.generalize import generalize_profile
from app.ingestion.pii.hashing import opaque_id
from app.schemas.ingestion import Authority, BudgetRecord, CatalogSource, Document, DocumentMetadata

# Campos que el parser puede proponer; el resto de ``DocumentMetadata`` es del catálogo o del pipeline.
PARSER_FIELDS = frozenset({"title", "section_title", "page_number", "sector", "project_type", "valid_from", "authority", "extra"})


def _catalog_fields(source: CatalogSource, catalog_version: str) -> dict[str, Any]:
    return {
        "source_name": source.name,
        "source_location": source.location,
        "layer": source.layer,
        "access_level": source.sensitivity.access_level,
        "contains_pii": source.sensitivity.contains_pii,
        "catalog_version": catalog_version,
    }


def _declared_authority(source: CatalogSource) -> Authority | str:
    return source.authority if source.authority in ("draft", "proposal", "signed", "actual") else "n/a"


def _metadata(
    source: CatalogSource,
    *,
    catalog_version: str,
    source_id: str,
    proposed: dict[str, Any],
    parser_name: str,
    parser_version: str,
    ingested_at: datetime,
) -> DocumentMetadata:
    allowed = {key: value for key, value in proposed.items() if key in PARSER_FIELDS}
    allowed.setdefault("authority", _declared_authority(source))
    # El orden importa: catálogo y pipeline van al final y pisan lo que haya propuesto el parser.
    data = {
        **allowed,
        **_catalog_fields(source, catalog_version),
        "source_id": source_id,
        "ingested_at": ingested_at,
        "parser_name": parser_name,
        "parser_version": parser_version,
        "pseudonymized": False,
    }
    return DocumentMetadata(**data)


# --------------------------------------------------------------------------- presupuestos


def _list(items: list[str]) -> str:
    return "; ".join(item.strip().rstrip(".") for item in items if item.strip())


def budget_content(record: BudgetRecord, *, k_anonymity_risk: bool = False) -> str:
    """Prosa breve en español: alcance, tareas por fase y rol, riesgos y suposiciones. Sin horas ni importes."""
    profile = generalize_profile(record.client_profile, k_anonymity_risk=k_anonymity_risk)
    lines = [
        f"{record.title}.",
        f"Sector: {record.sector}. Tipo de proyecto: {record.project_type}.",
        f"Cliente: {profile}.",
        record.summary.strip(),
    ]
    if record.technologies:
        lines.append(f"Tecnologías: {', '.join(record.technologies)}.")
    for phase in record.phases:
        tasks = ", ".join(f"{task.name} ({task.role})" for task in phase.tasks)
        lines.append(f"Fase {phase.name}: {tasks}.")
    if record.risks:
        lines.append(f"Riesgos: {_list(record.risks)}.")
    if record.assumptions:
        lines.append(f"Suposiciones: {_list(record.assumptions)}.")
    return "\n".join(line for line in lines if line.strip())


def budget_figures(record: BudgetRecord, unknown_fields: list[str] | None = None) -> dict[str, Any]:
    """Cifras para filtrar y mostrar; no entran en el embedding."""
    extra: dict[str, Any] = {
        "hours_by_phase": {phase.name: round(sum(task.hours for task in phase.tasks), 2) for phase in record.phases},
        "total_hours": record.total_hours,
        "duration_weeks_min": record.duration_weeks_min,
        "duration_weeks_max": record.duration_weeks_max,
        "team_size": round(sum(member.count for member in record.team), 2),
        "technologies": list(record.technologies),
        "version": record.version,
    }
    if record.authority == "actual":
        extra["estimated_hours"] = record.estimated_hours
        extra["actual_hours"] = record.total_hours
    if unknown_fields:
        extra["field_unknown"] = sorted(unknown_fields)
    return extra


def budget_document(
    record: BudgetRecord,
    source: CatalogSource,
    *,
    catalog_version: str,
    parser_name: str,
    parser_version: str,
    ingested_at: datetime,
    unknown_fields: list[str] | None = None,
    k_anonymity_risk: bool = False,
) -> Document:
    source_id = opaque_id(source.name, record.budget_id)
    proposed = {
        "title": record.title,
        "sector": record.sector,
        "project_type": record.project_type,
        "authority": record.authority,
        "valid_from": record.signed_at,
        "extra": budget_figures(record, unknown_fields),
    }
    metadata = _metadata(
        source, catalog_version=catalog_version, source_id=source_id, proposed=proposed,
        parser_name=parser_name, parser_version=parser_version, ingested_at=ingested_at,
    )
    # Id determinista por fuente, id opaco y autoridad: reindexar es un upsert y dos versiones
    # de la misma autoridad colapsan en un solo Document.
    content = budget_content(record, k_anonymity_risk=k_anonymity_risk)
    return Document(id=f"{source.name}:{source_id}:{record.authority}", content=content, metadata=metadata)


# --------------------------------------------------------------------------- unidades de texto


def unit_document(
    unit: ParsedUnit, source: CatalogSource, *, catalog_version: str, parser_name: str, parser_version: str, ingested_at: datetime
) -> Document:
    source_id = opaque_id(source.name, unit.original_id)
    if unit.metadata.get("extra") is not None and not isinstance(unit.metadata["extra"], dict):
        raise ValueError("extra debe ser un diccionario")
    proposed = {**unit.metadata}
    if isinstance(proposed.get("valid_from"), datetime):
        proposed["valid_from"] = proposed["valid_from"].date()
    if "valid_from" in proposed and not isinstance(proposed["valid_from"], date):
        proposed.pop("valid_from")
    metadata = _metadata(
        source, catalog_version=catalog_version, source_id=source_id, proposed=proposed,
        parser_name=parser_name, parser_version=parser_version, ingested_at=ingested_at,
    )
    return Document(id=f"{source.name}:{source_id}:{unit.part}", content=unit.text, metadata=metadata)


def to_documents(
    items: Iterable[BudgetRecord | ParsedUnit],
    source: CatalogSource,
    *,
    catalog_version: str,
    parser_name: str,
    parser_version: str,
    ingested_at: datetime | None = None,
    unknown_fields: dict[tuple[str, str, int], list[str]] | None = None,
    k_anonymity_risk_ids: set[str] | None = None,
) -> list[Document]:
    """Construye los ``Document`` de una fuente. ``unknown_fields`` viene de la limpieza (``(budget_id, authority, version)`` → campos)."""
    stamp = ingested_at or datetime.now(UTC)
    unknown = unknown_fields or {}
    risky = k_anonymity_risk_ids or set()
    common = {"catalog_version": catalog_version, "parser_name": parser_name, "parser_version": parser_version, "ingested_at": stamp}
    documents: list[Document] = []
    for item in items:
        if isinstance(item, BudgetRecord):
            documents.append(
                budget_document(
                    item, source, **common, unknown_fields=unknown.get(item.key),
                    k_anonymity_risk=item.budget_id in risky,
                )
            )
        else:
            documents.append(unit_document(item, source, **common))
    return documents
