"""Repositorios de jobs de ingesta y de la tabla de pseudónimos.

Dos implementaciones por contrato: en memoria (tests y modo sin BBDD) y SQL (Postgres).
Devuelven dataclasses inmutables, nunca objetos ORM.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from sqlalchemy import create_engine, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.persistence.models import PSEUDONYM_UNIQUE, ForgetAuditLog, IngestionJob, PseudonymMapping
from app.persistence.vector_store import CORPUS_LOCK_KEY

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class JobRow:
    job_id: uuid.UUID
    source_name: str
    status: str
    documents_count: int
    quarantined_count: int
    discarded_count: int
    error_code: str | None
    report: dict[str, Any] | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class MappingRow:
    id: int
    entity_type: str
    value_hmac: str
    pseudonym: str
    first_seen_at: datetime
    sources: tuple[dict[str, str], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class JobCounts:
    documents: int = 0
    quarantined: int = 0
    discarded: int = 0


class JobsRepository(Protocol):
    def create(self, source_name: str) -> JobRow: ...
    def get(self, job_id: uuid.UUID) -> JobRow | None: ...
    def mark_running(self, job_id: uuid.UUID) -> JobRow | None: ...
    def mark_completed(self, job_id: uuid.UUID, counts: JobCounts, report: dict[str, Any] | None) -> JobRow | None: ...
    def mark_failed(self, job_id: uuid.UUID, error_code: str) -> JobRow | None: ...


PseudonymFactory = Callable[[int], str]
"""Candidato de seudónimo para un intento (0, 1, 2…). La tabla pide el siguiente si el anterior ya lo usa otro valor."""

MAX_PSEUDONYM_ATTEMPTS = 1000


class MappingStore(Protocol):
    persistent: bool  # ¿Sobreviven las correspondencias al proceso? Si no, sus documentos no se podrían olvidar.

    def get(self, entity_type: str, value_hmac: str) -> MappingRow | None: ...
    def get_or_create(
        self, entity_type: str, value_hmac: str, pseudonym_for: PseudonymFactory, source: dict[str, str]
    ) -> MappingRow: ...
    def find_by_hmacs(self, hmacs: Iterable[str]) -> list[MappingRow]: ...
    def delete(self, ids: Iterable[int]) -> int: ...
    def log_forget(self, *, subject_hmac: str, mappings_deleted: int, documents_affected: list[Any], operator: str) -> None: ...
    def forget(self, ids: Iterable[int], *, subject_hmac: str, documents_affected: list[Any], operator: str) -> int:
        """Borra las correspondencias y escribe la auditoría de una vez (una transacción en SQL)."""
        ...
    def forget_vector_sources(self, source_ids: Iterable[str], *, dry_run: bool, pending: Iterable[tuple[str, int]] = ()) -> tuple[int, int]:
        """Borra los ``documents`` cuyo ``metadata->>'source_id'`` está entre los ids (los ``chunks`` caen en cascada).

        ``pending``: pares (original, correspondencia) que, en la misma transacción, quedan como olvido sin terminar; no se
        reindexan hasta que ``forget`` borre esa correspondencia.
        Devuelve ``(documentos, chunks)``; con ``dry_run`` cuenta sin borrar. Idempotente."""
        ...
    def exclusive_corpus_lock(self) -> AbstractContextManager[None]:
        """Bloqueo exclusivo del corpus (el mismo que toma compartido la ingesta vectorial): espera a las ingestas en curso."""
        ...
    def vacuum_vector_tables(self) -> bool:
        """``VACUUM (ANALYZE)`` de ``chunks`` y ``documents`` tras borrar filas: Postgres las guarda como tuplas muertas
        hasta el VACUUM. Fuera de toda transacción y de los bloqueos del olvido. Devuelve si se ejecutó."""
        ...


def _now() -> datetime:
    return datetime.now(UTC)


def _same_source(a: dict[str, str], b: dict[str, str]) -> bool:
    return a.get("source_name") == b.get("source_name") and a.get("source_id") == b.get("source_id")


# --------------------------------------------------------------------------- en memoria


class InMemoryJobsRepository:
    def __init__(self) -> None:
        self._jobs: dict[uuid.UUID, JobRow] = {}
        self._lock = threading.Lock()

    def create(self, source_name: str) -> JobRow:
        row = JobRow(uuid.uuid4(), source_name, "pending", 0, 0, 0, None, None, _now(), None)
        with self._lock:
            self._jobs[row.job_id] = row
        return row

    def get(self, job_id: uuid.UUID) -> JobRow | None:
        return self._jobs.get(job_id)

    def _change(self, job_id: uuid.UUID, **changes: Any) -> JobRow | None:
        with self._lock:
            row = self._jobs.get(job_id)
            if row is None:
                return None
            self._jobs[job_id] = row = replace(row, **changes)
            return row

    def mark_running(self, job_id: uuid.UUID) -> JobRow | None:
        return self._change(job_id, status="running")

    def mark_completed(self, job_id: uuid.UUID, counts: JobCounts, report: dict[str, Any] | None) -> JobRow | None:
        return self._change(
            job_id,
            status="completed",
            documents_count=counts.documents,
            quarantined_count=counts.quarantined,
            discarded_count=counts.discarded,
            report=report,
            finished_at=_now(),
        )

    def mark_failed(self, job_id: uuid.UUID, error_code: str) -> JobRow | None:
        return self._change(job_id, status="failed", error_code=error_code, finished_at=_now())


class InMemoryMappingStore:
    persistent = False

    def __init__(self) -> None:
        self._rows: dict[int, MappingRow] = {}
        self._next_id = 1
        self._lock = threading.Lock()
        self.forget_log: list[dict[str, Any]] = []

    def get(self, entity_type: str, value_hmac: str) -> MappingRow | None:
        return next((r for r in self._rows.values() if r.entity_type == entity_type and r.value_hmac == value_hmac), None)

    def get_or_create(
        self, entity_type: str, value_hmac: str, pseudonym_for: PseudonymFactory, source: dict[str, str]
    ) -> MappingRow:
        with self._lock:
            row = self.get(entity_type, value_hmac)
            if row is None:
                taken = {r.pseudonym for r in self._rows.values() if r.entity_type == entity_type}
                attempt = 0
                while (pseudonym := pseudonym_for(attempt)) in taken:  # Misma regla que la restricción única de SQL.
                    attempt += 1
                    if attempt >= MAX_PSEUDONYM_ATTEMPTS:
                        raise RuntimeError("no se encontró un seudónimo libre")
                row = MappingRow(self._next_id, entity_type, value_hmac, pseudonym, _now(), (dict(source),))
                self._next_id += 1
            elif not any(_same_source(s, source) for s in row.sources):
                row = replace(row, sources=(*row.sources, dict(source)))
            self._rows[row.id] = row
            return row

    def find_by_hmacs(self, hmacs: Iterable[str]) -> list[MappingRow]:
        wanted = set(hmacs)
        return sorted((r for r in self._rows.values() if r.value_hmac in wanted), key=lambda r: r.id)

    def delete(self, ids: Iterable[int]) -> int:
        with self._lock:
            return sum(self._rows.pop(i, None) is not None for i in set(ids))

    def log_forget(self, *, subject_hmac: str, mappings_deleted: int, documents_affected: list[Any], operator: str) -> None:
        self.forget_log.append(
            {
                "subject_hmac": subject_hmac,
                "mappings_deleted": mappings_deleted,
                "documents_affected": documents_affected,
                "operator": operator,
            }
        )

    def forget_vector_sources(self, source_ids: Iterable[str], *, dry_run: bool, pending: Iterable[tuple[str, int]] = ()) -> tuple[int, int]:
        return 0, 0  # Sin tablas vectoriales.

    def exclusive_corpus_lock(self) -> AbstractContextManager[None]:
        return nullcontext()

    def vacuum_vector_tables(self) -> bool:
        return False  # Sin tablas vectoriales.

    def forget(self, ids: Iterable[int], *, subject_hmac: str, documents_affected: list[Any], operator: str) -> int:
        with self._lock:
            deleted = sum(self._rows.pop(i, None) is not None for i in set(ids))
            self.log_forget(subject_hmac=subject_hmac, mappings_deleted=deleted, documents_affected=documents_affected, operator=operator)
            return deleted


# --------------------------------------------------------------------------- Postgres


def _job_row(m: IngestionJob) -> JobRow:
    return JobRow(
        m.job_id,
        m.source_name,
        m.status,
        m.documents_count,
        m.quarantined_count,
        m.discarded_count,
        m.error_code,
        m.report,
        m.started_at,
        m.finished_at,
    )


def _mapping_row(m: PseudonymMapping) -> MappingRow:
    return MappingRow(m.id, m.entity_type, m.value_hmac, m.pseudonym, m.first_seen_at, tuple(dict(s) for s in (m.sources or [])))


class SqlJobsRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def create(self, source_name: str) -> JobRow:
        job = IngestionJob(job_id=uuid.uuid4(), source_name=source_name, status="pending", started_at=_now())
        self._s.add(job)
        self._s.commit()
        return _job_row(job)

    def get(self, job_id: uuid.UUID) -> JobRow | None:
        self._s.expire_all()
        job = self._s.get(IngestionJob, job_id)
        return _job_row(job) if job else None

    def _change(self, job_id: uuid.UUID, **values: Any) -> JobRow | None:
        self._s.execute(update(IngestionJob).where(IngestionJob.job_id == job_id).values(**values))
        self._s.commit()
        return self.get(job_id)

    def mark_running(self, job_id: uuid.UUID) -> JobRow | None:
        return self._change(job_id, status="running")

    def mark_completed(self, job_id: uuid.UUID, counts: JobCounts, report: dict[str, Any] | None) -> JobRow | None:
        return self._change(
            job_id,
            status="completed",
            documents_count=counts.documents,
            quarantined_count=counts.quarantined,
            discarded_count=counts.discarded,
            report=report,
            finished_at=_now(),
        )

    def mark_failed(self, job_id: uuid.UUID, error_code: str) -> JobRow | None:
        return self._change(job_id, status="failed", error_code=error_code, finished_at=_now())


class SqlMappingStore:
    persistent = True

    def __init__(self, session: Session) -> None:
        self._s = session

    def _fetch(self, entity_type: str, value_hmac: str) -> PseudonymMapping | None:
        return self._s.execute(
            select(PseudonymMapping).where(PseudonymMapping.entity_type == entity_type, PseudonymMapping.value_hmac == value_hmac)
        ).scalar_one_or_none()

    def get(self, entity_type: str, value_hmac: str) -> MappingRow | None:
        self._s.expire_all()
        row = self._fetch(entity_type, value_hmac)
        return _mapping_row(row) if row else None

    def get_or_create(
        self, entity_type: str, value_hmac: str, pseudonym_for: PseudonymFactory, source: dict[str, str]
    ) -> MappingRow:
        # ON CONFLICT DO NOTHING + relectura: dos escritores concurrentes acaban con la misma fila.
        # Si el seudónimo ya lo usa otro valor del mismo tipo, la restricción única lo rechaza y se reintenta con el siguiente.
        for attempt in range(MAX_PSEUDONYM_ATTEMPTS):
            try:
                with self._s.begin_nested():
                    self._s.execute(
                        pg_insert(PseudonymMapping)
                        .values(entity_type=entity_type, value_hmac=value_hmac, pseudonym=pseudonym_for(attempt), sources=[dict(source)])
                        .on_conflict_do_nothing(constraint="uq_pseudonym_entity_hmac")
                    )
            except IntegrityError as exc:
                if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) != PSEUDONYM_UNIQUE:
                    raise
                continue
            break
        else:
            raise RuntimeError("no se encontró un seudónimo libre")
        self._s.flush()
        self._s.expire_all()
        row = self._s.execute(
            select(PseudonymMapping)
            .where(PseudonymMapping.entity_type == entity_type, PseudonymMapping.value_hmac == value_hmac)
            .with_for_update()
        ).scalar_one()
        if not any(_same_source(s, source) for s in row.sources or []):
            row.sources = [*(row.sources or []), dict(source)]
        self._s.commit()
        return _mapping_row(row)

    def find_by_hmacs(self, hmacs: Iterable[str]) -> list[MappingRow]:
        wanted = list(set(hmacs))
        if not wanted:
            return []
        self._s.expire_all()
        rows = self._s.execute(select(PseudonymMapping).where(PseudonymMapping.value_hmac.in_(wanted)).order_by(PseudonymMapping.id))
        return [_mapping_row(r) for r in rows.scalars()]

    def delete(self, ids: Iterable[int]) -> int:
        wanted = list(set(ids))
        if not wanted:
            return 0
        result = self._s.execute(delete(PseudonymMapping).where(PseudonymMapping.id.in_(wanted)))
        self._s.commit()
        return result.rowcount or 0

    def log_forget(self, *, subject_hmac: str, mappings_deleted: int, documents_affected: list[Any], operator: str) -> None:
        self._s.add(
            ForgetAuditLog(
                subject_hmac=subject_hmac,
                mappings_deleted=mappings_deleted,
                documents_affected=documents_affected,
                operator=operator,
            )
        )
        self._s.commit()

    def forget(self, ids: Iterable[int], *, subject_hmac: str, documents_affected: list[Any], operator: str) -> int:
        """Borrado y auditoría en una sola transacción: o quedan las dos cosas o ninguna."""
        wanted = list(set(ids))
        try:
            deleted = 0
            if wanted:
                deleted = self._s.execute(delete(PseudonymMapping).where(PseudonymMapping.id.in_(wanted))).rowcount or 0
            self._s.add(
                ForgetAuditLog(
                    subject_hmac=subject_hmac, mappings_deleted=deleted, documents_affected=documents_affected, operator=operator
                )
            )
            self._s.commit()
        except Exception:
            self._s.rollback()
            raise
        return deleted

    def forget_vector_sources(self, source_ids: Iterable[str], *, dry_run: bool, pending: Iterable[tuple[str, int]] = ()) -> tuple[int, int]:
        wanted = sorted(set(source_ids))
        if not wanted:
            return 0, 0
        try:
            where = "metadata->>'source_id' = ANY(:ids)"
            documents = self._s.execute(text(f"SELECT count(*) FROM documents WHERE {where}"), {"ids": wanted}).scalar_one()
            chunks = self._s.execute(
                text(f"SELECT count(*) FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE {where})"), {"ids": wanted}
            ).scalar_one()
            if not dry_run:
                self._s.execute(text(f"DELETE FROM documents WHERE {where}"), {"ids": wanted})  # Los chunks caen por ON DELETE CASCADE.
                for source_id, mapping_id in sorted(set(pending)):
                    self._s.execute(
                        text("INSERT INTO vector_forget_pending (source_id, mapping_id) VALUES (:s, :m) ON CONFLICT DO NOTHING"),
                        {"s": source_id, "m": mapping_id},
                    )
            self._s.commit()
        except Exception:
            self._s.rollback()
            raise
        return int(documents), int(chunks)

    @contextmanager
    def exclusive_corpus_lock(self) -> Iterator[None]:
        """Bloqueo de sesión en una conexión física propia, fuera del pool: espera a las ingestas (compartido).

        Cerrar la conexión libera el bloqueo aunque el ``unlock`` falle, y nunca vuelve al pool con él tomado."""
        engine = create_engine(self._s.get_bind().engine.url, poolclass=NullPool, hide_parameters=True)
        conn = engine.connect()
        try:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": CORPUS_LOCK_KEY})
            conn.commit()  # Cierra la transacción; el bloqueo de sesión sigue en la conexión.
            yield
        finally:
            try:
                conn.rollback()
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": CORPUS_LOCK_KEY})
                conn.commit()
            except Exception:  # noqa: BLE001
                log.warning("corpus_unlock_failed")  # Cerrar la conexión lo libera igualmente.
            finally:
                conn.close()
                engine.dispose()

    def vacuum_vector_tables(self) -> bool:
        """``True`` solo si Postgres pasó el VACUUM a las dos tablas: sin ser su dueño, lo salta con un aviso
        («skipping … only table or database owner can vacuum it») y no da error, así que se escuchan los avisos."""
        # VACUUM no puede ir en una transacción: conexión en autocommit (vuelve al pool con su nivel de aislamiento original).
        with self._s.get_bind().engine.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            raw = conn.connection.driver_connection
            notices: list[str] = []

            def collect(diagnostic: Any) -> None:
                notices.append(diagnostic.message_primary or "")

            raw.add_notice_handler(collect)
            try:
                conn.execute(text("VACUUM (ANALYZE) chunks"))
                conn.execute(text("VACUUM (ANALYZE) documents"))
            finally:
                raw.remove_notice_handler(collect)
        skipped = [notice for notice in notices if "skipping" in notice.lower()]
        if skipped:
            log.warning("vector_vacuum_skipped", notices=skipped)
            return False
        return True
