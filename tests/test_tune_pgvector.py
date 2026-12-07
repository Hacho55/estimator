"""``scripts/tune_pgvector.py`` sin BBDD ni red: métricas, regla del ★, embedders, tope de gasto, nombre de la base y planes."""

from __future__ import annotations

import random

import numpy as np
import pytest
from sqlalchemy.dialects import postgresql

from app.persistence.vector_store import ranking_statement
from scripts import tune_pgvector as tune
from scripts.pgvector_bench import database as db
from scripts.pgvector_bench.metrics import overlap_at_k, parse_plan, percentile, recall_at_k, recommendation_labels, recommended_ef
from scripts.pgvector_bench.texts import FakeEmbedder, PaidEmbedder, SpendRefused, synthetic_texts

# --- Recall y percentiles ---------------------------------------------------------------------------------------------


def test_recall_counts_the_top_k_against_the_exact_truth() -> None:
    truth = [(i, i / 100) for i in range(1, 21)]
    assert recall_at_k([1, 2, 3, 4, 5], truth, 5) == 1.0
    assert recall_at_k([1, 2, 3, 4, 99], truth, 5) == 0.8
    assert recall_at_k([5, 4, 3, 2, 1], truth, 5) == 1.0  # El orden dentro del top-k no cuenta.
    assert recall_at_k([1, 2, 3, 4, 5, 6, 7, 8, 9, 30], truth, 10) == 0.9
    assert recall_at_k([1, 2, 3, 4, 5, 6], truth, 5) == 1.0  # Solo mira los k primeros devueltos.


def test_a_tie_with_the_kth_neighbour_is_not_a_miss() -> None:
    truth = [(1, 0.1), (2, 0.2), (3, 0.3), (4, 0.4), (5, 0.5), (6, 0.5), (7, 0.6)]
    assert recall_at_k([1, 2, 3, 4, 6], truth, 5) == 1.0
    assert recall_at_k([1, 2, 3, 4, 7], truth, 5) == 0.8


def test_recall_refuses_a_short_truth_or_a_bad_k() -> None:
    with pytest.raises(ValueError):
        recall_at_k([1], [(1, 0.0)], 5)
    with pytest.raises(ValueError):
        recall_at_k([1], [(1, 0.0)], 0)


def test_overlap_between_two_indexes() -> None:
    assert overlap_at_k([1, 2, 3, 4, 5], [5, 4, 3, 2, 1], 5) == 1.0
    assert overlap_at_k([1, 2, 3, 4, 5], [1, 2, 3, 9, 8], 5) == 0.6


def test_percentiles_interpolate_like_numpy() -> None:
    rng = random.Random(7)
    samples = [rng.uniform(0.5, 30) for _ in range(53)]
    for q in (0, 50, 95, 99, 100):
        assert percentile(samples, q) == pytest.approx(float(np.percentile(samples, q)))
    assert percentile([4.0], 99) == 4.0
    with pytest.raises(ValueError):
        percentile([], 50)


# --- Regla del ★ (la del directo) ---------------------------------------------------------------------------------------


def test_the_star_goes_to_the_smallest_ef_past_the_recall_knee() -> None:
    labels = recommendation_labels([(10, 0.80), (20, 0.90), (40, 0.96), (80, 0.99), (120, 1.0), (200, 1.0)])
    assert labels == {
        10: "rápido / baja calidad", 20: "rápido / baja calidad", 40: "bueno (default pgvector)", 80: "★ recomendado",
        120: "rendimiento decreciente", 200: "rendimiento decreciente",
    }
    assert recommended_ef(labels) == 80


def test_a_saturated_sweep_recommends_the_smallest_value() -> None:
    labels = recommendation_labels([(10, 1.0), (20, 1.0), (40, 1.0)])
    assert labels[10] == "★ recomendado" and labels[40] == "rendimiento decreciente (default pgvector)"


