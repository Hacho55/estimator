"""Derecho al olvido: borra correspondencias y documentos de un sujeto y deja auditoría sin datos personales.

Pasos: HMAC de cada variante del nombre → ``find_by_hmacs`` → fuentes afectadas → quitar de un
volcado JSONL los documentos de esas fuentes que contienen el seudónimo → ``delete`` →
``log_forget``. El informe nunca contiene el original.

Límite: el seudónimo sale del HMAC, así que tras olvidar, un proceso nuevo con la misma sal
volvería a derivar el mismo. Pasar ``pseudonymizer`` lo retira en el proceso en curso; para
garantizarlo entre procesos hace falta una lista de seudónimos retirados en la tabla (o rotar la sal).

Olvidar **todo** (emergencia): rotar ``PSEUDONYM_HASH_SALT`` y reingestar. Los HMAC antiguos
dejan de coincidir con cualquier valor, pero también se rompe la consistencia: el mismo
original recibirá otro seudónimo y la tabla vieja debe vaciarse.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import structlog

from app.config import get_settings
from app.ingestion.locking import file_lock
from app.ingestion.pii.hashing import value_hmac
from app.ingestion.pii.pseudonymizer import PHONE_ES_RE, Pseudonymizer
from app.persistence.repositories import MappingRow, MappingStore
from app.services import guardrails

log = structlog.get_logger(__name__)


@dataclass
class ForgetReport:
    operator: str
    dry_run: bool
    subject_hmacs: list[str] = field(default_factory=list)
    mappings_deleted: int = 0
    sources: list[dict[str, str]] = field(default_factory=list)
    documents_removed: list[str] = field(default_factory=list)


def _entity_types(name: str) -> list[str]:
    types = ["PERSON"]
    if "@" in name and guardrails.EMAIL_RE.fullmatch(name.strip()):
        types.append("EMAIL")
    if guardrails.DNI_RE.fullmatch(name.strip()) or guardrails.NIE_RE.fullmatch(name.strip()):
        types.append("DNI")
    if PHONE_ES_RE.fullmatch(name.strip()):
        types.append("PHONE")
    return types


def _jsonl_files(path: Path) -> list[Path]:
    return sorted(path.glob("*.jsonl")) if path.is_dir() else [path]


@dataclass
class _Subject:
    """Un nombre a olvidar: sus HMAC, sus filas, las fuentes y los seudónimos que hay que buscar en los documentos."""

    hmacs: list[str]
    rows: list[MappingRow]
    source_ids: set[str]
    pseudonyms: list[str]
    documents: list[str] = field(default_factory=list)


class ForgetError(Exception):
    """El olvido no puede garantizarse (p. ej. no hay carpeta de documentos)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _purge_documents(path: Path, subjects: list[_Subject], *, dry_run: bool) -> None:
    """Quita los documentos afectados. Cada fichero se lee, se decide y se reescribe bajo un único bloqueo.

    Afecta a un sujeto un documento cuya fuente (``source_id``) está entre las registradas **y** que contiene
    su seudónimo en cualquier parte del documento serializado (contenido, título, ``extra``…), no solo en ``content``.
    """
    for file in _jsonl_files(path):
        if not file.exists():
            continue
        with file_lock(file):
            lines = [line for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]  # Instantánea única.
            kept: list[str] = []
            for line in lines:
                doc = json.loads(line)
                serialized = json.dumps(doc, ensure_ascii=False)
                source_id = (doc.get("metadata") or {}).get("source_id")
                hit = [s for s in subjects if source_id in s.source_ids and any(p in serialized for p in s.pseudonyms)]
                for subject in hit:
                    subject.documents.append(str(doc.get("id")))
                if not hit:
                    kept.append(line)
            if not dry_run and len(kept) != len(lines):
                fd, tmp = tempfile.mkstemp(dir=file.parent, suffix=".tmp")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        handle.write("".join(f"{line}\n" for line in kept))
                    os.replace(tmp, file)
                except BaseException:
                    Path(tmp).unlink(missing_ok=True)
                    raise


def forget_subject(
    names: list[str], *, store: MappingStore, documents_dir: str | Path | None = None, skip_documents: bool = False,
    operator: str, dry_run: bool = False, salt: str | None = None, pseudonymizer: Pseudonymizer | None = None,
) -> ForgetReport:
    """Olvida a un sujeto a partir de las variantes de su nombre (o su email, DNI, teléfono).

    ``documents_dir`` por defecto es ``INGESTION_DOCUMENTS_DIR``. Sin esa carpeta un olvido real se rechaza
    (``ForgetError``) salvo ``skip_documents=True`` explícito: olvidar solo la tabla dejaría los seudónimos en el corpus.

    Orden (reintentable): 1) reescribir los documentos, bajo bloqueo; 2) por sujeto, borrar las correspondencias y
    auditar en una sola transacción. Si el proceso cae entre 1 y 2, repetir el comando termina el trabajo: las
    correspondencias siguen ahí, los documentos ya no y el borrado es idempotente.
    """
    report = ForgetReport(operator=operator, dry_run=dry_run)
    directory: Path | None = None
    if not skip_documents:
        directory = Path(documents_dir) if documents_dir is not None else Path(get_settings().INGESTION_DOCUMENTS_DIR)
        if not directory.exists():
            if not dry_run:
                raise ForgetError("documents_dir_missing", f"no existe la carpeta de documentos ({directory}); usa --no-documents si es a propósito")
            directory = None

    subjects: list[_Subject] = []
    seen_ids: set[int] = set()
    for name in names:
        hmacs = [value_hmac(t, name, salt=salt) for t in _entity_types(name)]
        rows: list[MappingRow] = [r for r in store.find_by_hmacs(hmacs) if r.id not in seen_ids]
        seen_ids.update(r.id for r in rows)
        sources = [dict(s) for r in rows for s in r.sources]
        for s in sources:
            if s not in report.sources:
                report.sources.append(s)
        subjects.append(_Subject(hmacs, rows, {s["source_id"] for s in sources}, [r.pseudonym for r in rows]))

    if directory is not None and any(s.rows for s in subjects):
        _purge_documents(directory, [s for s in subjects if s.rows], dry_run=dry_run)

    for subject in subjects:
        removed = subject.documents
        report.documents_removed.extend(d for d in removed if d not in report.documents_removed)
        report.subject_hmacs.append(subject.hmacs[0])
        if dry_run:
            report.mappings_deleted += len(subject.rows)
            continue
        deleted = store.forget(
            (r.id for r in subject.rows), subject_hmac=subject.hmacs[0], documents_affected=removed, operator=operator
        )
        if pseudonymizer is not None:  # Si reaparece en este proceso, recibe un seudónimo distinto.
            for r in subject.rows:
                pseudonymizer.retire(r.entity_type, [r.pseudonym])
        report.mappings_deleted += deleted
        log.info("forget_done", subject_hmac=subject.hmacs[0], mappings_deleted=deleted, documents_removed=len(removed), operator=operator)
    return report
