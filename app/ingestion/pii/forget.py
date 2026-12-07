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
import re
import tempfile
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

import structlog

from app.config import get_settings
from app.ingestion.locking import corpus_lock, file_lock
from app.ingestion.pii.hashing import canonical_value, legacy_value_hmac, legacy_variants, value_hmac
from app.ingestion.pii.pseudonymizer import PHONE_ES_RE, Pseudonymizer
from app.persistence.repositories import MappingRow, MappingStore
from app.privacy import detector
from app.rag.embedding.cache import FILE_NAME, VectorCache, cache_dir

log = structlog.get_logger(__name__)


@dataclass
class ForgetReport:
    operator: str
    dry_run: bool
    subject_hmacs: list[str] = field(default_factory=list)
    mappings_deleted: int = 0
    sources: list[dict[str, str]] = field(default_factory=list)
    documents_removed: list[str] = field(default_factory=list)
    vector_documents_removed: int = 0  # De ``documents`` (almacén vectorial); con ``dry_run``, los que se borrarían.
    vector_chunks_removed: int = 0  # Sus ``chunks``, en cascada.
    vectors_removed: int = 0  # De la caché de embeddings: dato derivado de los originales afectados.
    vector_tables_vacuumed: bool = False  # ¿Se pasó ``VACUUM (ANALYZE)`` a ``chunks`` y ``documents`` tras borrar filas?
    missing_sources: list[str] = field(default_factory=list)  # Fuentes afectadas sin instantánea en las rutas revisadas.


def _entity_types(name: str) -> list[str]:
    types = ["PERSON"]
    if "@" in name and detector.EMAIL_RE.fullmatch(name.strip()):
        types.append("EMAIL")
    if re.fullmatch(r"(?:\d{8}|[xyz]\d{7})[a-z]", canonical_value("DNI", name)):
        types.append("DNI")
    if PHONE_ES_RE.fullmatch(name.strip()) or re.fullmatch(r"[+\d\s().-]{9,}", name.strip()):
        types.append("PHONE")
    return types