def test_when_nothing_reaches_0_99_the_threshold_is_best_minus_tolerance() -> None:
    labels = recommendation_labels([(10, 0.70), (20, 0.85), (40, 0.896), (80, 0.90)])
    assert recommended_ef(labels) == 40  # 0.896 ≥ 0.90 − 0.005.
    assert labels[80] == "rendimiento decreciente"
    assert recommended_ef(recommendation_labels([(10, 0.5), (20, 0.9)])) == 20


def test_the_default_can_be_the_recommendation() -> None:
    labels = recommendation_labels([(10, 0.9), (20, 0.95), (40, 0.99), (80, 0.995)])
    assert labels[40] == "★ recomendado (default pgvector)" and labels[20] == "bueno"


def test_the_sweep_must_be_ordered_and_not_empty() -> None:
    with pytest.raises(ValueError):
        recommendation_labels([])
    with pytest.raises(ValueError):
        recommendation_labels([(40, 1.0), (10, 0.9)])


# --- Textos y embedders -------------------------------------------------------------------------------------------------


def test_the_fake_embedder_is_deterministic_and_unit_norm() -> None:
    texts = ["Fase de pruebas y QA del CRM a medida", "app móvil de reservas para salud"]
    first, again = FakeEmbedder().embed(texts), FakeEmbedder().embed(texts)
    assert first.shape == (2, 1536) and np.array_equal(first, again)
    assert np.allclose(np.linalg.norm(first, axis=1), 1.0, atol=1e-5)
    assert not np.allclose(first[0], first[1])


def test_synthetic_texts_are_deterministic_distinct_and_stable_as_a_prefix() -> None:
    texts = synthetic_texts(300, seed=42)
    assert texts == synthetic_texts(300, seed=42) and len(set(texts)) == 300
    assert synthetic_texts(320, seed=42)[:300] == texts
    assert synthetic_texts(300, seed=7) != texts
    assert all("horas" in text or " h," in text for text in texts)


class StubEmbedMany:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, texts: list[str]) -> tuple[list[list[float]], int, float | None]:
        self.calls.append(texts)
        return [FakeEmbedder(8).vector(text).tolist() for text in texts], 3 * len(texts), 0.0001


def test_the_paid_embedder_refuses_to_spend_without_permission(tmp_path) -> None:
    stub = StubEmbedMany()
    embedder = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=False, embed_many=stub)
    assert embedder.missing(["uno", "dos"]) == 2
    with pytest.raises(SpendRefused):
        embedder.embed(["uno", "dos"])
    assert stub.calls == []


def test_the_cache_avoids_paying_twice(tmp_path) -> None:
    stub = StubEmbedMany()
    paid = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=0.01, embed_many=stub)
    first = paid.embed(["uno", "dos", "uno"])
    assert stub.calls == [["uno", "dos"]] and paid.usage()["api_texts"] == 2
    assert np.array_equal(first[0], first[2])
    again = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=False, embed_many=stub)
    assert again.missing(["dos", "uno"]) == 0
    assert np.allclose(again.embed(["dos", "uno"]), first[[1, 0]])
    assert len(stub.calls) == 1
    other_model = PaidEmbedder(model="otro", dimensions=8, cache_dir=tmp_path, allow_spend=False, embed_many=stub)
    assert other_model.missing(["uno"]) == 1  # La clave lleva el modelo: nunca mezcla vectores.


def _no_database(*_args, **_kwargs):
    raise AssertionError("no debía tocar ninguna base")


