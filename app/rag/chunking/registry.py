"""Qué estrategias hay y cuál toca a cada tipo de documento. El tipo lo da el catálogo, no quien llama ni un agente."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from app.rag.chunking.base import Chunker
from app.rag.chunking.model_strategies import ContextualChunker, PropositionalChunker, SemanticChunker, TopicChunker
from app.rag.chunking.source import RenderOptions, SourceDocument
from app.rag.chunking.strategies import (
    BlockWindowChunker,
    FixedChunker,
    HierarchicalChunker,
    RecursiveChunker,
    SentenceWindowChunker,
    StructuralChunker,
    TopicTilingChunker,
    WholeChunker,
)
from app.schemas.chunking import ChunkingResult, DocumentKind

STRATEGIES: dict[str, Callable[..., Chunker]] = {
    cls.name: cls
    for cls in (
        WholeChunker, StructuralChunker, HierarchicalChunker, FixedChunker, RecursiveChunker, SentenceWindowChunker, BlockWindowChunker,
        TopicTilingChunker, TopicChunker, SemanticChunker, PropositionalChunker, ContextualChunker,
    )
}

# La primera es la del índice por defecto; las demás responden a otra tarea (plan de la sesión 7, D-7.1 y D-7.3).
STRATEGY_BY_KIND: dict[DocumentKind, tuple[str, ...]] = {
    "budget": ("whole", "structural"),  # Proyectos parecidos · componentes.
    "meeting": ("block_window",),
    "sections": ("structural",),
    "pages": ("recursive",),
}


# Qué modelo necesita cada estrategia de pago. Se pasa al construirla.
NEEDS: dict[str, str] = {"topic": "embed_many", "semantic": "embed_many", "propositional": "ask", "contextual": "ask"}


class MissingModel(ValueError):
    """Estrategia de pago sin el modelo que necesita."""


class UnknownStrategy(ValueError):
    """Nombre que no está en el registro."""


def build(name: str, options: RenderOptions | None = None, **params: Any) -> Chunker:
    factory = STRATEGIES.get(name)
    if factory is None:
        raise UnknownStrategy(f"estrategia desconocida '{name}'; hay: {', '.join(sorted(STRATEGIES))}")
    if (needed := NEEDS.get(name)) is not None:
        if needed not in params:
            raise MissingModel(f"'{name}' llama a un modelo: pásale {needed}")
        return factory(params.pop(needed), options, **params)
    return factory(options, **params)


def chunk_by_kind(sources: Iterable[SourceDocument], options: RenderOptions | None = None) -> list[ChunkingResult]:
    """Trocea un lote mixto: cada documento, con las estrategias declaradas para su tipo. Un resultado por estrategia."""
    grouped: dict[str, list[SourceDocument]] = {}
    for source in sources:
        for name in STRATEGY_BY_KIND[source.kind]:
            grouped.setdefault(name, []).append(source)
    return [build(name, options).chunk(group) for name, group in grouped.items()]


def free_strategies() -> list[str]:
    """Las que se pueden lanzar sin pedirlas por su nombre. Una de pago nunca entra en un «todas»."""
    return [name for name, factory in STRATEGIES.items() if not factory.paid]
