"""Embeddings (sesión 7, F2): similitud, lotes contra un proxy falso, caché de vectores y su olvido."""

from __future__ import annotations

import json
import math
import re
from types import SimpleNamespace

import httpx
import pytest
from openai import RateLimitError
from pydantic import ValidationError

from app.config import get_settings
from app.domain import similarity
from app.errors import EmbeddingInputError, InvalidEmbeddingsError, LLMUnavailableError
from app.ingestion.pii import Pseudonymizer, forget_subject
from app.persistence.repositories import InMemoryMappingStore
from app.rag.chunking import registry
from app.rag.chunking.source import build_sources
from app.rag.embedding.cache import StaleCorpus, VectorCache, cache_dir, vector_key
from app.rag.embedding.embedder import Embedder, IdentityMismatch
from app.schemas.embedding import EmbeddedChunk, EmbeddingBatch, EmbeddingIdentity
from app.services import llm_client
from app.state import semantic_cache
from tests.test_chunking import budget, corpus

DIMS = 8


def unit(seed: int, dims: int = DIMS) -> list[float]:
    return similarity.normalize([math.sin(seed + i + 1) for i in range(dims)])


class FakeEmbeddings:
    """Proxy falso: responde desordenado, como permite la API, y apunta cada petición."""

    def __init__(self, *, dims: int = DIMS, cost: str | None = "0.001", mutate=None, fail: Exception | None = None, served=lambda: "m") -> None:
        self.dims, self.cost, self.mutate, self.fail, self.served = dims, cost, mutate, fail, served
        self.calls: list[dict] = []

    async def post(self, path, *, cast_to, body):
        assert path == "/embeddings" and cast_to is httpx.Response
        kwargs = body
        self.calls.append(kwargs)
        if self.fail is not None:
            raise self.fail
        dims = kwargs.get("dimensions") or self.dims
        data = [SimpleNamespace(index=i, embedding=unit(len(text), dims)) for i, text in enumerate(kwargs["input"])][::-1]
        if self.mutate:
            data = self.mutate(data)
        payload = {
            "object": "list", "model": self.served(), "usage": {"prompt_tokens": 10 * len(kwargs["input"]), "total_tokens": 1},
            "data": [{"object": "embedding", "index": d.index, "embedding": d.embedding} for d in data],
        }
        headers = {"x-litellm-response-cost": self.cost} if self.cost else {}
        return httpx.Response(200, json=payload, headers=headers)


@pytest.fixture
def proxy(monkeypatch):
    def install(**kwargs) -> FakeEmbeddings:
        fake = FakeEmbeddings(**kwargs)
        monkeypatch.setattr(llm_client.embedding_client, "post", fake.post)
        monkeypatch.setattr(get_settings(), "EMBEDDING_DIMS", DIMS)
        return fake

    return install


# ----------------------------------------------------------------------------- similitud


def test_the_three_metrics_agree_on_unit_vectors() -> None:
    a, b = unit(1), unit(5)
    cosine = similarity.cosine_similarity(a, b)
    assert similarity.dot_product(a, b) == pytest.approx(cosine)
    assert similarity.euclidean_distance(a, b) ** 2 == pytest.approx(2 - 2 * cosine)
    assert similarity.cosine_similarity(a, a) == pytest.approx(1) and similarity.cosine_similarity(a, [-x for x in a]) == pytest.approx(-1)


@pytest.mark.parametrize("metric", [similarity.cosine_similarity, similarity.dot_product, similarity.euclidean_distance])
def test_different_dimensions_are_an_error_never_a_number(metric) -> None:
    with pytest.raises(similarity.VectorError):
        metric(unit(1), unit(1)[:4])


@pytest.mark.parametrize("bad", [[0.0] * DIMS, [math.nan] * DIMS, [math.inf] * DIMS])
def test_null_or_not_finite_vectors_are_an_error(bad) -> None:
    for call in (lambda: similarity.cosine_similarity(bad, unit(1)), lambda: similarity.normalize(bad)):
        with pytest.raises(similarity.VectorError):
            call()


def test_empty_or_not_finite_vectors_are_an_error_in_every_metric() -> None:
    for metric in (similarity.cosine_similarity, similarity.dot_product, similarity.euclidean_distance):
        for a, b in (([], []), ([math.nan], [1.0]), ([1.0], [math.inf])):
            with pytest.raises(similarity.VectorError):
                metric(a, b)
    assert similarity.dot_product([1.0, 0.0], [0.0, 1.0]) == 0.0 and similarity.euclidean_distance([1.0], [1.0]) == 0.0


def test_truncating_renormalizes() -> None:
    cut = similarity.truncate(unit(3), 4)
    assert len(cut) == 4 and similarity.is_unit(cut) and not similarity.is_unit(unit(3)[:4])
    with pytest.raises(similarity.VectorError):
        similarity.truncate(unit(3), DIMS + 1)