def test_the_script_refuses_to_spend_before_touching_any_database(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(db, "ensure_database", _no_database)
    monkeypatch.setattr(db, "read_real", _no_database)
    code = tune.main(["--synthetic", "50", "--queries", "holdout:5", "--cache-dir", str(tmp_path), "--output-dir", str(tmp_path)])
    assert code == 2 and "--allow-spend" in capsys.readouterr().err
    code = tune.main(["--real", "--queries", "examples", "--cache-dir", str(tmp_path), "--output-dir", str(tmp_path)])
    assert code == 2


def test_fake_vectors_never_mix_with_real_ones(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(db, "ensure_database", _no_database)
    code = tune.main(["--real", "--synthetic", "10", "--embedder", "fake", "--cache-dir", str(tmp_path)])
    assert code == 2 and "mezclaría" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [["--queries", "holdout:5"], ["--synthetic", "10", "--queries", "holdout:0"], ["--synthetic", "10", "--experiments", "E9"],
     ["--synthetic", "10", "--bench-db", "estimador"], ["--synthetic", "10", "--ef-search", "0,40"]],
)
def test_bad_arguments_stop_before_the_database(monkeypatch, argv) -> None:
    monkeypatch.setattr(db, "ensure_database", _no_database)
    assert tune.main([*argv, "--embedder", "fake"]) == 2


# --- La base de pruebas y las consultas ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["estimador_bench", "estimador_bench_test", "otro_bench"])
def test_bench_names_are_accepted(name) -> None:
    assert db.check_bench_name(name) == name


@pytest.mark.parametrize("name", ["estimador", "estimador_test", None, "", "estimador_benchmark", 'x_bench"; DROP', "Estimador_bench"])
def test_any_other_database_is_refused(name) -> None:
    with pytest.raises(db.NotBenchDatabase):
        db.check_bench_name(name)


def test_the_bench_url_only_changes_the_database() -> None:
    from sqlalchemy.engine import make_url

    base = make_url("postgresql+psycopg://u:p@localhost:5433/estimador")
    url = db.bench_url("estimador_bench", base)
    assert (url.host, url.port, url.username, url.database) == ("localhost", 5433, "u", "estimador_bench")
    with pytest.raises(db.NotBenchDatabase):
        db.bench_url("estimador", base)
    with pytest.raises(db.NotBenchDatabase):
        db.source_engine(make_url("postgresql+psycopg://u:p@localhost:5433/estimador_bench"))


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_the_full_precision_query_differs_from_the_api_query_only_in_the_cast() -> None:
    vector = [0.25] * 1536
    full, half = _sql(db.cosine_statement(vector, 5)), _sql(db.halfvec_statement(vector, 5))
    assert half == _sql(ranking_statement(vector, 5))  # La de la API desde la migración 0005.
    assert "CAST(chunks.embedding AS HALFVEC(1536)) <=>" in half
    assert half.replace("CAST(chunks.embedding AS HALFVEC(1536))", "chunks.embedding") == full
    assert "<->" in _sql(db.l2_statement(vector, 5)) and "<=>" in full


def test_settings_and_index_definitions_are_validated() -> None:
    assert db.set_ef_search(40) == "SET LOCAL hnsw.ef_search = 40"
    for bad in (0, 1001, True, "40; DROP TABLE chunks", 4.0):
        with pytest.raises(ValueError):
            db.set_ef_search(bad)
    assert db.set_session("maintenance_work_mem", "512MB") == "SET maintenance_work_mem = '512MB'"
    assert db.set_session("max_parallel_maintenance_workers", 2) == "SET max_parallel_maintenance_workers = 2"
    for name, value in (("maintenance_work_mem", "1'; --"), ("work_mem", "64MB"), ("max_parallel_maintenance_workers", -1)):
        with pytest.raises(ValueError):
            db.set_session(name, value)
    assert db.IndexSpec("bench_h", kind="halfvec").create_sql() == (
        "CREATE INDEX bench_h ON chunks USING hnsw ((embedding::halfvec(1536)) halfvec_cosine_ops) WITH (m = 16, ef_construction = 128)"
    )
    assert "embedding vector_cosine_ops" in db.IndexSpec("bench_v", ef_construction=64).create_sql()
    with pytest.raises(ValueError):
        db.IndexSpec("chunks_pkey").create_sql()


# --- Planes ----------------------------------------------------------------------------------------------------------------

INDEX_PLAN = [{
    "Plan": {
        "Node Type": "Limit", "Shared Hit Blocks": 441, "Shared Read Blocks": 3,
        "Plans": [{"Node Type": "Index Scan", "Relation Name": "chunks", "Index Name": "bench_e7_hnsw"}],
    },
    "Planning Time": 0.2, "Execution Time": 0.4,
}]
SEQ_PLAN = [{
    "Plan": {
        "Node Type": "Limit",
        "Plans": [{"Node Type": "Sort", "Plans": [{"Node Type": "Seq Scan", "Relation Name": "chunks"}]}],
    },
}]


def test_the_plan_parser_finds_the_access_node_and_buffers() -> None:
    plan = parse_plan(INDEX_PLAN)
    assert (plan["access_node"], plan["index_name"]) == ("Index Scan", "bench_e7_hnsw")
    assert (plan["shared_hit_blocks"], plan["shared_read_blocks"], plan["execution_time_ms"]) == (441, 3, 0.4)
    seq = parse_plan(SEQ_PLAN)
    assert seq["access_node"] == "Seq Scan" and seq["index_name"] is None and seq["node_types"] == ["Limit", "Sort", "Seq Scan"]
    assert seq["shared_hit_blocks"] is None
    import json

    assert parse_plan(json.dumps(INDEX_PLAN)) == plan


# --- Fase 7.2: varias construcciones, tope de gasto, consultas combinadas e identidad del embedding ---------------------


def test_builds_combine_into_mean_worst_and_pooled_latency() -> None:
    from scripts.pgvector_bench.metrics import combine_builds

    builds = [
        {"recall5": [1.0, 1.0], "recall10": [1.0, 0.9], "samples": [1.0, 2.0]},
        {"recall5": [1.0, 0.6], "recall10": [0.9, 0.9], "samples": [3.0, 4.0]},
    ]
    row = combine_builds(builds)
    assert (row["recall@5_mean"], row["recall@5_worst"], row["recall@5_min"]) == (0.9, 0.8, 0.6)
    assert (row["recall@10_mean"], row["recall@10_worst"]) == (0.925, 0.9)
    assert row["samples"] == 4 and row["p50_ms"] == 2.5 and row["builds"] == 2
    # La regla del ★ con la peor construcción es más conservadora que con la media.
    assert recommended_ef(recommendation_labels([(10, 0.8), (20, 0.99)])) == 20
    with pytest.raises(ValueError):
        combine_builds([])


def test_queries_can_be_combined_once_per_kind() -> None:
    specs = tune.parse_queries("synthetic:20+examples")
    assert [(s.kind, s.count) for s in specs] == [("examples", 10), ("synthetic", 20)]
    assert tune.queries_text(specs) == "examples+synthetic:20"
    assert [s.kind for s in tune.parse_queries("holdout:5+examples")] == ["holdout", "examples"]
    for bad in ("examples+examples", "synthetic:0", "holdout", "otra:3", "examples+"):
        with pytest.raises(tune.UsageError):
            tune.parse_queries(bad)


def test_synthetic_queries_do_not_depend_on_the_corpus_size_and_are_not_in_it() -> None:
    from scripts.pgvector_bench.texts import synthetic_queries

    small, large = synthetic_texts(300, 42), synthetic_texts(1000, 42)
    first, second = synthetic_queries(20, 42, set(small)), synthetic_queries(20, 42, set(large))
    assert first == second and not set(first) & set(large) and len(set(first)) == 20
    labelled = tune.labelled_queries(tune.parse_queries("examples+synthetic:3"), small, 42)
    assert len(labelled) == 13 and labelled[-1][0] == "sintética #3"


def test_the_cap_refuses_an_estimate_above_it_before_any_call(tmp_path) -> None:
    stub = StubEmbedMany()
    texts = synthetic_texts(50, 1)
    tight = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=1e-9, embed_many=stub)
    estimate = tight.estimate(texts)
    assert estimate["missing_texts"] == 50 and estimate["missing_tokens"] > 50 * 10
    assert estimate["estimated_cost_usd"] == pytest.approx(estimate["missing_tokens"] * 0.02 / 1e6, abs=1e-6)
    with pytest.raises(SpendRefused):
        tight.check_budget(texts)
    with pytest.raises(SpendRefused):
        tight.embed(texts)
    assert stub.calls == []
    with pytest.raises(SpendRefused):
        PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, embed_many=stub)


