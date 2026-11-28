"""Los mismos contratos que `test_persistence.py`, contra Postgres tras `alembic upgrade head`."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.persistence.database import get_engine
from app.persistence.repositories import SqlJobsRepository, SqlMappingStore
from tests import test_persistence as contract
from tests.conftest import truncate_test_tables

pytestmark = pytest.mark.postgres


@pytest.fixture()
def session():
    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Postgres no disponible: {exc}")
    with Session(engine, expire_on_commit=False) as s:
        try:
            truncate_test_tables(s)
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            pytest.skip(f"Faltan las migraciones (alembic upgrade head): {exc}")
        yield s
        s.rollback()
        truncate_test_tables(s)


def test_sql_job_lifecycle(session) -> None:
    contract.check_job_lifecycle(SqlJobsRepository(session))


def test_sql_job_failure(session) -> None:
    contract.check_job_failure(SqlJobsRepository(session))


def test_sql_get_or_create_is_idempotent_and_accumulates_sources(session) -> None:
    contract.check_get_or_create_idempotent_and_accumulates(SqlMappingStore(session))


def test_sql_find_by_hmacs_and_delete(session) -> None:
    contract.check_find_and_delete(SqlMappingStore(session))


def test_sql_log_forget_is_recorded(session) -> None:
    contract.check_log_forget(SqlMappingStore(session))
    row = session.execute(text("SELECT operator, mappings_deleted FROM forget_audit_log")).one()
    assert tuple(row) == ("dpo", 2)


def test_sql_get_or_create_is_concurrency_safe(session) -> None:
    """Dos sesiones distintas con el mismo valor acaban con una sola fila."""
    with Session(get_engine(), expire_on_commit=False) as other:
        a = SqlMappingStore(session).get_or_create("PERSON", "z" * 64, lambda attempt: "P-a", contract.SRC_A)
        b = SqlMappingStore(other).get_or_create("PERSON", "z" * 64, lambda attempt: "P-b", contract.SRC_B)
    assert a.id == b.id and b.pseudonym == "P-a" and len(b.sources) == 2


def test_sql_pseudonym_collision_takes_the_next_candidate(session) -> None:
    contract.check_pseudonym_collision_takes_the_next_candidate(SqlMappingStore(session))


def test_sql_unique_constraint_rejects_duplicate_pseudonyms(session) -> None:
    from sqlalchemy.exc import IntegrityError

    insert = text("INSERT INTO pseudonym_mappings (entity_type, value_hmac, pseudonym) VALUES ('PERSON', :h, 'Dup')")
    session.execute(insert, {"h": "1" * 64})
    with pytest.raises(IntegrityError):
        session.execute(insert, {"h": "2" * 64})
    session.rollback()


def test_sql_forget_deletes_and_audits_in_one_transaction(session) -> None:
    store = SqlMappingStore(session)
    contract.check_forget_deletes_and_audits_together(store)
    row = session.execute(text("SELECT operator, mappings_deleted FROM forget_audit_log")).one()
    assert tuple(row) == ("dpo", 1)