def test_the_semantic_cache_skips_and_logs_what_it_cannot_compare(monkeypatch) -> None:
    events = []
    monkeypatch.setattr(semantic_cache, "log_event", lambda name, **kw: events.append(name))
    entry = SimpleNamespace(bucket="b", vector=unit(1, 4), expires_at=math.inf, content="x", model="m", finish_reason="stop", entry_id="e")
    monkeypatch.setattr(semantic_cache, "_memory", [entry])
    assert semantic_cache._memory_lookup("b", unit(1), 0.0) is None and events == ["semantic_cache_incomparable"]


# ----------------------------------------------------------------------------- lotes


async def test_vectors_come_back_in_input_order_even_if_the_proxy_shuffles_them(proxy) -> None:
    fake = proxy()
    texts = ["a" * n for n in (5, 1, 9, 3)]
    batch = await llm_client.embed_many(texts)
    assert [v[0] for v in batch.vectors] == pytest.approx([unit(len(t))[0] for t in texts])
    assert (batch.input_tokens, batch.calls, batch.cost_usd, batch.identity.dimensions) == (40, 1, 0.001, DIMS)
    assert fake.calls[0]["model"] == get_settings().EMBEDDING_MODEL and "dimensions" not in fake.calls[0]


async def test_batches_by_count_and_by_tokens(proxy, monkeypatch) -> None:
    fake = proxy()
    batch = await llm_client.embed_many([f"texto {n}" for n in range(250)])
    assert [len(c["input"]) for c in fake.calls] == [100, 100, 50] and batch.calls == 3 and batch.cost_usd == pytest.approx(0.003)
    fake.calls.clear()
    monkeypatch.setattr(llm_client, "MAX_EMBEDDING_BATCH_TOKENS", 5)
    monkeypatch.setattr(llm_client, "count_embedding_tokens", lambda text: int(text))
    await llm_client.embed_many(["2", "3", "1", "5"])
    assert [c["input"] for c in fake.calls] == [["2", "3"], ["1"], ["5"]]  # Justo el límite cabe.


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data[1:],  # Falta uno.
        lambda data: [*data[:-1], data[0]],  # Uno repetido.
        lambda data: [*data, data[0]],  # Están todos y sobra uno.
        lambda data: [SimpleNamespace(index=d.index, embedding=None) for d in data],  # Sin vector.
        lambda data: [SimpleNamespace(index=d.index, embedding=d.embedding[:4] if d.index else d.embedding) for d in data],  # Otra dimensión.
        lambda data: [SimpleNamespace(index=d.index, embedding=[2 * x for x in d.embedding]) for d in data],  # Sin normalizar.
        lambda data: [],
    ],
)
async def test_a_wrong_answer_is_an_error_and_never_a_shifted_vector(proxy, mutate) -> None:
    proxy(mutate=mutate)
    with pytest.raises(InvalidEmbeddingsError):
        await llm_client.embed_many(["uno", "dos", "tres"])


async def test_another_dimension_than_configured_is_rejected(proxy, monkeypatch) -> None:
    proxy()
    monkeypatch.setattr(get_settings(), "EMBEDDING_DIMS", DIMS + 1)
    with pytest.raises(InvalidEmbeddingsError):
        await llm_client.embed_many(["uno"])
    assert (await llm_client.embed_many(["uno"], dimensions=4)).identity.dimensions == 4
    assert (await llm_client.embed_many(["uno"], model="otro/modelo")).identity == EmbeddingIdentity(model="otro/modelo", dimensions=DIMS)


async def test_texts_that_do_not_fit_fail_before_paying(proxy) -> None:
    fake = proxy()
    for bad in ("", "   ", "palabra " * 9000):
        with pytest.raises(EmbeddingInputError):
            await llm_client.embed_many(["bueno", bad])
    assert fake.calls == []
    assert (await llm_client.embed_many([])).vectors == []


@pytest.mark.parametrize("cost", [None, "NaN", "inf", "-1", "gratis"])
async def test_an_unknown_cost_is_not_invented(proxy, cost) -> None:
    proxy(cost=cost)
    assert (await llm_client.embed_many(["uno"])).cost_usd is None


async def test_a_bad_batch_stops_before_paying_the_next(proxy) -> None:
    fake = proxy(mutate=lambda data: [SimpleNamespace(index=d.index, embedding=[2 * x for x in d.embedding]) for d in data])
    with pytest.raises(InvalidEmbeddingsError):
        await llm_client.embed_many([f"texto {n}" for n in range(250)])
    assert len(fake.calls) == 1