def test_the_cap_also_stops_between_batches(tmp_path, monkeypatch) -> None:
    from scripts.pgvector_bench import texts as texts_module

    monkeypatch.setattr(texts_module, "API_BATCH", 10)
    stub = StubEmbedMany()

    async def pricey(batch: list[str]):
        vectors, tokens, _ = await stub(batch)
        return vectors, tokens, 0.006  # LiteLLM cobra más de lo estimado: el tope manda.

    paid = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=0.01, embed_many=pricey)
    with pytest.raises(SpendRefused):
        paid.embed(synthetic_texts(30, 2))
    # 0,006 + estimación del 2.º lote < 0,01 → paga el 2.º; con 0,012 gastados el 3.º ya no sale. Lo pagado queda en la caché.
    assert len(stub.calls) == 2 and paid.usage()["known_cost_usd"] == 0.012
    assert PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=False).missing(synthetic_texts(30, 2)) == 10


def test_allow_spend_needs_a_cap(monkeypatch, capsys) -> None:
    monkeypatch.setattr(db, "ensure_database", _no_database)
    assert tune.main(["--synthetic", "10", "--allow-spend"]) == 2
    assert "--max-spend-usd" in capsys.readouterr().err


def test_real_vectors_must_share_the_embedding_identity(tmp_path) -> None:
    index = {"model": "openrouter/openai/text-embedding-3-small", "dimensions": 1536, "strategies": {"project": "whole-v1"}}
    chunks = [{"metadata": {"index": index}}, {"metadata": {"index": dict(index)}}]
    assert tune.real_fingerprint(chunks) == index
    with pytest.raises(tune.UsageError):
        tune.real_fingerprint([*chunks, {"metadata": {"index": {**index, "dimensions": 256}}}])
    with pytest.raises(tune.UsageError):
        tune.real_fingerprint([{"metadata": {}}])
    same = PaidEmbedder(model=index["model"], dimensions=1536, cache_dir=tmp_path, allow_spend=False)
    tune.check_identity(index, same)
    for model, dims in (("openrouter/openai/text-embedding-3-large", 1536), (index["model"], 256)):
        with pytest.raises(tune.UsageError):
            tune.check_identity(index, PaidEmbedder(model=model, dimensions=dims, cache_dir=tmp_path, allow_spend=False))


