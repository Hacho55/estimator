"""``scripts/query_examples.py`` sin red ni modelo: la app real en proceso, con almacén y embedder falsos."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from app.config import get_settings
from app.main import app
from app.routers import vector_search as router
from app.services.vector_index import VectorIndexer
from app.services.vector_search import VectorSearcher
from tests.test_vector_search import QueryEmbedder
from tests.vector_helpers import IDENTITY, FakeEmbedder, FakeSearchStore, FakeStore, axis, make_document

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("query_examples", ROOT / "scripts" / "query_examples.py")
qe = importlib.util.module_from_spec(spec)
sys.modules["query_examples"] = qe
spec.loader.exec_module(qe)

TOKEN = "k" * 40


def _client(transport=None):
    return httpx.AsyncClient(transport=transport or httpx.ASGITransport(app=app), base_url="http://estimator")


@pytest.fixture
def ingest_env(monkeypatch):
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("AUTH_MODE", "off")
    get_settings.cache_clear()
    docs = {d.id: d for d in (make_document("a"), make_document("b"))}
    store, embedder = FakeStore(), FakeEmbedder()
    app.dependency_overrides[router.get_vector_indexer] = lambda: VectorIndexer(store, docs.get, embedder, IDENTITY)
    yield list(docs.values()), store, embedder
    app.dependency_overrides.clear()


async def test_ingest_skips_the_literal_409_and_counts_new_and_existing(ingest_env):
    documents, store, _ = ingest_env
    async with _client() as client:
        first = await qe.ingest_all(client, documents, TOKEN)
        second = await qe.ingest_all(client, documents, TOKEN)
    assert (first["new"], first["existing"]) == (2, 0) and first["chunks"] == len(store.chunks) > 0
    assert (second["new"], second["existing"], second["chunks"]) == (0, 2, 0)


async def test_another_409_aborts_with_a_diagnosis_and_without_the_content(ingest_env):
    documents, *_ = ingest_env
    other = httpx.MockTransport(
        lambda r: httpx.Response(409, json={"error": "index_identity_mismatch", "detail": documents[0].content[:60]})
    )
    async with _client(other) as client:
        with pytest.raises(qe.ScriptError) as caught:
            await qe.ingest_all(client, documents, TOKEN)
    message = str(caught.value)
    assert "409" in message and "index_identity_mismatch" in message and documents[0].content[:30] not in message and "detail" not in message


async def test_a_409_with_a_different_detail_is_not_a_duplicate():
    odd = httpx.Response(409, json={"detail": "Document already ingested", "document_id": "7"})
    assert not qe.is_duplicate(odd) and not qe.is_duplicate(httpx.Response(409, json={"detail": "otra cosa", "document_id": 7}))
    assert qe.is_duplicate(httpx.Response(409, json={"detail": "Document already ingested", "document_id": 7}))


async def test_a_422_aborts(ingest_env):
    documents, *_ = ingest_env
    app.dependency_overrides[router.get_vector_indexer] = lambda: VectorIndexer(FakeStore(), {}.get, FakeEmbedder(), IDENTITY)
    async with _client() as client:
        with pytest.raises(qe.ScriptError, match="422"):
            await qe.ingest_all(client, documents, TOKEN)


async def test_without_an_ingestion_token_it_aborts_before_calling(monkeypatch):
    monkeypatch.setenv("INGESTION_SERVICE_TOKEN", "corto")
    get_settings.cache_clear()
    calls = []
    transport = httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200, json={}))
    async with _client(transport) as client:
        with pytest.raises(qe.ScriptError, match="INGESTION_SERVICE_TOKEN"):
            await qe.ingest_all(client, [make_document()], "corto")
    with pytest.raises(qe.ScriptError, match="INGESTION_SERVICE_TOKEN"):
        await qe.run(None)
    assert calls == []


def test_it_picks_one_document_per_source_with_the_highest_authority():
    signed, actual, other = make_document("x"), make_document("x"), make_document("y")
    meta = actual.metadata.model_copy(update={"authority": "actual"})
    actual = actual.model_copy(update={"id": "historical_budgets:ref-x:actual", "metadata": meta})
    picked = qe.pick_documents([signed, other, actual])
    assert [d.id for d in picked] == ["historical_budgets:ref-x:actual", other.id]


def test_the_format_has_id_distance_type_and_a_short_single_line():
    long = "línea uno\nlínea dos " + "x" * 300
    response = {"search_time_ms": 12, "results": [{"chunk_id": 7, "distance": 0.123456, "chunk_type": "project", "content": long}]}
    text = qe.format_query(1, "Ángulo", "consulta", response)
    header, line = text.splitlines()
    assert "[1]" in header and "Ángulo" in header and "consulta" in header and "search_time_ms=12" in header
    assert "chunk_id=7" in line and "distance=0.1235" in line and "chunk_type=project" in line
    preview = line.split("chunk_type=project ", 1)[1]
    assert len(preview) <= 120 and preview.endswith("…") and "\n" not in preview


async def test_the_full_flow_runs_in_process_and_writes_the_output(presidio_ready, ingest_env, monkeypatch, tmp_path, capsys):
    documents, *_ = ingest_env
    corpus = tmp_path / "docs"
    corpus.mkdir()
    (corpus / qe.CORPUS_FILE).write_text("\n".join(json.dumps(d.model_dump(mode="json")) for d in documents) + "\n", encoding="utf-8")
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(corpus))
    get_settings.cache_clear()
    store = FakeSearchStore([("project", axis(0)), ("budget_component", axis(1))])
    app.dependency_overrides[router.get_vector_searcher] = lambda: VectorSearcher(store, QueryEmbedder(axis(0)), IDENTITY)
    out = tmp_path / "salida.txt"
    # Ningún servidor accesible: usa la app en el mismo proceso.
    lines = await qe.run(out, candidates=("http://127.0.0.1:9",))
    assert lines[0] == "Modo: en proceso (ASGITransport)"
    text = out.read_text(encoding="utf-8")
    assert text in capsys.readouterr().out and "2 nuevos, 0 ya ingeridos" in text
    assert text.count("search_time_ms=") == len(qe.QUERIES) == 10 and "chunk_id=1 distance=0.0000" in text


async def test_without_a_reachable_server_it_uses_the_in_process_app():
    async with qe.connect("", ("http://127.0.0.1:9",)) as (client, mode):
        assert mode.startswith("en proceso")
        assert (await client.get("/health")).status_code == 200
    with pytest.raises(qe.ScriptError, match="ESTIMATOR_BASE_URL"):
        async with qe.connect("http://127.0.0.1:9"):
            pass


def test_a_remote_plain_http_base_url_is_rejected_before_connecting(monkeypatch):
    probes = []

    async def never(url):
        probes.append(url)
        return True

    monkeypatch.setattr(qe, "_responds", never)
    for bad in ("http://example.com", "ftp://localhost", "localhost:8000", "http://evil.localhost.example.com"):
        with pytest.raises(qe.ScriptError, match="https"):
            qe.check_base_url(bad)
    for good in ("https://example.com", "http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000", "http://ai_service:8000"):
        qe.check_base_url(good)

    async def attempt():
        async with qe.connect("http://example.com"):
            pass

    with pytest.raises(qe.ScriptError, match="https"):
        asyncio.run(attempt())
    assert probes == []


def test_the_diagnosis_prints_only_the_status_and_known_codes():
    leaky = httpx.Response(422, json={"error": "validation_error", "detail": "Ana Pérez, calle Mayor 1, ana@example.com"})
    assert qe.diagnose(leaky) == "HTTP 422 error=validation_error"
    free = httpx.Response(500, json={"error": "texto libre del documento", "detail": "secreto"})
    assert qe.diagnose(free) == "HTTP 500"
    dup = httpx.Response(409, json={"detail": "Document already ingested", "document_id": 7})
    assert qe.diagnose(dup) == "HTTP 409 detail=Document already ingested"
    assert qe.diagnose(httpx.Response(502, text="<html>")) == "HTTP 502 (cuerpo no JSON)"


def test_the_root_wrapper_runs_the_script():
    done = subprocess.run([sys.executable, "query_examples.py", "--help"], cwd=ROOT, capture_output=True, text=True, check=False, timeout=120)
    assert done.returncode == 0 and "--output" in done.stdout


async def test_every_search_asks_for_the_top_5():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"query": bodies[-1]["query"], "k": 5, "search_time_ms": 1, "results": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://x") as client:
        await qe.search_all(client, qe.QUERIES)
    assert len(bodies) == len(qe.QUERIES) == 10 and all(body["k"] == 5 for body in bodies)


def test_by_default_it_never_probes_the_network():
    assert qe.CANDIDATES == ()


def test_a_base_url_with_credentials_is_rejected_without_printing_them():
    for bad in ("https://usuario:secreto-largo@estimador.example", "https://estimador.example/?token=secreto-largo"):
        with pytest.raises(qe.ScriptError) as error:
            qe.check_base_url(bad)
        assert "secreto-largo" not in str(error.value)


def test_a_strange_error_body_is_reduced_to_the_status():
    assert qe.diagnose(httpx.Response(503, json={"error": {"code": "raro"}})) == "HTTP 503"


def test_a_search_blocked_by_the_detector_is_told_apart():
    response = httpx.Response(503, json={"error": "pii_unavailable", "detail": "texto del servidor"})
    assert qe.diagnose(response) == "HTTP 503 error=pii_unavailable"
