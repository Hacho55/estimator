"""POST /search sin BBDD: almacén en memoria y embedder falso."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from app.config import get_settings
from app.main import app
from app.persistence.vector_store import ranking_statement
from app.routers import vector_search as router
from app.schemas.embedding import EmbeddingBatch, EmbeddingIdentity
from app.services.vector_search import VectorSearcher
from tests.vector_helpers import IDENTITY, FakeSearchStore, axis


@pytest.fixture(autouse=True)
def _detector(request):
    """Detector disponible salvo en los tests que prueban su ausencia o el motor real."""
    if "degraded" not in request.node.name and "presidio" not in request.keywords:
        request.getfixturevalue("presidio_ready")


class QueryEmbedder:
    def __init__(self, vector):
        self.vector, self.calls = vector, []

    async def __call__(self, texts):
        self.calls.append(texts)
        return EmbeddingBatch(identity=IDENTITY, vectors=[self.vector], input_tokens=1, cost_usd=0.0, calls=1, latency_ms=1.0)


def _rows():
    mix = [0.0] * 1536
    mix[0], mix[1] = 1.0, 1.0
    return [("project", axis(2)), ("budget_component", axis(1)), ("project", axis(0)), ("project", None), ("budget_component", mix)]


@pytest.fixture(autouse=True)
def _auth_off(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "off")
    get_settings.cache_clear()


@pytest.fixture
def setup():
    store, embedder = FakeSearchStore(_rows()), QueryEmbedder(axis(0))
    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(store, embedder, IDENTITY)
    with TestClient(app) as client:
        yield client, store, embedder
    app.dependency_overrides.clear()


def test_exact_keys_and_ascending_distance(setup):
    client, _, embedder = setup
    response = client.post("/search", json={"query": "app de citas", "k": 3})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"query", "k", "search_time_ms", "results"} and body["k"] == 3 and len(body["results"]) == 3
    assert all(set(r) == {"chunk_id", "document_id", "chunk_type", "content", "distance", "metadata"} for r in body["results"])
    distances = [r["distance"] for r in body["results"]]
    assert distances == sorted(distances) and body["results"][0]["chunk_id"] == 3 and distances[0] == pytest.approx(0)
    assert embedder.calls == [["app de citas"]]


def test_the_query_is_embedded_without_its_personal_data_but_echoed_as_sent(setup):
    client, _, embedder = setup
    query = "app de citas para ana@example.com o llamar al +34 612 345 678"
    body = client.post("/search", json={"query": query, "k": 2}).json()
    sent = embedder.calls[0][0]
    assert "ana@example.com" not in sent and "612 345 678" not in sent and sent.startswith("app de citas")
    assert body["query"] == query


def test_a_degraded_detector_blocks_the_search_and_nothing_is_sent(setup):
    """Sin Presidio (el job principal no lo carga) solo actúan las regex, que no ven nombres: 503 y el proveedor no recibe nada."""
    client, store, embedder = setup
    response = client.post("/search", json={"query": "presupuesto de Ana Pérez", "k": 2})
    assert response.status_code == 503 and response.json()["error"] == "pii_unavailable"
    assert "Ana" not in response.text and embedder.calls == [] and store.nearest_calls == 0


def test_a_degraded_detector_that_fails_while_analysing_blocks_the_search(setup, monkeypatch):
    import app.privacy.detector as detector

    def broken(text, engine):
        raise RuntimeError("falla al analizar")

    monkeypatch.setattr(detector, "_PRESIDIO", ("analizador", "anonimizador", {}))
    monkeypatch.setattr(detector, "_presidio_redact", broken)
    monkeypatch.setattr(detector, "_PII_STATUS", dict(detector._PII_STATUS))
    client, _, embedder = setup
    response = client.post("/search", json={"query": "presupuesto de Ana Pérez", "k": 2})
    assert response.status_code == 503 and response.json()["error"] == "pii_unavailable" and embedder.calls == []


def test_a_degraded_detector_does_not_matter_if_the_store_is_empty():
    embedder = QueryEmbedder(axis(0))
    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(FakeSearchStore(), embedder, IDENTITY)
    try:
        with TestClient(app) as client:
            response = client.post("/search", json={"query": "Ana Pérez"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200 and response.json()["results"] == [] and embedder.calls == []


@pytest.mark.presidio
def test_a_person_name_never_reaches_the_provider(setup):
    client, _, embedder = setup
    body = client.post("/search", json={"query": "presupuesto que firmó María López para una app", "k": 2})
    sent = embedder.calls[0][0]
    assert body.status_code == 200 and "<PERSONA>" in sent and "app" in sent
    assert "María" not in sent and "López" not in sent


def test_k_defaults_to_five_and_a_vector_less_chunk_never_appears(setup):
    client, *_ = setup
    body = client.post("/search", json={"query": "x"}).json()
    assert body["k"] == 5 and 4 not in {r["chunk_id"] for r in body["results"]} and len(body["results"]) == 4


def test_an_empty_store_is_an_empty_200_without_the_model_even_without_a_key(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", " ")
    get_settings.cache_clear()
    # Con la clave vacía, llegar al modelo daría 503: un 200 prueba que no se llamó.
    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(FakeSearchStore(), router._embed_many, IDENTITY)
    try:
        with TestClient(app) as client:
            response = client.post("/search", json={"query": "x"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200 and response.json()["results"] == []


def test_another_fingerprint_is_409_without_paying_the_embedding():
    store = FakeSearchStore(_rows(), fingerprint={"model": "otro", "dimensions": 1536, "strategies": {}})
    embedder = QueryEmbedder(axis(0))
    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(store, embedder, IDENTITY)
    try:
        with TestClient(app) as client:
            response = client.post("/search", json={"query": "x"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 409 and response.json()["error"] == "index_identity_mismatch" and embedder.calls == []


def test_data_and_no_model_key_is_503(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", " ")
    get_settings.cache_clear()
    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(FakeSearchStore(_rows()), router._embed_many, IDENTITY)
    try:
        with TestClient(app) as client:
            response = client.post("/search", json={"query": "x"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503 and response.json()["error"] == "embedding_unavailable"


def test_k_is_strict_and_its_bounds_are_accepted(setup):
    client, *_ = setup
    for bad in (True, "5", 5.0):
        assert client.post("/search", json={"query": "x", "k": bad}).status_code == 422
    for good in (1, 50):
        response = client.post("/search", json={"query": "x", "k": good})
        assert response.status_code == 200 and response.json()["k"] == good


def test_a_batch_with_another_identity_of_the_same_dimension_is_409_and_nothing_is_ranked():
    store = FakeSearchStore(_rows())
    other = EmbeddingIdentity(model="otro-modelo", dimensions=1536)

    async def embed(texts):
        return EmbeddingBatch(identity=other, vectors=[axis(0)], input_tokens=1, cost_usd=0.0, calls=1, latency_ms=1.0)

    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(store, embed, IDENTITY)
    try:
        with TestClient(app) as client:
            response = client.post("/search", json={"query": "x"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 409 and response.json()["error"] == "index_identity_mismatch" and store.nearest_calls == 0


def test_everything_deleted_while_embedding_is_an_empty_200_not_a_409():
    store = FakeSearchStore(_rows())

    async def embed(texts):
        store.rows = []  # Se olvida todo mientras se embebe la consulta.
        return EmbeddingBatch(identity=IDENTITY, vectors=[axis(0)], input_tokens=1, cost_usd=0.0, calls=1, latency_ms=1.0)

    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(store, embed, IDENTITY)
    try:
        with TestClient(app) as client:
            response = client.post("/search", json={"query": "x"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200 and response.json()["results"] == [] and store.nearest_calls == 0


@pytest.mark.parametrize(
    "body",
    [{"query": "x", "k": 0}, {"query": "x", "k": 51}, {"query": ""}, {"query": "   \n"}, {"query": "a" * 2001}, {"k": 3}],
)
def test_invalid_requests_are_422(setup, body):
    client, store, embedder = setup
    response = client.post("/search", json=body)
    assert response.status_code == 422 and response.json()["error"] == "validation_error"
    assert embedder.calls == [] and store.touched == 0


def test_jwt_mode_without_a_token_is_401_and_the_store_is_untouched(setup, monkeypatch):
    client, store, embedder = setup
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("AI_SERVICE_SECRET", "s" * 40)
    get_settings.cache_clear()
    assert client.post("/search", json={"query": "x"}).status_code == 401
    assert store.touched == 0 and embedder.calls == []


def test_the_route_is_unversioned_with_its_operation_id():
    operation = app.openapi()["paths"]["/search"]
    assert set(operation) == {"post"} and operation["post"]["operationId"] == "search_chunks"


def test_the_ranking_query_only_excludes_null_vectors_and_orders_by_cosine_distance():
    sql = str(ranking_statement([0.1] * 3, 5).compile(dialect=postgresql.dialect()))
    where = sql.split("WHERE")[1].split("ORDER BY")[0]
    assert where.strip() == "chunks.embedding IS NOT NULL"
    assert "<=>" in sql.split("ORDER BY")[1] and "LIMIT" in sql
    # El mismo cast que el índice de expresión de la 0005: sin él, Postgres no usaría el índice.
    order_by = sql.split("ORDER BY")[1]
    assert order_by.strip().startswith("CAST(chunks.embedding AS HALFVEC(1536)) <=>")
    assert "CAST(chunks.embedding AS HALFVEC(1536)) <=>" in sql.split("FROM")[0]  # La distancia devuelta es la misma.
    assert "hnsw" not in sql.lower() and "ivfflat" not in sql.lower()


def test_the_router_passes_the_configured_ef_search_to_the_store(monkeypatch) -> None:
    """``HNSW_EF_SEARCH`` llega del entorno al almacén que usa ``/search`` (no el valor por defecto)."""
    created = []

    class RecordingStore:
        dimensions = 1536

        def __init__(self, factory, **kwargs) -> None:
            created.append((factory, kwargs))

    monkeypatch.setenv("HNSW_EF_SEARCH", "77")
    get_settings.cache_clear()
    monkeypatch.setattr(router, "SqlVectorStore", RecordingStore)
    monkeypatch.setattr(router, "get_async_session_factory", lambda: "fábrica")
    searcher = router.get_vector_searcher()
    assert created == [("fábrica", {"ef_search": 77})] and isinstance(searcher._store, RecordingStore)