def test_every_paid_call_runs_on_the_same_event_loop(tmp_path, monkeypatch) -> None:
    """El cliente del proyecto se ata al bucle donde nace: un ``asyncio.run`` por lote rompería la segunda llamada."""
    import asyncio

    from scripts.pgvector_bench import texts as texts_module

    monkeypatch.setattr(texts_module, "API_BATCH", 5)
    loops = []
    stub = StubEmbedMany()

    async def bound(batch: list[str]):
        loops.append(asyncio.get_running_loop())
        return await stub(batch)

    paid = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=0.01, embed_many=bound)
    paid.embed(synthetic_texts(12, 4))
    assert len(loops) == 3 and len({id(loop) for loop in loops}) == 1


# --- E3 con un índice elegido, recall por familia y reutilización del corpus ---------------------------------------------


def test_recall_by_query_family_gives_mean_and_worst_build() -> None:
    from scripts.pgvector_bench.metrics import family_recall

    families = ["examples", "examples", "synthetic"]
    per_build = [[1.0, 0.0, 1.0], [1.0, 1.0, 0.8]]
    assert family_recall(per_build, families) == {
        "examples": {"mean": 0.75, "worst": 0.5, "queries": 2}, "synthetic": {"mean": 0.9, "worst": 0.8, "queries": 1},
    }
    with pytest.raises(ValueError):
        family_recall([[1.0]], families)


