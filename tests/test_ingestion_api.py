"""API de ingesta: 202 + job en segundo plano, doble puerta y cliente del backend de negocio."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.ingestion.loaders import FilesystemLoader, LoaderError
from app.ingestion.orchestrator import run_ingestion
from app.ingestion.parsers import default_registry
from app.ingestion.pii import Pseudonymizer
from app.main import app
from app.persistence.repositories import InMemoryJobsRepository, InMemoryMappingStore
from app.routers import ingestion as router
from business_backend import ingestion_client
from tests.conftest import truncate_test_tables
from tests.ingestion_helpers import build_small_corpus, fake_analyzer, known_person_names, real_catalog, seeded_phones


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    return build_small_corpus(tmp_path_factory.mktemp("corpus_api"))


TOKEN = "k" * 40


@pytest.fixture
def api(corpus, tmp_path, monkeypatch):
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", TOKEN)
    get_settings.cache_clear()
    jobs, store = InMemoryJobsRepository(), InMemoryMappingStore()
    catalog = real_catalog()

    def runner(job_id, source_name):
        try:
            run_ingestion(
                source_name, catalog=catalog, loader=FilesystemLoader(corpus), registry=default_registry(), jobs=jobs, mapping_store=store,
                pseudonymizer=Pseudonymizer(store, analyzer=fake_analyzer(known_person_names(corpus), seeded_phones(corpus))),
                write_dir=tmp_path / "documents", quarantine_dir=tmp_path / "quarantine", job_id=job_id,
            )
        except Exception:  # noqa: BLE001 - como la tarea real: el fallo queda en el job
            pass

    app.dependency_overrides[router.get_catalog_dependency] = lambda: catalog
    app.dependency_overrides[router.get_jobs_repository] = lambda: jobs
    app.dependency_overrides[router.get_job_runner] = lambda: runner
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, jobs
    app.dependency_overrides.clear()


def test_missing_or_wrong_token_is_401(api) -> None:
    client, _ = api
    for headers in ({"Authorization": ""}, {"Authorization": "Bearer " + "x" * 40}, {"Authorization": "Basic " + TOKEN}):
        response = client.post("/api/v2/ingestion/runs", json={"source_name": "historical_budgets"}, headers=headers)
        assert response.status_code == 401 and response.json() == {"error": "unauthorized"}
    assert client.get("/api/v2/ingestion/jobs/x", headers={"Authorization": ""}).status_code == 401


def test_unset_or_short_token_disables_the_api(api, monkeypatch) -> None:
    from app.config import get_settings

    client, _ = api
    for value in ("", "corto"):
        monkeypatch.setenv("INGESTION_SERVICE_TOKEN", value)
        get_settings.cache_clear()
        response = client.post("/api/v2/ingestion/runs", json={"source_name": "historical_budgets"})
        assert response.status_code == 503 and response.json() == {"error": "ingestion_disabled"}


def test_post_returns_202_and_the_job_completes(api) -> None:
    client, _ = api
    response = client.post("/api/v2/ingestion/runs", json={"source_name": "historical_budgets"})
    assert response.status_code == 202
    job = response.json()
    assert job["source_name"] == "historical_budgets" and job["status"] == "pending"
    done = client.get(f"/api/v2/ingestion/jobs/{job['job_id']}").json()  # Las tareas de fondo ya corrieron.
    assert done["status"] == "completed" and done["documents_count"] > 0 and done["finished_at"]
    assert done["quarantined_count"] >= 1 and done["error_code"] is None


def test_a_failing_run_leaves_a_failed_job(api, monkeypatch, tmp_path) -> None:
    client, _ = api
    def boom(self, source):
        raise LoaderError("location_missing", "x")

    monkeypatch.setattr(FilesystemLoader, "load", boom)
    job = client.post("/api/v2/ingestion/runs", json={"source_name": "meeting_transcripts"}).json()
    after = client.get(f"/api/v2/ingestion/jobs/{job['job_id']}").json()
    assert after["status"] == "failed" and after["error_code"] == "location_missing"


def test_unknown_source_is_404(api) -> None:
    client, _ = api
    response = client.post("/api/v2/ingestion/runs", json={"source_name": "no_existe"})
    assert response.status_code == 404 and response.json()["error"] == "unknown_source"


def test_review_and_exclude_sources_are_400_with_the_reason(api) -> None:
    client, _ = api
    for name, decision in (("signed_contracts_pdf", "review"), ("golden_dataset", "exclude")):
        response = client.post("/api/v2/ingestion/runs", json={"source_name": name})
        body = response.json()
        assert response.status_code == 400 and body["error"] == "source_not_included"
        assert body["decision"] == decision and body["decision_reason"]


def test_unknown_job_is_404(api) -> None:
    client, _ = api
    assert client.get("/api/v2/ingestion/jobs/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/api/v2/ingestion/jobs/no-es-un-uuid").json()["error"] == "job_not_found"


def test_empty_source_name_is_422(api) -> None:
    client, _ = api
    assert client.post("/api/v2/ingestion/runs", json={"source_name": ""}).status_code == 422


def test_operation_ids_are_the_agreed_ones() -> None:
    ids = {op["operationId"] for path in app.openapi()["paths"].values() for op in path.values() if path}
    assert {"start_ingestion_run", "get_ingestion_job"} <= ids


def test_business_backend_client_works_against_this_api(api, monkeypatch) -> None:
    from business_backend.config import get_business_settings

    monkeypatch.setenv("AI_SERVICE_SECRET", "s" * 40)
    monkeypatch.setenv("BUSINESS_INTERNAL_TOKEN", "t" * 40)
    monkeypatch.setenv("ESTIMATOR_INGESTION_TOKEN", TOKEN)
    get_business_settings.cache_clear()
    client, _ = api

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "application/json", "authorization": request.headers.get("authorization", "")}
        proxied = client.request(request.method, request.url.path, content=request.content, headers=headers)
        return httpx.Response(proxied.status_code, content=proxied.content, headers={"content-type": "application/json"})

    transport = httpx.MockTransport(handler)
    job = ingestion_client.trigger_ingestion("meeting_transcripts", transport=transport)
    assert ingestion_client.job_status(job["job_id"], transport=transport)["status"] == "completed"
    with pytest.raises(ingestion_client.UnknownSource):
        ingestion_client.trigger_ingestion("no_existe", transport=transport)
    with pytest.raises(ingestion_client.NotIncluded):
        ingestion_client.trigger_ingestion("golden_dataset", transport=transport)
    with pytest.raises(ingestion_client.JobNotFound):
        ingestion_client.job_status("00000000-0000-0000-0000-000000000000", transport=transport)


@pytest.mark.postgres
def test_api_flow_with_sql_repositories(corpus, tmp_path, monkeypatch) -> None:
    from sqlalchemy import text

    from app.persistence.database import get_engine, get_session_factory
    from app.persistence.repositories import SqlJobsRepository, SqlMappingStore

    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1 FROM ingestion_jobs LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Postgres o migraciones no disponibles: {exc}")
    catalog = real_catalog()
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "documents"))  # La persistente solo publica en la canónica.
    get_settings.cache_clear()

    def runner(job_id, source_name):  # Sesión propia, como en producción.
        with get_session_factory()() as session:
            store = SqlMappingStore(session)
            run_ingestion(
                source_name, catalog=catalog, loader=FilesystemLoader(corpus), registry=default_registry(),
                jobs=SqlJobsRepository(session), mapping_store=store,
                pseudonymizer=Pseudonymizer(store, analyzer=fake_analyzer(known_person_names(corpus), seeded_phones(corpus))),
                write_dir=tmp_path / "documents", quarantine_dir=tmp_path / "quarantine", job_id=job_id,
            )

    app.dependency_overrides[router.get_catalog_dependency] = lambda: catalog
    app.dependency_overrides[router.get_job_runner] = lambda: runner
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", TOKEN)
    get_settings.cache_clear()
    try:
        with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            job = client.post("/api/v2/ingestion/runs", json={"source_name": "meeting_transcripts"}).json()
            done = client.get(f"/api/v2/ingestion/jobs/{job['job_id']}").json()
        assert done["status"] == "completed" and done["documents_count"] > 0
    finally:
        app.dependency_overrides.clear()
        with get_session_factory()() as session:
            truncate_test_tables(session)


def test_worker_failure_during_setup_marks_the_job_worker_error(monkeypatch) -> None:
    """Un fallo antes de ``run_ingestion`` (catálogo roto) no deja el job en ``pending``."""
    jobs = InMemoryJobsRepository()
    row = jobs.create("meeting_transcripts")

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def rollback(self):
            self.rolled_back = True

    monkeypatch.setattr(router, "get_session_factory", lambda: FakeSession)
    monkeypatch.setattr(router, "SqlJobsRepository", lambda session: jobs)
    monkeypatch.setattr(router, "get_catalog", lambda: (_ for _ in ()).throw(RuntimeError("catálogo roto")))
    router.run_job_with_own_session(row.job_id, "meeting_transcripts")  # No propaga.
    after = jobs.get(row.job_id)
    assert after.status == "failed" and after.error_code == "worker_error"


def test_worker_error_does_not_overwrite_a_job_already_failed_by_the_pipeline(monkeypatch) -> None:
    jobs = InMemoryJobsRepository()
    row = jobs.create("meeting_transcripts")
    jobs.mark_failed(row.job_id, "location_missing")

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def rollback(self):
            pass

    monkeypatch.setattr(router, "get_session_factory", lambda: FakeSession)
    monkeypatch.setattr(router, "SqlJobsRepository", lambda session: jobs)
    router._mark_worker_error(row.job_id)
    assert jobs.get(row.job_id).error_code == "location_missing"