def _jsonl_files(path: Path) -> list[Path]:
    files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
    return list(dict.fromkeys(file.resolve() for file in files))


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
    Se busca por subcadena a propósito: puede borrar de más una página de la misma fuente (se recupera reingiriendo),
    pero no deja atrás un seudónimo pegado a otra palabra.
    """
    for file in _jsonl_files(path):
        if not file.exists():
            continue
        # En la vista previa basta leer: los escritores publican con reemplazo atómico y no hace falta crear un ``.lock``.
        with nullcontext() if dry_run else file_lock(file):
            # Instantánea única; solo ``\n`` separa registros (U+2028 es texto válido dentro de una cadena).
            lines = [line for line in file.read_text(encoding="utf-8").split("\n") if line.strip()]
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


def _vector_caches(copies: list[Path]) -> list[VectorCache]:
    """La del corpus canónico, las de sus copias y cualquier otra al lado (evaluación): todas derivan de los mismos originales."""
    canonical = cache_dir(Path(get_settings().INGESTION_DOCUMENTS_DIR).resolve())
    derived = [cache_dir(path.parent if path.is_file() else path) for path in copies]
    beside = [path.parent for folder in (canonical, *derived) for path in sorted(folder.parent.glob(f"*/{FILE_NAME}"))]
    return [VectorCache(folder) for folder in dict.fromkeys([canonical, *derived, *beside])]


def _covered_sources(folder: Path) -> set[str]:
    """Fuentes con instantánea en la carpeta canónica: cada ``<fuente>.jsonl`` que publica la ingesta, aunque esté vacío.

    Cuenta la entrada tal cual (sin resolver): un enlace con otro nombre no acredita nada, y un extracto con documentos
    de una fuente no prueba que se haya revisado su instantánea completa.
    """
    if not folder.is_dir():
        return set()
    return {entry.stem for entry in folder.glob("*.jsonl") if entry.is_file() and not entry.is_symlink()}


def forget_subject(
    names: list[str], *, store: MappingStore, documents_dir: str | Path | list[str | Path] | None = None, skip_documents: bool = False,
    operator: str, dry_run: bool = False, salt: str | None = None, pseudonymizer: Pseudonymizer | None = None,
    missing_ok: Iterable[str] = (),
) -> ForgetReport:
    """Olvida a un sujeto a partir de las variantes de su nombre (o su email, DNI, teléfono).

    Con tabla persistente se revisa siempre ``INGESTION_DOCUMENTS_DIR`` y ``documents_dir`` solo añade copias que purgar;
    en memoria (demo y tests) ``documents_dir`` es la ruta principal. Un olvido real persistente se rechaza
    (``ForgetError``) sin tocar nada si falta la carpeta o la instantánea ``<fuente>.jsonl`` de alguna fuente afectada:
    borrar la correspondencia dejaría documentos que ya nadie podría localizar. Excepciones explícitas: ``skip_documents=True``
    y ``missing_ok`` (fuentes que se sabe que no tienen instantánea, p. ej. una ingesta que nunca llegó a publicar).

    Todo ocurre bajo ``corpus_lock`` (el de ficheros que toma la ingesta) y, en un olvido real persistente, bajo el
    bloqueo exclusivo de Postgres (``store.exclusive_corpus_lock``), tomado antes de leer nada: espera a las ingestas
    vectoriales en curso y las que llegan después ya ven el JSONL purgado. Orden (reintentable): 1) borrar de
    ``documents``/``chunks`` los originales afectados (y confirmar); 2) cachés de vectores y reescritura de los
    documentos; 3) por sujeto, borrar las correspondencias y auditar en una sola transacción. Si el proceso cae
    entre 1 y 3, repetir el comando termina el trabajo: las correspondencias siguen ahí y el borrado es idempotente.
    No se informa éxito antes de terminar todo. Si se borraron filas vectoriales, al final y fuera de los bloqueos,
    ``VACUUM (ANALYZE)`` de ``chunks`` y ``documents`` (``vector_tables_vacuumed``); si falla, queda en ``False`` y lo hará el autovacuum.
    """
    canonical = Path(get_settings().INGESTION_DOCUMENTS_DIR).resolve()
    if documents_dir is None:
        given: list[Path] = []
    else:
        given = [Path(p) for p in (documents_dir if isinstance(documents_dir, list) else [documents_dir])]
    # Rutas físicas: purgar un enlace dejaría el original. Con tabla persistente la principal es siempre la canónica:
    # cualquier otra ruta es una copia más que purgar, nunca su sustituta.
    resolved = [p.resolve() for p in given]
    primary = canonical if store.persistent or not resolved else resolved[0]
    copies = [p for p in dict.fromkeys(resolved) if p != primary]
    # Antes de leer correspondencias o documentos: así espera a las ingestas vectoriales en curso (solo un olvido real).
    exclusive = store.exclusive_corpus_lock() if store.persistent and not dry_run else nullcontext()
    with exclusive:
        report = _forget_documents(
            names, store=store, skip_documents=skip_documents, operator=operator,
            dry_run=dry_run, salt=salt, pseudonymizer=pseudonymizer, missing_ok=missing_ok, canonical=canonical, primary=primary, copies=copies,
        )
    # Fuera de los bloqueos: las filas borradas quedan como tuplas muertas hasta el VACUUM, y no debe frenar a las ingestas.
    if store.persistent and not dry_run and report.vector_documents_removed:
        try:
            report.vector_tables_vacuumed = store.vacuum_vector_tables()
        except Exception as exc:  # noqa: BLE001 - el olvido ya terminó; el autovacuum de Postgres lo hará más tarde
            log.warning("vector_vacuum_failed", error=type(exc).__name__)
    return report


def _forget_documents(
    names: list[str], *, store: MappingStore, skip_documents: bool, operator: str, dry_run: bool,
    salt: str | None, pseudonymizer: Pseudonymizer | None, missing_ok: Iterable[str], canonical: Path, primary: Path, copies: list[Path],
) -> ForgetReport:
    if skip_documents:  # Sin leer documentos, pero sin colarse entre el registro y la publicación de una ingesta.
        held = corpus_lock(canonical) if store.persistent and canonical.parent.is_dir() and not dry_run else nullcontext()
        with held:
            return _forget_locked(names, store=store, primary=None, copies=[], operator=operator, dry_run=dry_run,
                                  salt=salt, pseudonymizer=pseudonymizer, missing_ok=set(missing_ok), check_coverage=False)
    # El dry-run no bloquea ni crea nada: es una vista previa y puede ir por detrás de una ingesta en curso.
    lock = nullcontext() if dry_run else corpus_lock(canonical, *(p.parent if p.is_file() else p for p in [primary, *copies]))
    with lock:
        if not dry_run:  # Dentro del bloqueo: una primera ingesta en curso aún no ha creado la carpeta.
            for path in [primary, *copies]:
                if not path.exists():
                    raise ForgetError("documents_dir_missing", f"no existe la carpeta de documentos ({path}); usa --no-documents si es a propósito")
        return _forget_locked(
            names, store=store, primary=primary, copies=[p for p in copies if p.exists()], operator=operator,
            dry_run=dry_run, salt=salt, pseudonymizer=pseudonymizer, missing_ok=set(missing_ok), check_coverage=store.persistent,
        )


def _forget_locked(
    names: list[str], *, store: MappingStore, primary: Path | None, copies: list[Path], operator: str, dry_run: bool,
    salt: str | None, pseudonymizer: Pseudonymizer | None, missing_ok: set[str], check_coverage: bool,
) -> ForgetReport:
    report = ForgetReport(operator=operator, dry_run=dry_run)
    subjects: list[_Subject] = []
    seen_ids: set[int] = set()
    for name in names:
        types = _entity_types(name)
        hmacs = [value_hmac(t, name, salt=salt) for t in types]
        hmacs += [legacy_value_hmac(t, v, salt=salt) for t in types for v in legacy_variants(t, name)]
        rows: list[MappingRow] = [r for r in store.find_by_hmacs(hmacs) if r.id not in seen_ids]
        seen_ids.update(r.id for r in rows)
        sources = [dict(s) for r in rows for s in r.sources]
        for s in sources:
            if s not in report.sources:
                report.sources.append(s)
        subjects.append(_Subject(hmacs, rows, {s["source_id"] for s in sources}, [r.pseudonym for r in rows]))

    # Solo con tabla persistente: en memoria (demo) las correspondencias mueren con el proceso y no hay corpus que cubrir.
    if check_coverage and primary is not None and report.sources:
        affected = {s["source_name"] for s in report.sources}
        report.missing_sources = sorted(affected - _covered_sources(primary) - missing_ok)  # Una copia no acredita la canónica.
        if report.missing_sources and not dry_run:
            raise ForgetError(
                "documents_not_covered",
                f"faltan las instantáneas de {', '.join(report.missing_sources)}; no se ha borrado nada "
                "(--missing-ok <fuente> si esa fuente no tiene documentos)",
            )
    affected_ids = {s["source_id"] for s in report.sources}
    # El SQL primero y confirmado, con la marca de pendiente: si el proceso cae después, nadie reindexa estos originales y el
    # reintento (las correspondencias siguen ahí) termina. La marca cae con la correspondencia, que es lo último que se borra.
    pending = [(source["source_id"], row.id) for subject in subjects for row in subject.rows for source in row.sources]
    report.vector_documents_removed, report.vector_chunks_removed = store.forget_vector_sources(
        affected_ids, dry_run=dry_run, pending=pending,
    )
    if store.persistent:
        # Antes que los documentos: si el proceso cae después, el reintento aún sabe a qué originales afecta.
        report.vectors_removed = sum(cache.forget_sources(affected_ids, dry_run=dry_run) for cache in _vector_caches(copies))
    affected_subjects = [s for s in subjects if s.rows]
    if affected_subjects:
        for path in [primary, *copies] if primary is not None and primary.exists() else copies:
            _purge_documents(path, affected_subjects, dry_run=dry_run)
    if store.persistent and not dry_run:
        # Y después: quien leyó los documentos entre medias vio ya la revisión nueva y guardaría vectores de lo olvidado.
        report.vectors_removed += sum(cache.forget_sources(affected_ids) for cache in _vector_caches(copies))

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