def test_the_e3_index_comes_from_the_arguments() -> None:
    args = tune.build_parser().parse_args(["--synthetic", "10"])
    assert (args.index_type, args.m, args.ef_construction, args.reuse_corpus) == ("vector", 16, 128, False)
    args = tune.build_parser().parse_args(["--synthetic", "10", "--index-type", "halfvec", "--m", "32", "--ef-construction", "200"])
    spec = db.IndexSpec("bench_e3_hnsw", kind=args.index_type, m=args.m, ef_construction=args.ef_construction)
    assert spec.create_sql().endswith("((embedding::halfvec(1536)) halfvec_cosine_ops) WITH (m = 32, ef_construction = 200)")
    with pytest.raises(SystemExit):
        tune.build_parser().parse_args(["--index-type", "ivfflat"])


@pytest.mark.parametrize("extra", [["--m", "0"], ["--m", "101"], ["--ef-construction", "0"], ["--ef-construction", "5000"]])
def test_bad_index_parameters_stop_before_the_database(monkeypatch, extra) -> None:
    monkeypatch.setattr(db, "ensure_database", _no_database)
    assert tune.main(["--synthetic", "10", "--embedder", "fake", *extra]) == 2


def test_the_expected_signature_counts_what_holdout_leaves_out() -> None:
    args = tune.build_parser().parse_args(["--synthetic", "100", "--seed", "9"])
    texts = synthetic_texts(100, 9)
    corpus = db.RealCorpus(documents=[], chunks=[{"id": i} for i in range(50)])
    assert tune.expected_signature(args, tune.parse_queries("holdout:5+examples"), corpus, texts) == {
        "real": 45, "synthetic": 100, "synthetic_document": {"seed": 9, "count": 100}}
    assert tune.expected_signature(args, tune.parse_queries("holdout:5"), None, texts)["synthetic"] == 95
    assert tune.expected_signature(args, tune.parse_queries("examples"), corpus, [])["synthetic_document"] is None


# --- Revisión de la fase 7: aislamiento, tope, manifiesto, empates, planes, salida y perfiles --------------------------------


def test_a_bench_name_longer_than_63_bytes_is_refused() -> None:
    name = "a" * (63 - len("_bench")) + "_bench"
    assert db.check_bench_name(name) == name
    with pytest.raises(db.NotBenchDatabase, match="63 bytes"):
        db.check_bench_name("a" + name)  # Postgres lo truncaría a otra base.


def test_the_app_database_is_never_the_bench_even_with_a_bench_name(monkeypatch, capsys) -> None:
    from sqlalchemy.engine import make_url

    with pytest.raises(db.NotBenchDatabase, match="base de la app"):
        db.bench_url("app_bench", make_url("postgresql+psycopg://u:p@localhost:5433/app_bench"))
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/app_bench")
    monkeypatch.setattr(db, "ensure_database", _no_database)
    assert tune.main(["--synthetic", "10", "--embedder", "fake", "--bench-db", "app_bench"]) == 2  # Sin --real también.
    assert "base de la app" in capsys.readouterr().err


class _Conn:
    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, *_):
        return self

    def scalar_one(self) -> str:
        return self.name


class _Engine:
    def __init__(self, name: str) -> None:
        self.name = name

    def connect(self) -> _Conn:
        return _Conn(self.name)


def test_the_connection_must_open_exactly_the_requested_database() -> None:
    db.verify_database(_Engine("estimador_bench"), "estimador_bench")
    for opened in ("estimador_bench_test", "estimador"):  # Otra base de pruebas o la de la app: las dos se rechazan.
        with pytest.raises(db.NotBenchDatabase, match="se pidió"):
            db.verify_database(_Engine(opened), "estimador_bench")


@pytest.mark.parametrize("cap", ["nan", "inf", "-inf", "0", "-1"])
def test_the_spend_cap_must_be_finite_and_positive(monkeypatch, tmp_path, capsys, cap) -> None:
    monkeypatch.setattr(db, "ensure_database", _no_database)
    assert tune.main(["--synthetic", "10", "--allow-spend", f"--max-spend-usd={cap}", "--cache-dir", str(tmp_path)]) == 2
    assert "finito y positivo" in capsys.readouterr().err
    with pytest.raises(SpendRefused):
        PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=float(cap), embed_many=StubEmbedMany())


