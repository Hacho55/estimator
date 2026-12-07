"""La configuración del índice sale de una prueba registrada (ADR 0013, ``docs/tuning-pgvector.md``).

Si alguien cambia ``HNSW_EF_SEARCH``, los parámetros de la migración 0005 o el tipo de índice sin volver a medir con
``scripts/tune_pgvector.py`` y actualizar ``DECISION_RUN``, estos tests fallan.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.config import DEFAULT_HNSW_EF_SEARCH
from scripts.pgvector_bench.metrics import recommendation_labels, recommended_ef

ROOT = Path(__file__).resolve().parents[1]
# La corrida que decide: 101.214 chunks con embeddings reales, perfil del directo, halfvec m=16 ef_construction=200, 3 construcciones.
DECISION_RUN = ROOT / "experiments" / "pgvector" / "20261206T175351Z" / "results.json"
MIGRATION = ROOT / "alembic" / "versions" / "0005_chunks_hnsw_halfvec.py"


def _run() -> dict:
    return json.loads(DECISION_RUN.read_text(encoding="utf-8"))


def _e3() -> dict:
    return _run()["experiments"]["E3"]


def test_the_decision_run_used_real_embeddings_at_the_expected_scale():
    run = _run()
    assert run["embedder"].startswith("openai:")
    assert run["corpus"]["chunks"] >= 100_000 and run["corpus"]["real"] > 0
    assert _e3()["families"] == {"examples": 10, "synthetic": 20}


def test_the_configured_ef_search_is_the_one_the_recorded_run_recommends():
    e3 = _e3()
    assert e3["recommended_ef_search"] == DEFAULT_HNSW_EF_SEARCH
    assert e3["reaches_0_99"] is True
    chosen = next(row for row in e3["rows"] if row["ef_search"] == DEFAULT_HNSW_EF_SEARCH)
    assert chosen["recall@5_worst"] >= 0.99


def test_the_recorded_recommendation_follows_the_rule_of_the_live_session():
    rows = _e3()["rows"]
    labels = recommendation_labels([(row["ef_search"], row["recall@5_worst"]) for row in rows])
    assert recommended_ef(labels) == DEFAULT_HNSW_EF_SEARCH


def test_the_migrated_index_is_the_measured_configuration():
    index = _e3()["index"]
    source = MIGRATION.read_text(encoding="utf-8")
    assert index["kind"] == "halfvec" and "halfvec_cosine_ops" in source
    params = re.search(r"WITH \(m = (\d+), ef_construction = (\d+)\)", source)
    assert params is not None
    assert (int(params.group(1)), int(params.group(2))) == (index["m"], index["ef_construction"])
