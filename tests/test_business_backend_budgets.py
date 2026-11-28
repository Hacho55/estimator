"""Backend de negocio: presupuestos históricos crudos, proyectos derivados y cliente de ingesta."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from business_backend import db, ingestion_client
from business_backend.config import get_business_settings

SECRET = "k" * 40
INTERNAL = "i" * 40
INGESTION_TOKEN = "g" * 40
ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "budgets"
AUTH = {"Authorization": f"Bearer {INTERNAL}"}


def _env(monkeypatch, tmp_path, **extra) -> str:
    path = str(tmp_path / "business.db")
    monkeypatch.setenv("BUSINESS_DB_PATH", path)
    monkeypatch.setenv("AI_SERVICE_SECRET", SECRET)
    monkeypatch.setenv("BUSINESS_INTERNAL_TOKEN", INTERNAL)
    for key, value in extra.items():
        monkeypatch.setenv(key, value)
    get_business_settings.cache_clear()
    return path


@pytest.fixture
def db_path(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path)
    db.init_db(path)
    yield path
    get_business_settings.cache_clear()


@pytest.fixture
def backend(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, BUSINESS_BUDGETS_DIR=str(FIXTURES))
    from business_backend.main import app

    with TestClient(app) as client:
        yield client
    get_business_settings.cache_clear()


def _project_ids(path: str) -> set[str]:
    with db.connect(path) as conn:
        return {row["id"] for row in conn.execute("SELECT id FROM projects")}


def test_loading_is_idempotent_and_keeps_raw_defects(db_path) -> None:
    first = db.load_budget_documents(db_path, FIXTURES)
    second = db.load_budget_documents(db_path, FIXTURES)
    assert first == second == {"loaded": 6, "skipped": 0, "conflicts": 0}
    with db.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM budget_documents").fetchone()[0] == 6
        row = conn.execute("SELECT raw_json FROM budget_documents WHERE budget_id = 'BUDGET-2024-0002'").fetchone()
    assert row["raw_json"] == (FIXTURES / "BUDGET-2024-0002-v1.json").read_text(encoding="utf-8")
    assert json.loads(row["raw_json"])["total_amount"] == -500  # El defecto sigue ahí.


def test_loading_skips_unreadable_documents(db_path, tmp_path) -> None:
    source = tmp_path / "raw"
    source.mkdir()
    (source / "roto.json").write_text("{no es json", encoding="utf-8")
    (source / "sin_id.json").write_text('{"version": 1}', encoding="utf-8")
    assert db.load_budget_documents(db_path, source) == {"loaded": 0, "skipped": 2, "conflicts": 0}


def test_export_requires_the_service_token(backend) -> None:
    assert backend.get("/api/internal/budgets").status_code == 401
    assert backend.get("/api/internal/budgets", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 401


def test_export_paginates_and_returns_raw_documents(backend) -> None:
    page = backend.get("/api/internal/budgets", params={"limit": 4, "offset": 0}, headers=AUTH).json()
    assert page["total"] == 6 and len(page["documents"]) == 4 and page["next_offset"] == 4
    rest = backend.get("/api/internal/budgets", params={"limit": 4, "offset": 4}, headers=AUTH).json()
    assert len(rest["documents"]) == 2 and rest["next_offset"] is None
    keys = {(d["budget_id"], d["version"]) for d in page["documents"] + rest["documents"]}
    assert len(keys) == 6
    assert "margin_pct" in page["documents"][0]["document"]  # Export interno: crudo.
    future = backend.get("/api/internal/budgets", params={"since": "2999-01-01T00:00:00+00:00"}, headers=AUTH).json()
    assert future["total"] == 0 and future["documents"] == []


def test_import_is_disabled_by_default(backend) -> None:
    response = backend.post("/api/internal/budgets/import", json={"path": str(FIXTURES)}, headers=AUTH)
    assert response.status_code == 403


def test_import_rejects_paths_outside_the_corpus(monkeypatch, tmp_path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    _env(monkeypatch, tmp_path, BUSINESS_ALLOW_IMPORT="true", BUSINESS_CORPUS_ROOT=str(corpus))
    from business_backend.main import app

    with TestClient(app) as client:
        outside = client.post("/api/internal/budgets/import", json={"path": str(FIXTURES)}, headers=AUTH)
        assert outside.status_code == 400
        inside = corpus / "historical_budgets"
        shutil.copytree(FIXTURES, inside)
        done = client.post("/api/internal/budgets/import", json={"path": str(inside)}, headers=AUTH)
        assert done.status_code == 200 and done.json()["loaded"] == 6 and done.json()["synced"] == 2
        assert client.post("/api/internal/budgets/import", json={"path": str(inside)}).status_code == 401
    get_business_settings.cache_clear()


def test_sync_prefers_actual_and_skips_cancelled_in_progress_and_unreadable(db_path) -> None:
    db.load_budget_documents(db_path, FIXTURES)
    result = db.sync_projects_from_budgets(db_path)
    assert result == {"synced": 2, "skipped": 1}  # 0005 es ilegible: se salta y se cuenta.
    ids = _project_ids(db_path)
    assert {"BUDGET-2024-0001", "BUDGET-2024-0002"} <= ids
    assert not ids & {"BUDGET-2024-0003", "BUDGET-2024-0004", "BUDGET-2024-0005"}
    projects = {p["id"]: p for p in db.completed_projects(db_path)}
    actual = projects["BUDGET-2024-0001"]
    assert (actual["actual_hours"], actual["estimated_hours"], actual["duration_weeks"]) == (150, 100, 9)
    assert actual["materialized_risks"] == ["Migración lenta"]
    signed_only = projects["BUDGET-2024-0002"]
    assert signed_only["actual_hours"] == signed_only["estimated_hours"] == 100  # "7,5" días + 40 h.
    assert signed_only["team_size"] == 2 and signed_only["duration_weeks"] == 8


def test_sync_keeps_the_demo_projects_and_does_not_duplicate(db_path) -> None:
    demo = _project_ids(db_path)
    db.load_budget_documents(db_path, FIXTURES)
    db.sync_projects_from_budgets(db_path)
    db.sync_projects_from_budgets(db_path)
    ids = _project_ids(db_path)
    assert demo <= ids and len(ids) == len(demo) + 2


def test_startup_loads_and_syncs_when_the_dir_is_set(backend) -> None:
    projects = backend.post(
        "/api/internal/similar_projects",
        json={"technologies": ["React", "Node.js"], "scope_summary": "Plataforma de inventario con alertas"},
        headers=AUTH,
    ).json()["projects"]
    assert any(p["project_id"] == "BUDGET-2024-0001" for p in projects)
    assert all("client_name" not in p and "margin_pct" not in p for p in projects)


def _client_transport(status: int, body: dict | None = None, seen: list | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body or {"detail": "x"})

    return httpx.MockTransport(handler)


def test_client_triggers_a_run_and_reads_the_job(monkeypatch, tmp_path) -> None:
    _env(monkeypatch, tmp_path, ESTIMATOR_URL="http://estimador.test", ESTIMATOR_INGESTION_TOKEN=INGESTION_TOKEN)
    seen: list[httpx.Request] = []
    job = ingestion_client.trigger_ingestion("historical_budgets", transport=_client_transport(202, {"job_id": "j1"}, seen))
    assert job == {"job_id": "j1"}
    assert seen[0].headers["authorization"] == f"Bearer {INGESTION_TOKEN}"  # Token de servicio de la API de ingesta.
    assert str(seen[0].url) == "http://estimador.test/api/v2/ingestion/runs" and seen[0].method == "POST"
    status = ingestion_client.job_status("j1", transport=_client_transport(200, {"status": "done"}, seen))
    assert status == {"status": "done"} and seen[1].url.path == "/api/v2/ingestion/jobs/j1"
    get_business_settings.cache_clear()


def test_client_reports_a_rejected_service_token(monkeypatch, tmp_path) -> None:
    _env(monkeypatch, tmp_path)
    for status in (401, 503):
        with pytest.raises(ingestion_client.IngestionServiceError, match="ESTIMATOR_INGESTION_TOKEN"):
            ingestion_client.trigger_ingestion("x", transport=_client_transport(status))


def test_client_maps_errors(monkeypatch, tmp_path) -> None:
    _env(monkeypatch, tmp_path)
    with pytest.raises(ingestion_client.UnknownSource):
        ingestion_client.trigger_ingestion("nada", transport=_client_transport(404))
    with pytest.raises(ingestion_client.NotIncluded):
        ingestion_client.trigger_ingestion("excluida", transport=_client_transport(400))
    with pytest.raises(ingestion_client.JobNotFound):
        ingestion_client.job_status("zzz", transport=_client_transport(404))
    with pytest.raises(ingestion_client.IngestionServiceError) as error:
        ingestion_client.trigger_ingestion("x", transport=_client_transport(500))
    assert type(error.value) is ingestion_client.IngestionServiceError
    get_business_settings.cache_clear()
