"""Backend de negocio tras la revisión externa: clave de versión, división por cero, enlaces, orden y ``since``."""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from business_backend import budgets, db, rules
from business_backend.config import get_business_settings
from tests.test_business_backend_budgets import AUTH, FIXTURES, _env


@pytest.fixture
def db_path(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path)
    db.init_db(path)
    yield path
    get_business_settings.cache_clear()


def _write(folder, name, **fields):
    doc = {"budget_id": "BUDGET-2024-0100", "version": 1, "authority": "signed", "status": "completed", **fields}
    (folder / name).write_text(json.dumps(doc), encoding="utf-8")


def _rows(path):
    with db.connect(path) as conn:
        return [tuple(r) for r in conn.execute("SELECT budget_id, version, authority FROM budget_documents ORDER BY budget_id, version")]


# --------------------------------------------------------------------------- 8: clave (budget_id, version)


def test_same_budget_version_with_another_authority_is_rejected(db_path, tmp_path) -> None:
    folder = tmp_path / "raw"
    folder.mkdir()
    _write(folder, "a.json", authority="signed")
    assert db.load_budget_documents(db_path, folder)["loaded"] == 1
    _write(folder, "a.json", authority="actual")  # Mismo (budget_id, version), otra autoridad.
    result = db.load_budget_documents(db_path, folder)
    assert result == {"loaded": 0, "skipped": 0, "conflicts": 1}
    assert _rows(db_path) == [("BUDGET-2024-0100", 1, "signed")]
    _write(folder, "a.json", authority="Signed")  # Misma autoridad (otra capitalización): es un upsert.
    assert db.load_budget_documents(db_path, folder)["loaded"] == 1


def test_a_second_version_with_another_authority_coexists(db_path, tmp_path) -> None:
    folder = tmp_path / "raw"
    folder.mkdir()
    _write(folder, "a.json", authority="signed", version=1)
    _write(folder, "b.json", authority="actual", version=2)
    assert db.load_budget_documents(db_path, folder)["loaded"] == 2


# --------------------------------------------------------------------------- 9: división por cero


def test_public_metrics_has_no_deviation_without_a_usable_estimate() -> None:
    base = {"id": "p", "title": "t", "technologies": [], "team_size": 1, "actual_hours": 100, "duration_weeks": 3, "materialized_risks": []}
    for estimated in (0, -5, None):
        assert rules.public_metrics({**base, "estimated_hours": estimated}, 0.5)["deviation_pct"] is None
    assert rules.public_metrics({**base, "estimated_hours": 80}, 0.5)["deviation_pct"] == 25.0


def test_sync_skips_rows_without_usable_estimated_hours(db_path, tmp_path) -> None:
    folder = tmp_path / "raw"
    folder.mkdir()
    task = {"name": "x", "role": "backend", "quantity": 10, "unit": "hours"}
    base = {"title": "Proyecto", "summary": "s", "duration_weeks": 4, "phases": [{"name": "f", "tasks": [task]}], "technologies": []}
    _write(folder, "s.json", authority="signed", version=1, **{**base, "phases": [{"name": "f", "tasks": [{**task, "quantity": 0}]}]})
    _write(folder, "a.json", authority="actual", version=2, estimated_hours=0, **base)
    db.load_budget_documents(db_path, folder)
    assert budgets.project_row("B", {**base, "estimated_hours": 0}, {**base, "phases": [{"name": "f", "tasks": [{**task, "quantity": 0}]}]}) is None
    assert db.sync_projects_from_budgets(db_path) == {"synced": 0, "skipped": 1}


# --------------------------------------------------------------------------- 10: enlaces simbólicos