async def test_batches_served_by_different_models_are_rejected(proxy) -> None:
    names = iter(["a", "b"])
    proxy(served=lambda: next(names))
    with pytest.raises(InvalidEmbeddingsError, match="modelos distintos"):
        await llm_client.embed_many([f"texto {n}" for n in range(150)])


async def test_provider_errors_do_not_repeat_the_text_and_are_not_retried_here(proxy, caplog) -> None:
    secret = "texto confidencial del cliente"
    request = httpx.Request("POST", "http://proxy")
    fake = proxy(fail=RateLimitError(f"demasiadas peticiones: {secret}", response=httpx.Response(429, request=request), body=None))
    with pytest.raises(LLMUnavailableError) as error:
        await llm_client.embed_many([secret])
    assert secret not in error.value.message and error.value.__cause__ is None and secret not in caplog.text
    assert len(fake.calls) == 1  # Los reintentos son del SDK: un solo nivel.


async def test_a_single_text_uses_the_same_checks(proxy) -> None:
    proxy()
    assert await llm_client.embed("hola") == pytest.approx(unit(4))


# ----------------------------------------------------------------------------- caché y embedder

IDENTITY = EmbeddingIdentity(model="m", dimensions=DIMS)


def chunks():
    return registry.build("structural").chunk(build_sources(corpus())).chunks


def counting(identity: EmbeddingIdentity = IDENTITY):
    seen: list[list[str]] = []

    async def embed_many(texts: list[str]) -> EmbeddingBatch:
        seen.append(texts)
        return EmbeddingBatch(identity=identity, vectors=[unit(len(t)) for t in texts], input_tokens=len(texts), cost_usd=0.5, calls=1, latency_ms=1)

    return embed_many, seen


async def test_repeated_texts_are_embedded_once_and_the_second_run_is_free(tmp_path) -> None:
    embed_many, seen = counting()
    many = chunks()
    first = await Embedder(embed_many, IDENTITY, cache=VectorCache(tmp_path)).embed([*many, *many])
    assert len(seen[0]) == len({c.text for c in many}) == first.embedded and len(first.chunks) == 2 * len(many)
    second = await Embedder(embed_many, IDENTITY, cache=VectorCache(tmp_path)).embed(many)
    assert len(seen) == 1 and (second.embedded, second.cached, second.cost_usd, second.calls) == (0, first.embedded, 0.0, 0)
    for a, b in zip(first.chunks, second.chunks, strict=False):
        assert a.chunk == b.chunk and b.embedding == pytest.approx(a.embedding, abs=1e-6)


async def test_another_model_or_dimension_never_reuses_a_vector(tmp_path) -> None:
    cache = VectorCache(tmp_path)
    embed_many, _ = counting()
    await Embedder(embed_many, IDENTITY, cache=cache).embed(chunks())
    text = chunks()[0].text
    assert cache.get(IDENTITY, [text])
    for other in (EmbeddingIdentity(model="otro", dimensions=DIMS), EmbeddingIdentity(model="m", dimensions=DIMS + 1)):
        assert cache.get(other, [text]) == {}


async def test_vectors_of_another_identity_are_neither_returned_nor_stored(tmp_path) -> None:
    cache = VectorCache(tmp_path)
    embed_many, _ = counting(EmbeddingIdentity(model="otro", dimensions=DIMS))
    with pytest.raises(IdentityMismatch):
        await Embedder(embed_many, IDENTITY, cache=cache).embed(chunks())
    assert cache.count() == 0


async def test_the_cache_stores_no_text_and_prunes_what_nobody_uses(tmp_path) -> None:
    cache = VectorCache(tmp_path)
    embed_many, _ = counting()
    many = chunks()
    await Embedder(embed_many, IDENTITY, cache=cache).embed(many)
    raw = cache.path.read_bytes()
    assert b"Prototipo" not in raw and b"Sector" not in raw
    removed = cache.prune(vector_key(IDENTITY, c.text) for c in many if c.metadata.kind == "budget")
    assert removed and cache.count() == len({c.text for c in many if c.metadata.kind == "budget"})


async def test_forgetting_an_original_deletes_its_vectors_even_if_shared(tmp_path) -> None:
    cache = VectorCache(tmp_path)
    embed_many, _ = counting()
    twins = [budget(f"s:{n}:signed", source_id=f"ref-00000000000{n}") for n in (1, 2)]
    many = registry.build("whole").chunk(build_sources(twins)).chunks
    await Embedder(embed_many, IDENTITY, cache=cache).embed(many)
    assert cache.count() == 1  # Mismo texto: un solo vector.
    assert cache.forget_sources(["ref-000000000001"], dry_run=True) == 1 and cache.count() == 1
    key = vector_key(IDENTITY, many[0].text).encode()
    assert key in cache.path.read_bytes()
    assert cache.forget_sources(["ref-000000000001"]) == 1 and cache.count() == 0
    assert key not in cache.path.read_bytes()  # Tampoco en páginas libres.
    assert cache.forget_sources(["ref-000000000001"]) == 0 and cache.forget_sources([]) == 0


