"""Datos del histórico que necesitan las demás fuentes: quiénes son los clientes y qué es cada presupuesto.

Se construye en memoria al ingerir y no se escribe: contiene nombres reales. Sirve para dos cosas:
quitar los clientes del texto libre y enlazar una unidad (p. ej. una propuesta) con el presupuesto que cita.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.domain.labels import PROJECT_TYPES, SECTORS
from app.ingestion.loaders import Loader, LoaderError, loader_for
from app.ingestion.parsers.base import ParsedUnit, ParseError, ParserRegistry
from app.ingestion.pii.clients import ClientDirectory
from app.ingestion.pii.hashing import BUDGETS_SOURCE, budget_ref
from app.ingestion.pii.pseudonymizer import BUDGET_ID_RE
from app.schemas.ingestion import AUTHORITY_RANK, BudgetRecord, CatalogSource, DataCatalog

BUDGET_REF_KEY = "budget_ref"  # En ``metadata.extra``: id opaco del presupuesto citado.


class ReferencesUnavailable(Exception):
    """El histórico no está incluido o no se pudo leer: sin él no se sabe qué nombres quitar."""


@dataclass(frozen=True)
class CorpusReferences:
    clients: ClientDirectory = field(default_factory=ClientDirectory)
    budgets: dict[str, dict[str, str]] = field(default_factory=dict)  # BUDGET-… → sector y tipo de proyecto.


def client_directory(records: Iterable[Any]) -> ClientDirectory:
    """Nombres tal como vienen en el histórico crudo: también los de registros que la limpieza descarta."""
    clients = [record.get("client") for record in records if isinstance(record, dict)]
    return ClientDirectory((c["name"], c.get("kind")) for c in clients if isinstance(c, dict) and isinstance(c.get("name"), str))


def budget_labels(valid: Iterable[BudgetRecord]) -> dict[str, dict[str, str]]:
    """Sector y tipo de los presupuestos que sí se publican (limpios y válidos), de su versión más reciente."""
    latest: dict[str, BudgetRecord] = {}
    for record in valid:
        if record.budget_id not in latest or record.version >= latest[record.budget_id].version:
            latest[record.budget_id] = record
    # Solo vocabulario cerrado: se heredan también en fuentes que no pasan por la seudonimización.
    labels = {budget_id: {"sector": r.sector, "project_type": r.project_type} for budget_id, r in latest.items()}
    return {budget_id: {name: v for name, v in found.items() if v in SECTORS | PROJECT_TYPES} for budget_id, found in labels.items()}


def load_references(catalog: DataCatalog, source: CatalogSource, loader: Loader, registry: ParserRegistry) -> CorpusReferences:
    """Lee el histórico del catálogo, entero o falla: un fichero ilegible puede ser el único que nombra a un cliente."""
    budgets = catalog.find(BUDGETS_SOURCE)
    if budgets is None or budgets.decision != "include":
        raise ReferencesUnavailable("el catálogo no incluye el histórico")
    parser = registry.for_format(budgets.format)
    if parser is None:
        raise ReferencesUnavailable("no hay parser para el histórico")
    records: list[dict[str, Any]] = []
    try:
        for blob in (loader if budgets.kind == source.kind else loader_for(budgets)).load(budgets):
            part = parser.parse(blob)
            if part.rejections:
                raise ReferencesUnavailable("el histórico tiene registros ilegibles")
            records.extend(part.records)
    except (LoaderError, ParseError) as exc:
        raise ReferencesUnavailable(f"no se pudo leer el histórico: {exc.code}") from exc
    clients = client_directory(records)
    if not len(clients):
        raise ReferencesUnavailable("el histórico no aporta ningún nombre de cliente")
    if not links(source):
        return CorpusReferences(clients)
    from app.ingestion.cleaning import clean_and_validate

    return CorpusReferences(clients, budget_labels(clean_and_validate(records, budgets, dev=False).valid))


def links(source: CatalogSource) -> bool:
    """Solo enlazan los documentos con autoridad declarada (propuestas, contratos). Una reunión no: su presupuesto
    es la respuesta que se le pide a la recuperación."""
    return source.authority in AUTHORITY_RANK


def link_units(units: list[ParsedUnit], references: CorpusReferences, *, salt: str | None = None) -> dict[str, int]:
    """Si un documento cita un único presupuesto publicado, todas sus unidades heredan sector, tipo y referencia.

    Solo rellena lo que el parser no trajo. Varias citas distintas no enlazan: no se adivina.
    """
    grouped: dict[str, list[ParsedUnit]] = {}
    for unit in units:
        grouped.setdefault(unit.original_id, []).append(unit)
    counts = {"linked": 0, "ambiguous": 0, "unknown": 0}
    for group in grouped.values():
        ids = {cited for unit in group for text in _citable(unit) for cited in BUDGET_ID_RE.findall(text)}
        if not ids:
            continue
        budget_id = next(iter(ids))
        if len(ids) > 1 or budget_id not in references.budgets:
            counts["ambiguous" if len(ids) > 1 else "unknown"] += 1
            continue
        counts["linked"] += 1
        ref = budget_ref(budget_id, salt=salt)
        for unit in group:
            for key, value in references.budgets[budget_id].items():
                if not unit.metadata.get(key):
                    unit.metadata[key] = value
            unit.metadata["extra"] = {**(unit.metadata.get("extra") or {}), BUDGET_REF_KEY: ref}
    return counts


def drop_proposed_refs(units: list[ParsedUnit]) -> None:
    """``budget_ref`` no se sanea porque lo genera ``link_units``: si lo propone un parser, se tira."""
    for unit in units:
        extra = unit.metadata.get("extra")
        if isinstance(extra, dict) and BUDGET_REF_KEY in extra:
            unit.metadata["extra"] = {key: value for key, value in extra.items() if key != BUDGET_REF_KEY}


def _citable(unit: ParsedUnit) -> list[str]:
    return [text for text in (unit.text, unit.metadata.get("title"), unit.metadata.get("section_title")) if isinstance(text, str)]
