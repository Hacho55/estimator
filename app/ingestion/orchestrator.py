"""Orquestador de la ingesta offline: del catálogo al JSONL de ``Document``.

Cargar → parsear → (presupuestos) limpiar y validar → normalizar → seudonimizar → escribir.
No conoce HTTP: la API y el CLI le pasan el job, el loader y los repositorios.

Doble puerta (parte 1): solo se ingiere una fuente que el catálogo declara ``include``.
Si la fuente tiene PII, **todo** el contenido pasa por el seudonimizador; si Presidio falla, el
job falla. Nunca se escribe texto sin tratar.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from app.config import get_settings
from app.domain.labels import KNOWN_LABELS
from app.ingestion.loaders.base import Loader, LoaderError
from app.ingestion.locking import corpus_lock, file_lock
from app.ingestion.normalizer import to_documents
from app.ingestion.parsers.base import ParsedUnit, ParseError, ParseResult, ParserRegistry
from app.ingestion.pii import Pseudonymizer, opaque_id
from app.ingestion.pii.clients import ClientDirectory
from app.ingestion.pii.hashing import BUDGETS_SOURCE, InsecureSaltError, require_private_salt
from app.ingestion.references import (
    BUDGET_REF_KEY,
    CorpusReferences,
    ReferencesUnavailable,
    client_directory,
    drop_proposed_refs,
    link_units,
    links,
    load_references,
)
from app.persistence.repositories import JobCounts, JobsRepository, MappingStore
from app.schemas.ingestion import BudgetRecord, CatalogSource, DataCatalog, Document

log = structlog.get_logger(__name__)

_TAGGED = re.compile(r"^(?P<speaker>[^():]+?)\s+\((?P<role>[^()]+)\):\s")


class IngestionRejected(Exception):
    """La fuente no existe o el catálogo no la incluye (puerta 1)."""

    def __init__(self, reason: str, *, decision: str | None = None, decision_reason: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.decision = decision
        self.decision_reason = decision_reason


class IngestionError(Exception):
    """Fallo del pipeline con un código estable para el ``error_code`` del job."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass
class IngestionResult:
    job_id: uuid.UUID
    source_name: str
    counts: JobCounts
    report: dict[str, Any]
    documents: list[Document] = field(default_factory=list)
    output_path: Path | None = None
    quarantine_path: Path | None = None


def check_source(catalog: DataCatalog, source_name: str) -> CatalogSource:
    """Puerta 1 (la 2 está en el router): la fuente existe y es ``include``."""
    source = catalog.find(source_name)
    if source is None:
        raise IngestionRejected("unknown_source")
    if source.decision != "include":
        raise IngestionRejected("source_not_included", decision=source.decision, decision_reason=source.decision_reason)
    return source


def default_documents_dir() -> Path:
    """``INGESTION_DOCUMENTS_DIR``: la misma carpeta que revisa el derecho al olvido."""
    return Path(get_settings().INGESTION_DOCUMENTS_DIR)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_documents(documents: list[Document], path: Path) -> list[Document]:
    """JSONL atómico, deduplicado por ``id`` (gana el último). Devuelve lo escrito."""
    unique = {document.id: document for document in documents}
    body = "".join(json.dumps(doc.model_dump(mode="json"), ensure_ascii=False) + "\n" for doc in unique.values())
    with file_lock(path):  # El olvido reescribe el mismo fichero: nunca a la vez.
        _atomic_write(path, body)
    return list(unique.values())


# --------------------------------------------------------------------------- seudonimización

# Claves de ``metadata.extra`` cuyo valor genera el código, no el origen (formato, hora validada, versión, nombres de campo).
# ``speaker`` se trata aparte: se deriva del contenido ya seudonimizado.
_TECHNICAL_EXTRA_KEYS = frozenset({"format", "timestamp", "version", "speaker", "field_unknown", BUDGET_REF_KEY})
# Nombres de campo que escribe el código en el primer nivel; cualquier otra clave viene del origen y se sanea.
_FIXED_EXTRA_KEYS = _TECHNICAL_EXTRA_KEYS | {
    "role", "technologies", "turn", "hours_by_phase", "total_hours", "duration_weeks_min", "duration_weeks_max",
    "team_size", "estimated_hours", "actual_hours",
}