def test_a_cap_exceeded_by_the_last_batch_is_recorded_and_warned(tmp_path, monkeypatch, capsys) -> None:
    from scripts.pgvector_bench import texts as texts_module

    monkeypatch.setattr(texts_module, "API_BATCH", 10)
    stub = StubEmbedMany()

    async def pricey(batch: list[str]):
        vectors, tokens, _ = await stub(batch)
        return vectors, tokens, 0.02  # El único lote cuesta el doble del tope: no hay lote siguiente al que pararle.

    paid = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=0.01, embed_many=pricey)
    paid.embed(synthetic_texts(10, 5))
    usage = paid.usage()
    assert usage["cap_exceeded"] is True and usage["spent_usd"] == 0.02 and "estimated_price_usd_per_mtok" in usage
    assert "TOPE DE GASTO SUPERADO" in capsys.readouterr().err
    with pytest.raises(SpendRefused, match="ya pasó del tope"):  # Y no llama más.
        paid.embed(synthetic_texts(20, 6))
    assert len(stub.calls) == 1
    assert "estimated_price_usd_per_mtok" in paid.estimate(["otro"]) and "price_usd_per_mtok" not in paid.estimate(["otro"])


def test_pending_counts_missing_keys_without_loading_vectors(tmp_path, monkeypatch) -> None:
    from scripts.pgvector_bench.texts import VectorCache

    paid = PaidEmbedder(model="m", dimensions=8, cache_dir=tmp_path, allow_spend=True, max_spend_usd=0.01, embed_many=StubEmbedMany())
    paid.embed(["uno", "dos"])
    monkeypatch.setattr(VectorCache, "get_many", lambda *_: pytest.fail("contar lo que falta no debe leer los vectores"))
    assert paid.pending(["uno", "dos", "tres", "tres"]) == ["tres"]
    assert paid.estimate(["uno", "tres"])["missing_texts"] == 1


def _manifest_args(seed: int = 9):
    return tune.build_parser().parse_args(["--synthetic", "100", "--seed", str(seed)])


def test_reuse_needs_the_whole_manifest_to_match() -> None:
    texts = synthetic_texts(100, 9)
    corpus = db.RealCorpus(documents=[{"id": 1}], chunks=[{"id": i, "document_id": 1, "embedding": [float(i)] * 4} for i in range(20)])
    fake = FakeEmbedder()
    base = tune.expected_manifest(_manifest_args(), fake, corpus, texts, {3, 4}, set())
    signature = {"real": 0, "synthetic": 100, "synthetic_document": {"seed": 9, "count": 100}}
    expected_sig = {"real": 18, "synthetic": 100, "synthetic_document": {"seed": 9, "count": 100}}
    assert tune.can_reuse(base, base, signature, expected_sig)  # La copia real ya se borró: no cuenta.
    assert not tune.can_reuse(None, base, signature, expected_sig)  # Sin carga completa registrada.
    changed_real = db.RealCorpus(documents=[{"id": 1}], chunks=[*corpus.chunks[:-1], {"id": 19, "document_id": 1, "embedding": [0.5] * 4}])
    others = [
        tune.expected_manifest(_manifest_args(seed=10), fake, corpus, texts, {3, 4}, set()),  # Otra semilla.
        tune.expected_manifest(_manifest_args(), FakeEmbedder(8), corpus, texts, {3, 4}, set()),  # Otro embedder.
        tune.expected_manifest(_manifest_args(), fake, changed_real, texts, {3, 4}, set()),  # La base de la app cambió.
        tune.expected_manifest(_manifest_args(), fake, corpus, texts, {3, 5}, set()),  # Otras consultas apartadas.
        tune.expected_manifest(_manifest_args(), fake, corpus, texts[:99], {3, 4}, set()),  # Otro tamaño.
    ]
    for other in others:
        assert other != base and not tune.can_reuse(base, other, signature, expected_sig)
    assert not tune.can_reuse(base, base, {**signature, "synthetic": 99}, expected_sig)  # La base no tiene lo que dice.


