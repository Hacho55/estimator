"""Contrato de los repositorios de persistencia, contra las implementaciones en memoria.

Los mismos contratos corren contra Postgres en `tests/test_persistence_postgres.py`.
"""

from __future__ import annotations

import uuid

from app.persistence.repositories import InMemoryJobsRepository, InMemoryMappingStore, JobCounts, JobsRepository, MappingStore

SRC_A = {"source_name": "presupuestos", "source_id": "a-1"}
SRC_B = {"source_name": "actas", "source_id": "b-9"}


def check_job_lifecycle(repo: JobsRepository) -> None:
    job = repo.create("presupuestos")
    assert job.status == "pending" and job.finished_at is None and job.documents_count == 0
    assert repo.get(job.job_id) == job
    assert repo.mark_running(job.job_id).status == "running"
    done = repo.mark_completed(job.job_id, JobCounts(documents=5, quarantined=2, discarded=1), {"ok": True})
    assert (done.status, done.documents_count, done.quarantined_count, done.discarded_count) == ("completed", 5, 2, 1)
    assert done.report == {"ok": True} and done.finished_at is not None
    assert repo.get(uuid.uuid4()) is None


def check_job_failure(repo: JobsRepository) -> None:
    job = repo.create("x")
    failed = repo.mark_failed(job.job_id, "source_unreachable")
    assert failed.status == "failed" and failed.error_code == "source_unreachable" and failed.finished_at is not None


def check_get_or_create_idempotent_and_accumulates(store: MappingStore) -> None:
    calls = []

    def make(attempt: int) -> str:
        calls.append(1)
        return f"Persona {len(calls)}"

    first = store.get_or_create("PERSON", "h" * 64, make, SRC_A)
    again = store.get_or_create("PERSON", "h" * 64, make, SRC_A)
    other = store.get_or_create("PERSON", "h" * 64, make, SRC_B)
    assert first.id == again.id == other.id
    assert first.pseudonym == again.pseudonym == other.pseudonym == "Persona 1"
    assert again.sources == (SRC_A,)
    assert other.sources == (SRC_A, SRC_B)
    assert store.get("PERSON", "h" * 64) == other
    assert store.get("EMAIL", "h" * 64) is None


def check_find_and_delete(store: MappingStore) -> None:
    a = store.get_or_create("PERSON", "a" * 64, lambda attempt: "P1", SRC_A)
    b = store.get_or_create("EMAIL", "a" * 64, lambda attempt: "e1@example.com", SRC_A)
    c = store.get_or_create("PERSON", "c" * 64, lambda attempt: "P2", SRC_B)
    assert {r.id for r in store.find_by_hmacs(["a" * 64])} == {a.id, b.id}
    assert store.find_by_hmacs([]) == []
    assert store.delete([a.id, b.id, 99999]) == 2
    assert store.find_by_hmacs(["a" * 64]) == []
    assert store.get("PERSON", "c" * 64) == c
    assert store.delete([]) == 0


def check_log_forget(store: MappingStore) -> None:
    store.log_forget(subject_hmac="f" * 64, mappings_deleted=2, documents_affected=["d1"], operator="dpo")


def check_pseudonym_collision_takes_the_next_candidate(store: MappingStore) -> None:
    """Dos HMAC distintos con el mismo candidato: el segundo recibe el del intento siguiente."""
    seen: list[int] = []

    def colliding(attempt: int) -> str:
        seen.append(attempt)
        return f"Marta Gil {attempt}" if attempt else "Marta Gil"

    first = store.get_or_create("PERSON", "1" * 64, colliding, SRC_A)
    second = store.get_or_create("PERSON", "2" * 64, colliding, SRC_B)
    assert first.pseudonym == "Marta Gil" and second.pseudonym == "Marta Gil 1" and 1 in seen
    # Otro tipo de entidad puede repetir el texto: la regla es por (tipo, seudónimo).
    assert store.get_or_create("EMAIL", "3" * 64, lambda attempt: "Marta Gil", SRC_A).pseudonym == "Marta Gil"
    # Y el mismo HMAC conserva su seudónimo aunque el candidato cambie.
    assert store.get_or_create("PERSON", "2" * 64, lambda attempt: "otro", SRC_A).pseudonym == "Marta Gil 1"


def check_forget_deletes_and_audits_together(store: MappingStore) -> None:
    a = store.get_or_create("PERSON", "a" * 64, lambda attempt: "P1", SRC_A)
    assert store.forget([a.id, 99999], subject_hmac="f" * 64, documents_affected=["d1"], operator="dpo") == 1
    assert store.get("PERSON", "a" * 64) is None


def test_job_lifecycle() -> None:
    check_job_lifecycle(InMemoryJobsRepository())


def test_job_failure_records_code() -> None:
    check_job_failure(InMemoryJobsRepository())


def test_get_or_create_is_idempotent_and_accumulates_sources() -> None:
    check_get_or_create_idempotent_and_accumulates(InMemoryMappingStore())


def test_find_by_hmacs_and_delete() -> None:
    check_find_and_delete(InMemoryMappingStore())


def test_log_forget_is_recorded() -> None:
    store = InMemoryMappingStore()
    check_log_forget(store)
    assert store.forget_log[0]["operator"] == "dpo"


def test_in_memory_pseudonym_collision_takes_the_next_candidate() -> None:
    check_pseudonym_collision_takes_the_next_candidate(InMemoryMappingStore())


def test_in_memory_forget_deletes_and_audits_together() -> None:
    store = InMemoryMappingStore()
    check_forget_deletes_and_audits_together(store)
    assert store.forget_log == [{"subject_hmac": "f" * 64, "mappings_deleted": 1, "documents_affected": ["d1"], "operator": "dpo"}]
