"""``scripts/tune_pgvector.py`` de punta a punta contra Postgres, en ``estimador_bench_test`` y con el embedder falso (gratis).

No toca la base de desarrollo ni la ``*_test`` de los demás tests: escribe solo en su base de pruebas, que crea si falta.
"""

from __future__ import annotations

import csv
import json

import numpy as np
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError

from app.config import get_settings, sync_database_url
from scripts import tune_pgvector as tune
from scripts.pgvector_bench import database as db
from scripts.pgvector_bench import experiments as ex
from scripts.pgvector_bench.experiments import ALL

pytestmark = pytest.mark.postgres


def test_a_small_run_records_every_experiment(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(db, "read_real", lambda *_: pytest.fail("no debía leer la base de la app"))
    code = tune.main([
        "--synthetic", "300", "--embedder", "fake", "--queries", "holdout:8+synthetic:3", "--seed", "3", "--warmup", "0", "--runs", "2",
        "--repeat", "2",
        "--ef-search", "10,40,80", "--bench-db", "estimador_bench_test", "--output-dir", str(tmp_path / "runs"),
        "--cache-dir", str(tmp_path / "cache"), "--server-profile", "test",
    ])
    assert code == 0
    (folder,) = (tmp_path / "runs").iterdir()
    results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert list(results["experiments"]) == list(ALL)
    assert results["embedder"] == "fake" and "NO sirven" in results["warning"] and "NO sirven" in (folder / "report.md").read_text()
    assert results["environment"]["database"] == "estimador_bench_test"
    assert results["corpus"]["chunks"] == 292 and results["corpus"]["held_out"] == 8 and results["queries"]["count"] == 11
    assert all((folder / f"{name}.csv").is_file() for name in ALL)

    e7 = {(row["operator"], row["forced_index"]): row for row in results["experiments"]["E7"]["rows"]}
    assert e7[("<=>", True)]["plan_node"] == "Index Scan" and e7[("<=>", True)]["idx_scan_delta"] == 1
    assert e7[("<->", True)]["plan_node"] == "Seq Scan" and e7[("<->", True)]["idx_scan_delta"] == 0
    assert e7[("<->", False)]["plan_node"] == "Seq Scan"

    e3 = results["experiments"]["E3"]
    assert [row["ef_search"] for row in e3["rows"]] == [10, 40, 80]
    assert sum(row["recommendation"].startswith("★") for row in e3["rows"]) == 1
    assert all(row["builds"] == 2 and len(row["per_build"]) == 2 and row["recall@5_worst"] <= row["recall@5_mean"] for row in e3["rows"])
    assert len(e3["index"]["builds"]) == 2 and e3["builds_per_config"] == 2
    assert results["experiments"]["E5"]["builds_per_config"] == 1 and results["experiments"]["E7"]["builds_per_config"] == 1
    assert "recall@5_worst" in (folder / "report.md").read_text()
    e4 = results["experiments"]["E4"]
    assert [row["plan_index"] for row in e4["rows"]] == ["bench_e4_vector", "bench_e4_halfvec"]
    assert e4["halfvec_size_ratio"] < 1
    with (folder / "E3.csv").open(encoding="utf-8") as handle:
        assert len(list(csv.DictReader(handle))) == 3

    # Solo E3, sobre halfvec m=8, reutilizando el corpus ya cargado: nada se recarga y el recall sale por familia.
    code = tune.main([
        "--synthetic", "300", "--embedder", "fake", "--queries", "holdout:8+synthetic:3", "--seed", "3", "--warmup", "0", "--runs", "1",
        "--repeat", "2", "--ef-search", "10,40", "--experiments", "E3", "--index-type", "halfvec", "--m", "8", "--ef-construction", "64",
        "--reuse-corpus", "--bench-db", "estimador_bench_test", "--output-dir", str(tmp_path / "e3"), "--cache-dir", str(tmp_path / "cache"),
    ])
    assert code == 0
    (folder,) = (tmp_path / "e3").iterdir()
    again = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert again["measurement"]["corpus_reused"] is True and again["corpus"]["chunks"] == 292
    assert again["measurement"]["e3_index"] == {"kind": "halfvec", "m": 8, "ef_construction": 64}
    e3 = again["experiments"]["E3"]
    assert e3["index"]["kind"] == "halfvec" and e3["families"] == {"holdout": 8, "synthetic": 3}
    assert all(row["plan_index"] == "bench_e3_hnsw" and "r5_synthetic_worst" in row for row in e3["rows"])
    assert "r5_holdout_mean" in (folder / "report.md").read_text()

    engine = db.bench_engine(db.bench_url("estimador_bench_test"))
    try:
        with engine.connect() as conn:  # Cada experimento quita sus índices.
            assert conn.execute(text("SELECT count(*) FROM pg_indexes WHERE tablename = 'chunks' AND indexdef ILIKE '%hnsw%'")).scalar_one() == 0
    finally:
        engine.dispose()


BENCH = "estimador_bench_test"
SMALL = ["--synthetic", "60", "--embedder", "fake", "--queries", "holdout:3", "--warmup", "0", "--runs", "1", "--experiments", "E7",
         "--bench-db", BENCH]
REAL_PREFIX = "bench-real-test:"


def _bench_engine():
    url = db.bench_url(BENCH)
    db.ensure_database(url)
    return db.bench_engine(url)


def _real_in_bench() -> dict[str, int]:
    engine = _bench_engine()
    try:
        return db.real_rows(engine)
    finally:
        engine.dispose()


@pytest.fixture
def app_db_with_real_chunks():
    """Dos documentos y 20 chunks con vector en la base de la app de los tests (``*_test``), como un histórico ingerido."""
    engine = create_engine(sync_database_url(get_settings().DATABASE_URL))
    index = {"model": "openrouter/openai/text-embedding-3-small", "dimensions": 1536, "strategies": {"project": "whole-v1"}}
    rng = np.random.default_rng(11)
    try:
        with engine.begin() as conn:
            assert conn.execute(text("SELECT current_database()")).scalar_one().endswith("_test")
            assert conn.execute(text("SELECT count(*) FROM chunks")).scalar_one() == 0, "la BBDD de test debe llegar sin chunks"
            for number in (1, 2):
                document_id = conn.execute(text(
                    "INSERT INTO documents (source_path, document_type, metadata) VALUES (:p, 'historical_budget', '{}') RETURNING id"
                ), {"p": f"{REAL_PREFIX}{number}"}).scalar_one()
                for position in range(10):
                    vector = rng.standard_normal(1536).astype(np.float32)
                    conn.execute(text(
                        "INSERT INTO chunks (document_id, chunk_type, content, embedding, metadata) "
                        "VALUES (:d, 'project', :c, CAST(:e AS vector), CAST(:m AS jsonb))"
                    ), {"d": document_id, "c": f"real {number}.{position}", "e": str(vector.tolist()), "m": json.dumps({"index": index})})
        yield
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM documents WHERE source_path LIKE :p"), {"p": REAL_PREFIX + "%"})
        engine.dispose()


def test_a_real_run_purges_its_copy_and_reuse_reloads_it(tmp_path, app_db_with_real_chunks) -> None:
    argv = ["--real", "--queries", "holdout:3", "--experiments", "E7", "--warmup", "0", "--runs", "1", "--bench-db", BENCH,
            "--cache-dir", str(tmp_path / "cache"), "--server-profile", "sin validar"]
    assert tune.main([*argv, "--output-dir", str(tmp_path / "a")]) == 0
    (folder,) = (tmp_path / "a").iterdir()
    first = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert first["corpus"]["real"] == 17 and first["measurement"]["corpus_reused"] is False
    assert first["real_copy_purged"] is True and first["real_copy_purge"] == {"documents": 2, "chunks": 17}
    assert first["server_profile"] == {"label": "sin validar", "validated": False}
    assert _real_in_bench() == {"documents": 0, "chunks": 0}

    # El manifiesto coincide: no recarga lo sintético (aquí no hay), pero la copia real se vuelve a cargar y a borrar.
    assert tune.main([*argv, "--reuse-corpus", "--output-dir", str(tmp_path / "b")]) == 0
    (folder,) = (tmp_path / "b").iterdir()
    again = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert again["measurement"]["corpus_reused"] is True and again["corpus"]["real"] == 17 and again["real_copy_purged"] is True
    assert _real_in_bench() == {"documents": 0, "chunks": 0}


def test_purge_real_removes_a_leftover_copy_and_keeps_the_synthetic_rows(tmp_path, capsys) -> None:
    assert tune.main([*SMALL, "--output-dir", str(tmp_path / "runs"), "--cache-dir", str(tmp_path / "cache")]) == 0
    engine = _bench_engine()
    try:
        with engine.begin() as conn:  # Lo que dejaría una corrida que murió sin llegar a su finally.
            document_id = conn.execute(text(
                "INSERT INTO documents (source_path, document_type, metadata) VALUES ('historical_budgets:x', 'historical_budget', '{}') "
                "RETURNING id"
            )).scalar_one()
            conn.execute(text("INSERT INTO chunks (document_id, chunk_type, content) VALUES (:d, 'project', 'real')"), {"d": document_id})
        synthetic = db.signature(engine)["synthetic"]
        assert db.real_rows(engine) == {"documents": 1, "chunks": 1}
        assert tune.main(["--purge-real", "--bench-db", BENCH]) == 0
        assert db.real_rows(engine) == {"documents": 0, "chunks": 0} and db.signature(engine)["synthetic"] == synthetic == 57
    finally:
        engine.dispose()
    assert "antes 1 documentos / 1 chunks" in capsys.readouterr().out


def test_a_second_concurrent_run_fails_fast(tmp_path, capsys) -> None:
    engine = _bench_engine()
    try:
        with db.run_lock(engine):
            code = tune.main([*SMALL, "--output-dir", str(tmp_path / "runs"), "--cache-dir", str(tmp_path / "cache")])
    finally:
        engine.dispose()
    assert code == 2 and "otra corrida" in capsys.readouterr().err and not (tmp_path / "runs").exists()


def test_a_failed_experiment_makes_the_run_exit_non_zero(tmp_path, monkeypatch) -> None:
    def broken(_bench):
        raise DBAPIError("CREATE INDEX …", {}, RuntimeError("se acabó la memoria compartida"))

    monkeypatch.setattr(ex, "e7_operator", broken)
    assert tune.main([*SMALL, "--output-dir", str(tmp_path / "runs"), "--cache-dir", str(tmp_path / "cache")]) == 1
    (folder,) = (tmp_path / "runs").iterdir()
    results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert results["failed_experiments"] == ["E7"] and "memoria compartida" in results["experiments"]["E7"]["error"]


def test_a_known_profile_that_does_not_match_the_server_is_refused(tmp_path, capsys) -> None:
    # El servidor de los tests puede ser el del compose (perfil del directo) o el servicio de la CI (valores por defecto):
    # se pide la etiqueta que NO coincide con lo que dice SHOW.
    with db.source_engine(db.source_url()).connect() as conn:
        shared_buffers = conn.execute(text("SHOW shared_buffers")).scalar_one()
    wrong = "defaults" if shared_buffers != db.SERVER_PROFILES["defaults"]["shared_buffers"] else "directo"
    code = tune.main([*SMALL, "--server-profile", wrong, "--output-dir", str(tmp_path / "runs"), "--cache-dir", str(tmp_path)])
    assert code == 2 and f"--server-profile {wrong}" in capsys.readouterr().err


def test_read_real_reads_documents_and_chunks_in_one_read_only_snapshot() -> None:
    engine = db.source_engine(db.source_url())  # La base de la app de los tests: solo se lee.
    statements: list[str] = []
    transactions: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, statement, *_: statements.append(statement))
    event.listen(engine, "begin", lambda _c: transactions.append("begin"))
    event.listen(engine, "commit", lambda _c: transactions.append("commit"))
    try:
        db.read_real(engine)
    finally:
        engine.dispose()
    start = statements.index(db.READ_SNAPSHOT)
    assert "FROM documents" in statements[start + 1] and "FROM chunks" in statements[start + 2] and len(statements) == start + 3
    assert transactions == ["begin", "commit"]  # Una sola transacción para las dos lecturas.
