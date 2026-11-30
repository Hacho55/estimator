"""Piezas compartidas por los tests de la ingesta vectorial: un documento del corpus, un embedder falso y un almacén en memoria."""

from __future__ import annotations

import asyncio
import copy
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from app.schemas.embedding import EmbeddingBatch, EmbeddingIdentity
from app.schemas.ingestion import Document, DocumentMetadata

IDENTITY = EmbeddingIdentity(model="openrouter/openai/text-embedding-3-small", dimensions=1536)

_CONTENT = (
    "App móvil de gestión de citas.\n"
    "Sector: salud. Tipo de proyecto: movil.\n"
    "Cliente: Cadena de clínicas con decenas de centros.\n"
    "Desarrollo de una aplicación móvil para gestión de citas.\n"
    "Fase Diseño: Flujos y prototipo de la app (ux_ui).\n"
    "Fase Backend: API móvil (backend), Notificaciones push (backend).\n"
    "Fase Calidad: Pruebas en dispositivos (qa).\n"
    "Riesgos: Disponibilidad limitada del equipo del cliente.\n"
    "Suposiciones: Una única divisa (EUR)."
)


def make_document(uid: str = "t1") -> Document:
    """Documento válido con la forma del histórico (``historical_budgets:ref-…:signed``)."""
    return Document(
        id=f"historical_budgets:ref-{uid}:signed",
        content=_CONTENT,
        metadata=DocumentMetadata(
            source_name="historical_budgets", source_location="historical_budgets", layer="rag", access_level="confidential",
            contains_pii=True, catalog_version="1.0.0", source_id=f"ref-{uid}", authority="signed", title="App móvil de gestión de citas",
            sector="salud", project_type="movil", ingested_at=datetime(2026, 11, 29, tzinfo=UTC), parser_name="budget_json",
            parser_version="budgets-1", pseudonymized=True,
            extra={"hours_by_phase": {"Diseño": 40, "Backend": 120, "Calidad": 30}},
        ),
    )


class FakeEmbedder:
    """``embed_many`` falso: cuenta llamadas, puede esperar o fallar."""

    def __init__(self, *, fail: bool = False, delay: float = 0.0, identity: EmbeddingIdentity = IDENTITY) -> None:
        self.calls: list[list[str]] = []
        self.fail, self.delay, self.identity = fail, delay, identity

    async def __call__(self, texts: list[str]) -> EmbeddingBatch:
        self.calls.append(list(texts))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("el proveedor falló")
        return EmbeddingBatch(
            identity=self.identity, vectors=[[0.01 * (i + 1)] * self.identity.dimensions for i, _ in enumerate(texts)],
            input_tokens=len(texts), cost_usd=0.0, calls=1, latency_ms=1.0,
        )


class FakeStore:
    """Almacén en memoria con commit y rollback reales (copia del estado al abrir) y un bloqueo que serializa las ingestas."""

    dimensions = 1536

    def __init__(self) -> None:
        self.documents: dict[str, int] = {}
        self.chunks: list[dict] = []
        self._next_id = 1
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(self):
        snapshot = copy.deepcopy((self.documents, self.chunks, self._next_id))
        tx = _FakeTransaction(self)
        try:
            yield tx
        except BaseException:
            self.documents, self.chunks, self._next_id = snapshot
            raise
        finally:
            tx.release()

    async def find_document_id(self, source_path: str) -> int | None:
        return self.documents.get(source_path)


class _FakeTransaction:
    def __init__(self, store: FakeStore) -> None:
        self._store = store
        self._held = False
        self.dimensions = store.dimensions

    async def lock_for_ingest(self) -> None:
        await self._store._lock.acquire()
        self._held = True

    def release(self) -> None:
        if self._held:
            self._store._lock.release()
            self._held = False

    async def find_document_id(self, source_path: str) -> int | None:
        return self._store.documents.get(source_path)

    async def index_fingerprints(self):
        distinct: list = []
        for chunk in self._store.chunks:
            if (found := chunk["metadata"].get("index")) not in distinct:
                distinct.append(found)
        return distinct

    async def insert_document(self, source_path, document_type, metadata):
        if source_path in self._store.documents:
            return None
        document_id = self._store._next_id
        self._store._next_id += 1
        self._store.documents[source_path] = document_id
        return document_id

    async def add_chunks(self, document_id, rows):
        self._store.chunks += [{**row, "document_id": document_id} for row in rows]
