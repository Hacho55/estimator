"""Cliente del trace de la sesión 9 (``scripts/trace_s09.py``) con el modelo y el servidor simulados."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from app.schemas.embedding import EmbeddingBatch, EmbeddingIdentity
from scripts import trace_s09 as trace

TEXT = "Reunión con Rubén. " + "x" * 2500  # Más largo que el límite de /search.


def _result(chunk_id: int) -> dict:
    return {"chunk_id": chunk_id, "document_id": 1, "chunk_type": "project", "content": "c", "distance": 0.4,
            "metadata": {"title": "t", "sector": "retail", "component": None, "hours": 10.0}}


def _patch(monkeypatch, *, engine: str = "presidio", results: int = 5, probe_results: int | None = None) -> tuple[list[dict], list[list[str]]]:
    requests: list[dict] = []
    embedded: list[list[str]] = []

    def found(k: int) -> int:
        return results if k == trace.K or probe_results is None else probe_results

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        if len(body["query"]) > trace.QUERY_LIMIT:
            return httpx.Response(422, json={"error": "validation_error", "detail": "query: too long"})
        return httpx.Response(200, json={"query": body["query"], "k": body["k"], "search_time_ms": 1,
                                         "results": [_result(n) for n in range(min(found(body["k"]), body["k"]))]})

    @asynccontextmanager
    async def fake_connect(base_url: str = ""):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test") as client:
            yield client, "simulado"

    async def fake_embed_many(texts: list[str]) -> EmbeddingBatch:
        embedded.append(texts)
        return EmbeddingBatch(identity=EmbeddingIdentity(model="m", dimensions=3), vectors=[[0.6, 0.0, 0.8]],
                              input_tokens=7, calls=1, latency_ms=1.0)

    monkeypatch.setattr(trace, "connect", fake_connect)
    monkeypatch.setattr(trace, "redact_pii", lambda text: (text.replace("Rubén", "<PERSONA>"), ["PERSON"], engine))
    monkeypatch.setattr(trace.llm_client, "embed_many", fake_embed_many)
    return requests, embedded


def test_trace_sends_full_text_then_the_contract_cut_and_the_probe(monkeypatch, tmp_path):
    requests, embedded = _patch(monkeypatch)
    source = tmp_path / "reunion.txt"
    source.write_text(TEXT, encoding="utf-8")
    output = tmp_path / "out.json"

    result = asyncio.run(trace.run(source, output, probe_k=50))

    assert embedded == [[TEXT.replace("Rubén", "<PERSONA>")]]  # Paso 1: la transcripción entera, tachada.
    assert requests == [
        {"query": TEXT, "k": 5},
        {"query": TEXT[: trace.QUERY_LIMIT], "k": 5},
        {"query": TEXT[: trace.QUERY_LIMIT], "k": 50},
    ]
    assert result["transcript"] == "reunion.txt"  # Fuera del repo: solo el nombre, sin ruta local.
    assert result["step1_embedding"]["norm"] == 1.0
    assert result["step2_search_full"]["status"] == 422
    assert [row["rank"] for row in result["probe_top50"]] == [1, 2, 3, 4, 5]
    assert json.loads(output.read_text(encoding="utf-8")) == result


def test_trace_refuses_to_embed_without_presidio(monkeypatch, tmp_path):
    requests, embedded = _patch(monkeypatch, engine="regex")
    source = tmp_path / "reunion.txt"
    source.write_text(TEXT, encoding="utf-8")

    with pytest.raises(trace.ScriptError, match="Presidio"):
        asyncio.run(trace.run(source, None))
    assert embedded == [] and requests == []


def test_trace_does_not_overwrite_the_evidence_without_results(monkeypatch, tmp_path):
    _patch(monkeypatch, results=0)
    source = tmp_path / "reunion.txt"
    source.write_text(TEXT, encoding="utf-8")
    output = tmp_path / "out.json"
    output.write_text("evidencia anterior", encoding="utf-8")

    with pytest.raises(trace.ScriptError, match="sin resultados"):
        asyncio.run(trace.run(source, output, probe_k=50))
    assert output.read_text(encoding="utf-8") == "evidencia anterior"


def test_trace_does_not_overwrite_the_evidence_with_an_empty_probe(monkeypatch, tmp_path):
    _patch(monkeypatch, probe_results=0)
    source = tmp_path / "reunion.txt"
    source.write_text(TEXT, encoding="utf-8")
    output = tmp_path / "out.json"
    output.write_text("evidencia anterior", encoding="utf-8")

    with pytest.raises(trace.ScriptError, match="sondeo"):
        asyncio.run(trace.run(source, output, probe_k=50))
    assert output.read_text(encoding="utf-8") == "evidencia anterior"
