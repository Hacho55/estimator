"""POST /embeddings/ingest sin BBDD: almacén en memoria, corpus falso y embedder que cuenta llamadas."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.routers import vector_search as router
from app.schemas.embedding import EmbeddingIdentity
from app.services.vector_index import VectorIndexer
from tests.vector_helpers import IDENTITY, FakeEmbedder, FakeStore, make_document

TOKEN = "k" * 40
DOC = make_document()
PATH = DOC.id


def _body(document=DOC, **over):
    return {"source_path": PATH, "document_type": "historical_budget", "content": document.model_dump(mode="json"), **over}


class Env:
    def __init__(self, corpus):
        self.store, self.embedder, self.reads = FakeStore(), FakeEmbedder(), []
        self.corpus = corpus

    def read(self, document_id):
        self.reads.append(document_id)
        return self.corpus.get(document_id)

    def indexer(self, identity: EmbeddingIdentity = IDENTITY):
        return VectorIndexer(self.store, self.read, self.embedder, identity)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", TOKEN)
    get_settings.cache_clear()
    value = Env({PATH: DOC})
    app.dependency_overrides[router.get_vector_indexer] = lambda: value.indexer()
    yield value
    app.dependency_overrides.clear()


@pytest.fixture
def http(env):
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def test_ingest_returns_the_four_keys_and_both_chunk_types(http, env):
    response = http.post("/embeddings/ingest", json=_body())
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"document_id", "chunks_created", "embedding_dimension", "ingestion_time_ms"}
    assert body["embedding_dimension"] == 1536 and body["chunks_created"] == len(env.store.chunks) >= 2
    assert {c["chunk_type"] for c in env.store.chunks} == {"project", "budget_component"}
    assert len(env.embedder.calls) == 1  # Un solo lote.
    assert all("index" in c["metadata"] and "chunk_id" in c["metadata"] for c in env.store.chunks)


def test_a_repeated_source_path_is_a_literal_409_without_calling_the_model(http, env):
    first = http.post("/embeddings/ingest", json=_body()).json()
    calls = len(env.embedder.calls)
    response = http.post("/embeddings/ingest", json=_body())
    assert response.status_code == 409
    assert response.json() == {"detail": "Document already ingested", "document_id": first["document_id"]}
    assert len(env.embedder.calls) == calls


def test_content_outside_the_corpus_or_different_is_422_without_the_model(http, env):
    other = make_document("t2")
    tampered = DOC.model_copy(update={"content": DOC.content + "\nFase Extra: algo."})
    cases = [
        _body(other, source_path=other.id),  # No está en el corpus.
        _body(tampered),  # El cuerpo no coincide con el canónico.
        _body(other),  # content.id distinto del source_path.
    ]
    for case in cases:
        response = http.post("/embeddings/ingest", json=case)
        assert response.status_code == 422 and response.json()["error"] == "not_in_corpus"
    assert env.embedder.calls == [] and env.store.documents == {}


def test_an_original_with_a_pending_forget_is_not_reindexed(http, env):
    env.store.pending.add(DOC.metadata.source_id)
    response = http.post("/embeddings/ingest", json=_body())
    assert response.status_code == 409 and response.json()["error"] == "forget_pending"
    assert env.embedder.calls == [] and env.store.documents == {}


def test_a_corpus_generated_against_another_database_is_rejected(http, env):
    env.store.registered = False
    response = http.post("/embeddings/ingest", json=_body())
    assert response.status_code == 409 and response.json()["error"] == "corpus_not_registered"
    assert env.embedder.calls == [] and env.store.documents == {}


def test_a_duplicate_is_the_literal_409_even_if_its_job_is_gone(http, env):
    first = http.post("/embeddings/ingest", json=_body()).json()
    env.store.registered = False
    response = http.post("/embeddings/ingest", json=_body())
    assert response.status_code == 409
    assert response.json() == {"detail": "Document already ingested", "document_id": first["document_id"]}


def test_a_failing_embedder_leaves_nothing_behind(http, env):
    env.embedder.fail = True
    with pytest.raises(RuntimeError):
        http.post("/embeddings/ingest", json=_body())
    assert env.store.documents == {} and env.store.chunks == []


def test_another_stored_fingerprint_is_409_index_identity_mismatch(http, env):
    assert http.post("/embeddings/ingest", json=_body()).status_code == 200
    second = make_document("t2")
    env.corpus[second.id] = second
    env.embedder.identity = EmbeddingIdentity(model="otro-modelo", dimensions=1536)
    app.dependency_overrides[router.get_vector_indexer] = lambda: env.indexer(env.embedder.identity)
    response = http.post("/embeddings/ingest", json=_body(second, source_path=second.id))
    assert response.status_code == 409 and response.json()["error"] == "index_identity_mismatch"
    assert second.id not in env.store.documents


def test_without_a_service_token_it_is_401_and_the_corpus_is_not_read(env):
    with TestClient(app) as anonymous:
        assert anonymous.post("/embeddings/ingest", json=_body()).status_code == 401
        assert anonymous.post("/embeddings/ingest", json=_body(), headers={"Authorization": "Bearer " + "x" * 40}).status_code == 401
    assert env.reads == [] and env.embedder.calls == []


def test_without_a_configured_token_it_is_503_and_the_corpus_is_not_read(env, monkeypatch):
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", "")
    get_settings.cache_clear()
    with TestClient(app) as client:
        response = client.post("/embeddings/ingest", json=_body(), headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 503
    assert env.reads == [] and env.embedder.calls == []


def test_the_service_token_errors_have_the_real_bodies_and_are_in_openapi(env, monkeypatch):
    with TestClient(app) as anonymous:
        unauthorized = anonymous.post("/embeddings/ingest", json=_body())
    assert unauthorized.status_code == 401 and unauthorized.json() == {"error": "unauthorized"}
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", "")
    get_settings.cache_clear()
    with TestClient(app) as client:
        disabled = client.post("/embeddings/ingest", json=_body(), headers={"Authorization": f"Bearer {TOKEN}"})
    assert disabled.status_code == 503 and disabled.json() == {"error": "ingestion_disabled"}
    responses = app.openapi()["paths"]["/embeddings/ingest"]["post"]["responses"]
    plain_401 = str(responses["401"]).replace("ServiceTokenErrorResponse", "")
    assert "ServiceTokenErrorResponse" in str(responses["401"]) and "ErrorResponse" not in plain_401
    assert "ServiceTokenErrorResponse" in str(responses["503"]) and "ingestion_disabled" in responses["503"]["description"]
    assert "embedding_unavailable" in responses["503"]["description"]
    schemas = app.openapi()["components"]["schemas"]
    assert list(schemas["ServiceTokenErrorResponse"]["properties"]) == ["error"]


def test_another_document_type_is_a_validation_error(http, env):
    response = http.post("/embeddings/ingest", json=_body(document_type="meeting"))
    assert response.status_code == 422 and response.json()["error"] == "validation_error"
    assert env.reads == []


def test_the_route_is_unversioned_with_its_operation_id():
    operation = app.openapi()["paths"]["/embeddings/ingest"]
    assert set(operation) == {"post"} and operation["post"]["operationId"] == "ingest_embeddings"


async def test_losing_the_insert_race_reports_the_winner_id(env, monkeypatch):
    """Si el insert pierde (no debería pasar bajo el bloqueo), se devuelve el id ganador leído fuera de la transacción."""
    from app.errors import DocumentAlreadyIngested
    from app.schemas.vector_search import IngestRequest
    from tests.vector_helpers import _FakeTransaction

    env.store.documents[PATH] = 42

    async def blind(self, source_path):
        return None

    monkeypatch.setattr(_FakeTransaction, "find_document_id", blind)
    with pytest.raises(DocumentAlreadyIngested) as caught:
        await env.indexer().ingest(IngestRequest.model_validate(_body()))
    assert caught.value.document_id == 42 and env.embedder.calls == []


def test_the_corpus_reader_only_serves_the_historical_budgets_by_id(tmp_path):
    from app.ingestion.corpus import find_corpus_document

    other = make_document("t2")
    (tmp_path / "historical_budgets.jsonl").write_text(DOC.model_dump_json() + "\n" + other.model_dump_json() + "\n", encoding="utf-8")
    (tmp_path / "secret.jsonl").write_text(DOC.model_dump_json() + "\n", encoding="utf-8")
    assert find_corpus_document(tmp_path, other.id) == other
    assert find_corpus_document(tmp_path, "historical_budgets:ref-nope:signed") is None
    assert find_corpus_document(tmp_path, "secret:x") is None
    assert find_corpus_document(tmp_path, "../secret:x") is None


def test_an_ingested_path_with_another_content_is_422_and_the_canonical_one_is_409(http, env):
    assert http.post("/embeddings/ingest", json=_body()).status_code == 200
    other = make_document("t2")
    wrong = http.post("/embeddings/ingest", json=_body(other))  # source_path ya ingerido, cuerpo de otro documento.
    assert wrong.status_code == 422 and wrong.json()["error"] == "not_in_corpus"
    assert http.post("/embeddings/ingest", json=_body()).status_code == 409


def test_a_duplicate_does_not_need_the_model_key_but_a_new_document_does(env, monkeypatch):
    http_ingest = first = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    assert first.post("/embeddings/ingest", json=_body()).status_code == 200
    second = make_document("t2")
    env.corpus[second.id] = second
    monkeypatch.setenv("LITELLM_API_KEY", " ")
    get_settings.cache_clear()
    real = VectorIndexer(env.store, env.read, router._embed_many, IDENTITY)
    app.dependency_overrides[router.get_vector_indexer] = lambda: real
    assert http_ingest.post("/embeddings/ingest", json=_body()).status_code == 409
    response = http_ingest.post("/embeddings/ingest", json=_body(second, source_path=second.id))
    assert response.status_code == 503 and response.json()["error"] == "embedding_unavailable"


def test_a_chunk_without_a_fingerprint_is_an_invalid_index(http, env):
    env.store.chunks.append({"metadata": {}, "document_id": 99})
    response = http.post("/embeddings/ingest", json=_body())
    assert response.status_code == 409 and response.json()["error"] == "index_identity_mismatch"
    assert env.store.documents == {} and env.embedder.calls == []


def test_a_source_path_outside_the_pattern_is_a_validation_error(http, env):
    for bad in ("historical_budgets:ref-a\u0000b:signed", "../historical_budgets:x", "other:ref-1", "historical_budgets:" + "a" * 600):
        response = http.post("/embeddings/ingest", json=_body(source_path=bad))
        assert response.status_code == 422 and response.json()["error"] == "validation_error"
    assert env.reads == []


def test_openapi_documents_both_409_shapes():
    responses = app.openapi()["paths"]["/embeddings/ingest"]["post"]["responses"]
    schema = str(responses["409"])
    assert "DuplicateDocumentResponse" in schema and "ErrorResponse" in schema
    assert "index_identity_mismatch" in responses["409"]["description"] and "ingest_conflict" in responses["409"]["description"]


def test_openapi_documents_the_error_responses_of_both_routes():
    paths = app.openapi()["paths"]
    for path in ("/embeddings/ingest", "/search"):
        responses = paths[path]["post"]["responses"]
        for status, code in (("401", "unauthorized"), ("422", "validation_error"), ("503", "embedding_unavailable")):
            assert status in responses and code in responses[status]["description"], (path, status)
            assert "ErrorResponse" in str(responses[status])
    ingest = app.openapi()["paths"]["/embeddings/ingest"]["post"]["responses"]
    refs = lambda status: {c["schema"]["$ref"].rsplit("/", 1)[-1] for c in _schemas(ingest[status])}  # noqa: E731
    assert refs("401") == {"ServiceTokenErrorResponse"}
    assert refs("503") == {"ServiceTokenErrorResponse", "ErrorResponse"}


def _schemas(response):
    """Los esquemas de una respuesta, sea ``$ref`` directo o ``anyOf``/``oneOf``."""
    schema = response["content"]["application/json"]["schema"]
    options = schema.get("anyOf") or schema.get("oneOf") or [schema]
    return [{"schema": option} for option in options]


def test_one_project_chunk_and_one_component_chunk_per_phase(http, env):
    assert http.post("/embeddings/ingest", json=_body()).status_code == 200
    projects = [c for c in env.store.chunks if c["chunk_type"] == "project"]
    components = [c for c in env.store.chunks if c["chunk_type"] == "budget_component"]
    assert len(projects) == 1
    assert all(line in projects[0]["content"] for line in DOC.content.split("\n")[1:2])  # Cabecera de sector y tipo.
    assert all(phase in projects[0]["content"] for phase in ("Diseño", "Backend", "Calidad"))
    # Cada fase, una vez; además el resumen, los riesgos y las suposiciones como contexto del documento.
    assert sorted(c["metadata"]["component"] for c in components) == sorted(["Backend", "Calidad", "Diseño", "Resumen", "Riesgos", "Suposiciones"])