def _scrub(value: Any, apply: Callable[[str], str]) -> Any:
    """Seudonimiza cada cadena de un valor anidado, **también las claves** (p. ej. nombres de fase). Números, intactos."""
    if isinstance(value, str):
        return apply(value)
    if isinstance(value, list):
        return [_scrub(item, apply) for item in value]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            cleaned[_free_key(apply(str(key)), cleaned)] = _scrub(item, apply)
        return cleaned
    return value


def _free_key(base: str, taken: dict[str, Any]) -> str:
    """Dos claves distintas no se pisan si acaban con el mismo texto."""
    name, number = base, 2
    while name in taken:
        name, number = f"{base} ({number})", number + 1
    return name


# Las etiquetas conocidas se conservan (aisladas, el detector las confunde con nombres); el resto se trata como texto libre.
ROLE_FALLBACK = "participante"


def _scrub_label(value: str, apply: Callable[[str], str]) -> str | None:
    """Etiqueta conocida, o cualquier otra en la que no se detecte PII; si se detecta, ``None``: un nombre falso no es un filtro."""
    if value.strip().casefold() in KNOWN_LABELS:
        return value
    return value if apply(value) == value else None


def _scrub_extra(extra: dict[str, Any], apply: Callable[[str], str]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, item in extra.items():
        if key in _TECHNICAL_EXTRA_KEYS:
            cleaned[key] = item
        elif key == "role" and isinstance(item, str):
            cleaned[key] = _scrub_label(item, apply) or ROLE_FALLBACK
        elif key == "technologies" and isinstance(item, list):
            cleaned[key] = [t for t in item if isinstance(t, str) and _scrub_label(t, apply)]
        else:
            name = key if key in _FIXED_EXTRA_KEYS else _free_key(apply(key), cleaned)
            cleaned[name] = _scrub(item, apply)
    return cleaned


def _fully_replaced(original: str, replacement: str) -> bool:
    """Un nombre cubierto a medias («Ana <CLIENTE>») no está seudonimizado."""
    kept = set(re.findall(r"\w{2,}", original.casefold())) & set(re.findall(r"\w{2,}", replacement.casefold()))
    return "<" not in replacement and not kept


def _pseudonymize(
    document: Document, pseudonymizer: Pseudonymizer, entity_docs: Counter[str], clients: ClientDirectory | None = None
) -> int:
    """Seudonimiza contenido, títulos y hablante. Devuelve cuántos hablantes hubo que enmascarar a mano."""
    meta = document.metadata
    try:
        role = meta.extra.get("role")

        def apply(text: str) -> str:
            return pseudonymizer.apply(text, source_name=meta.source_name, source_id=meta.source_id, clients=clients).text

        if isinstance(role, str) and _scrub_label(role, apply) is None:
            # El rol lleva PII: se quita de la cabecera del turno antes de seudonimizar, por si el turno solo lo detecta a medias.
            # La cabecera se reconstruye con los campos del parser, no se vuelve a extraer del texto (un rol puede llevar paréntesis).
            speaker = meta.extra.get("speaker")
            prefix = f"{speaker} ({role}): "
            if isinstance(speaker, str) and document.content.startswith(prefix):
                document.content = f"{speaker} ({ROLE_FALLBACK}): {document.content[len(prefix):]}"
        result = pseudonymizer.apply(document.content, source_name=meta.source_name, source_id=meta.source_id, clients=clients)
        entity_docs.update(result.entities)
        document.content = result.text
        for name in ("title", "section_title"):
            value = getattr(meta, name)
            if value:
                setattr(meta, name, apply(value))
        for name in ("sector", "project_type"):
            value = getattr(meta, name)
            if value:
                setattr(meta, name, _scrub_label(value, apply))
        meta.extra = _scrub_extra(meta.extra, apply)
    except Exception as exc:  # noqa: BLE001 - Presidio caído, modelo ausente…
        raise IngestionError("pii_failure", f"la seudonimización falló: {type(exc).__name__}") from exc
    masked = 0
    speaker = meta.extra.get("speaker")
    if isinstance(speaker, str):
        match = _TAGGED.match(document.content)
        replacement = match["speaker"].strip() if match else None
        if replacement and _fully_replaced(speaker, replacement):
            meta.extra["speaker"] = replacement
        else:  # El detector no reconoció el nombre del hablante: se enmascara por rol, nunca se deja.
            role = str(meta.extra.get("role") or "participante")
            if match and replacement:
                document.content = role + document.content[match.end("speaker") :]
            document.content = document.content.replace(speaker, role)
            meta.extra["speaker"] = role
            masked = 1
    meta.pseudonymized = True
    return masked


# --------------------------------------------------------------------------- pipeline


@dataclass
class _Parsed:
    result: ParseResult
    parser_name: str
    parser_version: str
    files: int  # Ficheros que entregó el loader.
    parsed_files: int  # De ellos, los que dieron registros, unidades o datos de referencia.
    rejected: list[dict[str, str]]  # ``{ref, code}``: ``ref`` es un id opaco, nunca la ruta.
    duplicate_ids: int


def _parse(source: CatalogSource, loader: Loader, registry: ParserRegistry) -> _Parsed:
    parser = registry.for_format(source.format)
    if parser is None:
        raise IngestionError("no_parser", f"no hay parser para el formato {source.format}")
    merged = ParseResult()
    files = parsed_files = duplicate_ids = 0
    rejected: list[dict[str, str]] = []
    references: list[dict[str, Any]] = []
    owner: dict[str, str] = {}  # id de origen -> fichero que lo declaró primero
    try:
        for blob in loader.load(source):
            files += 1
            ref = opaque_id(source.name, blob.path)
            try:
                part = parser.parse(blob)
            except ParseError as exc:
                rejected.append({"ref": ref, "code": exc.code})
                continue
            rejected.extend({"ref": opaque_id(source.name, r.path), "code": r.code} for r in part.rejections)
            ids = {unit.original_id for unit in part.units}
            if any(owner.get(original_id, ref) != ref for original_id in ids):
                # Dos ficheros declaran el mismo id (p. ej. la cabecera ``# TR-…``): el segundo pisaría al primero.
                rejected.append({"ref": ref, "code": "duplicate_source_id"})
                duplicate_ids += 1
                continue
            owner.update(dict.fromkeys(ids, ref))
            if part.records or part.units or part.reference is not None:
                parsed_files += 1
            merged.records.extend(part.records)
            merged.units.extend(part.units)
            if part.reference is not None:
                references.append(part.reference)
    except LoaderError as exc:
        raise IngestionError(exc.code, str(exc)) from exc
    references = [card for card in references if card.get("rates")]  # Solo tarifas validadas por el parser.
    if references:
        cards = sorted(references, key=lambda r: r["valid_from"])
        newest = cards[-1]["valid_from"]
        # Solo la tarifa más reciente es vigente; las anteriores se conservan marcadas, con motivo.
        for card in cards:
            card["current"] = card["valid_from"] == newest
            if not card["current"]:
                card["excluded_reason"] = "expired_rate_card"
        merged.reference = {"current_valid_from": newest, "rate_cards": cards}
    return _Parsed(merged, parser.name, parser.version, files, parsed_files, rejected, duplicate_ids)


def _references(
    source: CatalogSource, catalog: DataCatalog, loader: Loader, registry: ParserRegistry, parsed: ParseResult,
    rejected: list[dict[str, str]],
) -> CorpusReferences:
    if source.name == BUDGETS_SOURCE:
        if rejected:  # Lo ilegible puede ser lo único que nombra a un cliente que otro registro cita en su texto.
            raise IngestionError("references_unavailable", "el histórico tiene ficheros o registros ilegibles")
        return CorpusReferences(client_directory(parsed.records))
    try:
        return load_references(catalog, source, loader, registry)
    except ReferencesUnavailable as exc:
        # Como con Presidio: sin saber qué clientes hay, el texto no se publica.
        raise IngestionError("references_unavailable", str(exc)) from exc


def _run(
    source: CatalogSource,
    catalog: DataCatalog,
    job_id: uuid.UUID,
    *,
    loader: Loader,
    registry: ParserRegistry,
    mapping_store: MappingStore,
    pseudonymizer: Pseudonymizer | None,
    write_dir: Path | None,
    quarantine_dir: Path | None,
    references: CorpusReferences | None,
) -> IngestionResult:
    settings = get_settings()
    outcome_parse = _parse(source, loader, registry)
    parsed, parser_name, parser_version, files, rejected = (
        outcome_parse.result, outcome_parse.parser_name, outcome_parse.parser_version, outcome_parse.files, outcome_parse.rejected,
    )
    if files and not outcome_parse.parsed_files:
        # Había entradas y ninguna se pudo leer: no se publica nada (ni siquiera una instantánea vacía).
        raise IngestionError("nothing_parsed", "ningún fichero de entrada se pudo interpretar")
    report: dict[str, Any] = {"source_name": source.name, "catalog_version": catalog.version, "files": files, "pseudonymized": False}
    report["duplicate_source_ids"] = outcome_parse.duplicate_ids
    quarantine_path: Path | None = None
    quarantined = discarded = 0
    items: list[BudgetRecord | ParsedUnit]
    unknown_fields: dict[str, list[str]] = {}
    risky: set[str] = set()

    if parsed.records:
        from app.ingestion.cleaning import clean_and_validate, write_quarantine

        outcome = clean_and_validate(parsed.records, source, dev=False)
        quarantine_path = write_quarantine(outcome, str(job_id), quarantine_dir or settings.INGESTION_QUARANTINE_DIR)
        quarantined, discarded = len(outcome.quarantined), len(outcome.discarded)
        items = list(outcome.valid)
        unknown_fields = outcome.unknown_fields
        risky = {entry["budget_id"] for entry in outcome.report.get("k_anonymity_risk", [])}
        report.update(parsed=len(parsed.records), valid=len(outcome.valid), cleaning=outcome.report)
    else:
        items = list(parsed.units)
        report["parsed"] = len(parsed.units)
    if references is None and source.sensitivity.contains_pii:
        references = _references(source, catalog, loader, registry, parsed, rejected)
    elif references is None and parsed.units and links(source):
        # Sin datos personales no hay nombres que quitar: si falta el histórico se publica sin enlazar y se dice.
        try:
            references = load_references(catalog, source, loader, registry)
        except ReferencesUnavailable:
            report["budget_links_unavailable"] = True
    references = references or CorpusReferences()
    drop_proposed_refs(parsed.units)
    if parsed.units and links(source):
        report["budget_links"] = link_units(parsed.units, references)
    report["client_directory"] = len(references.clients)
    quarantined += len(rejected)
    report.update(quarantined=quarantined, discarded=discarded, rejected_files=rejected)

    documents = to_documents(
        items, source, catalog_version=catalog.version, parser_name=parser_name, parser_version=parser_version,
        unknown_fields=unknown_fields, k_anonymity_risk_ids=risky,
    )
    entity_docs: Counter[str] = Counter()
    masked = 0
    if source.sensitivity.contains_pii and documents:
        pseudonymizer = pseudonymizer or Pseudonymizer(mapping_store)
        masked = sum(_pseudonymize(document, pseudonymizer, entity_docs, references.clients) for document in documents)
        report["pseudonymized"] = True
    report["pii_docs_by_entity_type"] = dict(sorted(entity_docs.items()))  # Documentos con cada tipo, no ocurrencias.
    report["speakers_masked_by_role"] = masked

    output_path: Path | None = None
    if documents or parsed.reference is None:
        # Cada ejecución es autoritativa sobre su fuente: sin documentos supervivientes se publica una instantánea vacía,
        # para que no sobreviva la anterior. Las fuentes de referencia (tarifas) no producen JSONL.
        output_path = (write_dir or default_documents_dir()) / f"{source.name}.jsonl"
        documents = write_documents(documents, output_path)
    if parsed.reference is not None:
        reference_path = (write_dir or default_documents_dir()).parent / "reference" / f"{source.name}.json"
        _atomic_write(reference_path, json.dumps(parsed.reference, ensure_ascii=False, indent=2))
        cards = parsed.reference["rate_cards"]
        report["reference"] = {
            "rate_cards": len(cards),
            "expired": sum(not c["current"] for c in cards),
            "current_valid_from": parsed.reference["current_valid_from"],
        }
    report["documents"] = len(documents)
    report = json.loads(json.dumps(report, default=str))  # JSONB: fechas y demás, a texto.
    counts = JobCounts(documents=len(documents), quarantined=quarantined, discarded=discarded)
    return IngestionResult(job_id, source.name, counts, report, documents, output_path, quarantine_path)


def demo_dir() -> Path:
    """Salida de las ejecuciones sin Postgres, fuera de la carpeta canónica."""
    return default_documents_dir().parent / "demo"


def _output_dirs(
    store: MappingStore, pseudonymizer: Pseudonymizer | None, write_dir: Path | None, quarantine_dir: Path | None,
    references: CorpusReferences | None,
) -> tuple[Path, Path | None]:
    canonical = default_documents_dir()
    if store.persistent:
        try:
            require_private_salt()
        except InsecureSaltError as exc:
            raise IngestionError("insecure_salt", str(exc)) from exc
        if pseudonymizer is not None and not pseudonymizer.uses(store):
            raise IngestionError("pseudonymizer_mismatch", "el seudonimizador usa otra tabla u otra sal")
        if references is not None:
            raise IngestionError("references_injected", "con tabla persistente las referencias se leen siempre del histórico")
        if write_dir is not None and write_dir.resolve() != canonical.resolve():
            raise IngestionError("non_canonical_dir", "con tabla persistente solo se publica en la carpeta que revisa el olvido")
        return canonical, quarantine_dir
    output = write_dir or demo_dir() / "documents"
    if output.resolve() == canonical.resolve():
        raise IngestionError("in_memory_canonical_dir", "una tabla en memoria no puede escribir en la carpeta canónica")
    return output, quarantine_dir or (None if write_dir else demo_dir() / "quarantine")


def run_ingestion(
    source_name: str,
    *,
    catalog: DataCatalog,
    loader: Loader,
    registry: ParserRegistry,
    jobs: JobsRepository,
    mapping_store: MappingStore,
    pseudonymizer: Pseudonymizer | None = None,
    write_dir: str | Path | None = None,
    quarantine_dir: str | Path | None = None,
    job_id: uuid.UUID | None = None,
    references: CorpusReferences | None = None,
) -> IngestionResult:
    """Ejecuta una ingesta. Con ``job_id`` retoma un job ya creado (la API); sin él crea uno (CLI).

    Con una tabla no persistente todo va a la carpeta de demo (``demo_dir``): el corpus canónico solo
    recibe documentos cuyas correspondencias sobreviven. Con una persistente se exige una sal propia.
    ``references`` (clientes y presupuestos conocidos) se lee del histórico del catálogo; solo
    se puede pasar con una tabla no persistente (tests).
    """
    try:
        source = check_source(catalog, source_name)
    except IngestionRejected as exc:
        if job_id is not None:
            jobs.mark_failed(job_id, exc.reason)
        raise
    if job_id is None:
        job_id = jobs.create(source_name).job_id
    jobs.mark_running(job_id)
    try:
        output_dir, quarantine = _output_dirs(
            mapping_store, pseudonymizer, Path(write_dir) if write_dir else None, Path(quarantine_dir) if quarantine_dir else None,
            references,
        )
        # Desde antes de registrar correspondencias hasta publicar: un olvido no puede colarse en medio.
        with corpus_lock(output_dir):
            result = _run(
                source, catalog, job_id, loader=loader, registry=registry, mapping_store=mapping_store,
                pseudonymizer=pseudonymizer, write_dir=output_dir, quarantine_dir=quarantine,
                references=references,
            )
    except Exception as exc:
        code = exc.code if isinstance(exc, IngestionError | LoaderError) else "internal_error"
        log.error("ingestion_failed", source_name=source_name, error_code=code, error_type=type(exc).__name__)
        jobs.mark_failed(job_id, code)
        raise
    jobs.mark_completed(job_id, result.counts, result.report)
    log.info("ingestion_completed", source_name=source_name, documents=result.counts.documents, quarantined=result.counts.quarantined)
    result.job_id = job_id
    return result