def test_symlinks_and_files_outside_the_root_are_not_read(db_path, tmp_path) -> None:
    secret = tmp_path / "fuera"
    secret.mkdir()
    _write(secret, "secreto.json", budget_id="BUDGET-2024-0999")
    folder = tmp_path / "corpus" / "raw"
    folder.mkdir(parents=True)
    _write(folder, "ok.json")
    os.symlink(secret / "secreto.json", folder / "enlace.json")
    os.symlink(folder / "ok.json", folder / "enlace_interno.json")  # Tampoco: se saltan todos los enlaces.
    result = db.load_budget_documents(db_path, folder, allowed_root=tmp_path / "corpus")
    assert result["loaded"] == 1 and _rows(db_path) == [("BUDGET-2024-0100", 1, "signed")]
    assert db.load_budget_documents(db_path, folder, allowed_root=tmp_path / "otra_raiz")["loaded"] == 0


def test_a_symlinked_single_file_source_is_not_read(db_path, tmp_path) -> None:
    _write(tmp_path, "real.json")
    os.symlink(tmp_path / "real.json", tmp_path / "link.json")
    assert db.load_budget_documents(db_path, tmp_path / "link.json")["loaded"] == 0


# --------------------------------------------------------------------------- 15 y 24: paginación y ``since``


@pytest.fixture
def backend(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, BUSINESS_BUDGETS_DIR=str(FIXTURES))
    from business_backend.main import app

    with TestClient(app) as client:
        yield client, str(tmp_path / "business.db")
    get_business_settings.cache_clear()


def test_export_order_is_budget_id_then_version_not_load_time(backend) -> None:
    client, path = backend
    with db.connect(path) as conn:  # Los tiempos de carga van al revés del orden de clave.
        for number, (budget_id, version) in enumerate(conn.execute("SELECT budget_id, version FROM budget_documents").fetchall()):
            conn.execute(
                "UPDATE budget_documents SET loaded_at = ? WHERE budget_id = ? AND version = ?",
                (f"2025-01-01T00:00:{59 - number:02d}+00:00", budget_id, version),
            )
    keys = []
    for offset in range(0, 6, 2):
        page = client.get("/api/internal/budgets", params={"limit": 2, "offset": offset}, headers=AUTH).json()
        keys += [(d["budget_id"], d["version"]) for d in page["documents"]]
    assert keys == sorted(keys) and len(set(keys)) == 6
    # Recargar un documento cambia su ``loaded_at`` pero no su posición.
    db.load_budget_documents(path, FIXTURES)
    again = client.get("/api/internal/budgets", params={"limit": 6}, headers=AUTH).json()["documents"]
    assert [(d["budget_id"], d["version"]) for d in again] == keys


def test_since_must_be_an_aware_iso_datetime(backend) -> None:
    client, _ = backend
    for bad in ("ayer", "2025-01-01T00:00:00", "2025-01-01", "", "2025-13-01T00:00:00Z"):
        assert client.get("/api/internal/budgets", params={"since": bad}, headers=AUTH).status_code == 400, bad
    assert client.get("/api/internal/budgets", params={"since": "2025-01-01T00:00:00Z"}, headers=AUTH).status_code == 200


def test_since_compares_normalized_utc_instants(backend) -> None:
    client, path = backend
    with db.connect(path) as conn:
        conn.execute("UPDATE budget_documents SET loaded_at = '2025-01-01T10:00:00+00:00'")
        conn.execute("UPDATE budget_documents SET loaded_at = '2025-01-01T12:30:00.250000+02:00' WHERE budget_id = 'BUDGET-2024-0002'")

    def total(since: str) -> int:
        return client.get("/api/internal/budgets", params={"since": since}, headers=AUTH).json()["total"]

    assert total("2025-01-01T11:00:00+02:00") == 6  # 09:00Z: entra todo.
    assert total("2025-01-01T10:00:00Z") == 6
    # 0002 se cargó a las 10:30:00.25Z. Como texto, '12:30…+02:00' sería posterior a '11:00…Z'; como instante, no.
    assert total("2025-01-01T10:15:00Z") == 1
    assert total("2025-01-01T12:30:00.5+02:00") == 0