async def test_a_vector_remembers_its_owners_after_they_are_gone(tmp_path) -> None:
    """Dos originales comparten vector; aunque uno desaparezca del corpus, su olvido lo alcanza. También si llegó por caché."""
    cache = VectorCache(tmp_path)
    embed_many, seen = counting()
    for n in (1, 2):
        one = registry.build("whole").chunk(build_sources([budget(f"s:{n}:signed", source_id=f"ref-00000000000{n}")])).chunks
        await Embedder(embed_many, IDENTITY, cache=cache).embed(one)
    assert len(seen) == 1
    assert cache.prune([vector_key(IDENTITY, one[0].text)]) == 0  # El vector sigue vigente para el segundo.
    assert cache.forget_sources(["ref-000000000001"]) == 1 and cache.count() == 0


@pytest.mark.parametrize("first_run", [False, True])
async def test_a_forget_during_the_call_discards_the_late_vectors(tmp_path, first_run) -> None:
    cache = VectorCache(tmp_path)
    embed_many, _ = counting()
    if not first_run:
        await Embedder(embed_many, IDENTITY, cache=cache).embed(chunks())
    late = registry.build("whole").chunk(build_sources([budget()])).chunks

    async def forgets_meanwhile(texts):
        cache.forget_sources([late[0].metadata.source_id])
        return await embed_many(texts)

    with pytest.raises(StaleCorpus):
        await Embedder(forgets_meanwhile, IDENTITY, cache=cache).embed(late)
    assert cache.get(IDENTITY, [late[0].text]) == {}


async def test_a_failed_call_leaves_nothing_to_forget_and_a_preview_creates_nothing(tmp_path) -> None:
    cache = VectorCache(tmp_path / "nueva")

    async def fails(_texts):
        raise LLMUnavailableError("caído")

    with pytest.raises(LLMUnavailableError):
        await Embedder(fails, IDENTITY, cache=cache).embed(chunks())
    assert cache.forget_sources([chunks()[0].metadata.source_id], dry_run=True) == 0 and not cache.path.exists()
    cache.path.parent.mkdir(parents=True)
    cache.path.touch()
    assert cache.forget_sources(["x"], dry_run=True) == 0 and cache.path.read_bytes() == b""


def test_vectors_must_measure_what_their_identity_says() -> None:
    with pytest.raises(ValidationError):
        EmbeddingBatch(identity=IDENTITY, vectors=[unit(1, 4)], input_tokens=1, cost_usd=0, calls=1, latency_ms=1)
    with pytest.raises(ValidationError):
        EmbeddedChunk(chunk=chunks()[0], identity=IDENTITY, embedding=unit(1, 4))


class PersistentStore(InMemoryMappingStore):
    persistent = True


@pytest.mark.parametrize("skip_documents", [False, True])
async def test_the_right_to_be_forgotten_reaches_the_vectors(tmp_path, monkeypatch, skip_documents) -> None:
    documents = tmp_path / "ingestion" / "documents"
    documents.mkdir(parents=True)
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(documents))
    get_settings.cache_clear()
    name = "Laura Fernández"
    store = PersistentStore()

    def analyze(text: str):
        return [SimpleNamespace(entity_type="PERSON", start=m.start(), end=m.end(), score=0.9) for m in re.finditer(name, text)]

    target, other = budget("s:1:signed", source_id="ref-000000000001"), budget("s:2:signed", source_id="ref-000000000002")
    other.content = other.content.replace("idioma", "país")
    target.content = target.content.replace("Retrasos.", f"Depende de {name}.")
    target.content = Pseudonymizer(store, analyzer=analyze).apply(target.content, source_name="s", source_id="ref-000000000001").text
    (documents / "s.jsonl").write_text("".join(d.model_dump_json() + "\n" for d in (target, other)), encoding="utf-8")
    cache = VectorCache(cache_dir(documents))
    embed_many, _ = counting()
    await Embedder(embed_many, IDENTITY, cache=cache).embed(registry.build("whole").chunk(build_sources([target, other])).chunks)
    assert cache.count() == 2
    options = {"store": store, "operator": "dpo", "skip_documents": skip_documents}
    preview = forget_subject([name], dry_run=True, **options)
    assert preview.vectors_removed == 1 and cache.count() == 2
    report = forget_subject([name], **options)
    assert report.vectors_removed == 1 and report.mappings_deleted == 1 and cache.count() == 1
    assert json.loads(json.dumps(report.vectors_removed)) == 1