def test_the_manifest_records_the_generator_version(monkeypatch) -> None:
    from scripts.pgvector_bench import texts as texts_module

    first = texts_module.generator_version()
    monkeypatch.setattr(texts_module, "SECTORS", (*texts_module.SECTORS, "minería"))
    assert texts_module.generator_version() != first


def test_ground_truth_keeps_a_tie_group_larger_than_the_old_depth() -> None:
    from scripts.pgvector_bench.metrics import truth_with_ties

    exact = [(i, 0.1 * i) for i in range(1, 10)] + [(100 + i, 0.95) for i in range(30)]  # 9 distintos y 30 empatados en el 10.º.
    top_k = exact[:10]

    def within(cutoff: float) -> list[tuple[int, float]]:
        return [row for row in exact if row[1] <= cutoff]

    truth = truth_with_ties(top_k, within, 10)
    assert len(truth) == 39 > 20  # El TRUTH_DEPTH de antes (20) dejaba fuera 19 empatados.
    assert recall_at_k([*range(1, 10), 129], truth, 10) == 1.0  # El último empatado cuenta como acierto.
    assert recall_at_k([*range(1, 10), 999], truth, 10) == 0.9
    with pytest.raises(ValueError):
        truth_with_ties(top_k[:5], within, 10)


def test_e3_gives_no_star_without_index_scan_evidence() -> None:
    from scripts.pgvector_bench.metrics import conclusive_labels

    def row(ef: int, recall: float, node: str = "Index Scan", index: str = "bench_e3_hnsw") -> dict:
        return {"ef_search": ef, "recall@5_worst": recall, "plan_node": node, "plan_index": index}

    labels = conclusive_labels([row(10, 1.0, "Seq Scan", None), row(40, 0.9), row(80, 1.0)], "bench_e3_hnsw")
    assert labels[10].startswith("no concluyente") and labels[80] == "★ recomendado"  # El seq scan no se lleva el ★.
    none = conclusive_labels([row(10, 1.0, "Seq Scan", None), row(40, 1.0, "Index Scan", "otro_idx")], "bench_e3_hnsw")
    assert recommended_ef(none) is None and all(label.startswith("no concluyente") for label in none.values())
    mixed = conclusive_labels([row(40, 1.0, "Index Scan / Seq Scan")], "bench_e3_hnsw")  # Construcciones con planes distintos.
    assert recommended_ef(mixed) is None


def test_the_exit_code_counts_failed_experiments_but_not_partial_e5() -> None:
    ok = {"E3": {"rows": [{}]}, "E5": {"rows": [{"error": None}, {"error": "could not resize shared memory"}]}}
    assert tune.failures(ok) == ([], 1)
    assert tune.failures({**ok, "E7": {"rows": [], "error": "boom"}}) == (["E7"], 1)
    assert tune.failures({"E5": {"rows": [], "error": "boom"}}) == (["E5"], 0)


def test_known_server_profiles_are_checked_against_show() -> None:
    directo = {"shared_buffers": "512MB", "effective_cache_size": "1536MB", "work_mem": "64MB", "maintenance_work_mem": "512MB",
               "max_parallel_maintenance_workers": "2"}
    assert db.check_server_profile("directo", directo) is True
    assert db.check_server_profile("defaults", {**directo, "shared_buffers": "128MB"}) is True
    assert db.check_server_profile("mi portátil", directo) is False  # Desconocida: se admite, sin validar.
    with pytest.raises(db.ProfileMismatch, match="work_mem"):
        db.check_server_profile("directo", {**directo, "work_mem": "4MB"})
    with pytest.raises(db.ProfileMismatch):
        db.check_server_profile("defaults", directo)


def test_recorded_paths_are_relative_to_the_repository(tmp_path):
    inside = tune.ROOT / "experiments" / "pgvector"
    assert tune._portable(inside) == "experiments/pgvector"
    assert tune._portable(tmp_path / "x") == "x"
    assert tune._portable(5) == 5
