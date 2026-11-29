"""Estrategias que no llaman a ningún modelo. Las de pago (semántica, proposicional, contextual, temas) llegan en F5."""

from __future__ import annotations

from app.rag.chunking import splitting
from app.rag.chunking.base import OVERSIZED_TOKENS, Chunker, Draft
from app.rag.chunking.source import Block, RenderOptions, SourceDocument
from app.rag.tokens import count_tokens
from app.schemas.chunking import Chunk

SIZE_TOKENS = 512
OVERLAP_TOKENS = 80
SPLIT_OVERLAP_TOKENS = 80
SENTENCE_WINDOW = 2
TURN_WINDOW_TOKENS = 512
TURN_OVERLAP = 1


class WholeChunker(Chunker):
    """El documento entero. Base de «proyectos parecidos»: nuestros presupuestos caben y hablan de una sola cosa."""

    name = "whole"

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        chunk = self.add(draft, source, source.body, level="document", part=0, suffix="doc")
        draft.oversized += chunk.token_count > OVERSIZED_TOKENS


class StructuralChunker(Chunker):
    """Una unidad del documento (fase, sección, turno) = un chunk con la cabecera del padre."""

    name = "structural"

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        self.add_blocks(draft, source)

    def add_blocks(self, draft: Draft, source: SourceDocument, *, parent: Chunk | None = None) -> None:
        for number, block in enumerate(source.blocks):
            self._add_block(draft, source, block, number, parent)

    def _add_block(self, draft: Draft, source: SourceDocument, block: Block, number: int, parent: Chunk | None) -> None:
        level = "child" if parent is not None else ("component" if block.component else "part")
        common = {"blocks": [block], "part": number, "parent": parent.chunk_id if parent is not None else None}
        if count_tokens(self.render(source, block.text)) <= OVERSIZED_TOKENS:
            self.add(draft, source, block.text, level=level, suffix=f"b{number}", **common)
            return
        # Anormalmente larga: se parte con la recursiva, repitiendo la cabecera, y queda marcada.
        draft.oversized += 1
        size = self.body_budget(source, OVERSIZED_TOKENS)
        for index, (a, b) in enumerate(splitting.recursive_spans(block.text, size, min(SPLIT_OVERLAP_TOKENS, size - 1))):
            self.add(draft, source, block.text[a:b], level=level, suffix=f"b{number}.{index}", split=True, **common)


class HierarchicalChunker(StructuralChunker):
    """Dos niveles: hijos (unidades) que apuntan a su padre (el documento). Qué nivel se devuelve lo decide la búsqueda."""

    name = "hierarchical"

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        parent = self.add(draft, source, source.body, level="parent", part=0, suffix="doc")
        draft.oversized += parent.token_count > OVERSIZED_TOKENS
        self.add_blocks(draft, source, parent=parent)


class _Sized(Chunker):
    def __init__(self, options: RenderOptions | None = None, *, size: int = SIZE_TOKENS) -> None:
        super().__init__(options)
        self.size = size

    def _spans(self, source: SourceDocument) -> list[splitting.Span]:
        raise NotImplementedError

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        for part, (start, end) in enumerate(self._spans(source)):
            if source.body[start:end].strip():
                self.add(
                    draft, source, source.body[start:end], level="part", part=part, suffix=f"p{part}",
                    blocks=source.blocks_between(start, end),
                )


class FixedChunker(_Sized):
    """Ventana de tokens a ciegas. Línea base. ``step < size`` es una ventana deslizante."""

    name = "fixed"

    def __init__(self, options: RenderOptions | None = None, *, size: int = SIZE_TOKENS, step: int | None = None) -> None:
        super().__init__(options, size=size)
        self.step = step if step is not None else size - min(OVERLAP_TOKENS, size // 4)
        if not 1 <= self.step <= size:
            raise ValueError("hace falta 1 <= step <= size")

    @property
    def params(self) -> str:
        return f"{self.size}.{self.step}"

    def _spans(self, source: SourceDocument) -> list[splitting.Span]:
        size = self.body_budget(source, self.size)
        return splitting.fixed_spans(source.body, size, max(1, size - (self.size - self.step)))


class RecursiveChunker(_Sized):
    """Corta por el separador más fuerte que quepa. Punto de partida para texto humano largo."""

    name = "recursive"

    def __init__(self, options: RenderOptions | None = None, *, size: int = SIZE_TOKENS, overlap: int | None = None) -> None:
        super().__init__(options, size=size)
        self.overlap = overlap if overlap is not None else min(OVERLAP_TOKENS, size // 4)
        if not 0 <= self.overlap < size:
            raise ValueError("hace falta 0 <= overlap < size")

    @property
    def params(self) -> str:
        return f"{self.size}.{self.overlap}"

    def _spans(self, source: SourceDocument) -> list[splitting.Span]:
        size = self.body_budget(source, self.size)
        return splitting.recursive_spans(source.body, size, min(self.overlap, size - 1))


class SentenceWindowChunker(Chunker):
    """Indexa cada frase y devuelve sus vecinas. Muchos huérfanos: sirve para enseñar la trampa del score alto."""

    name = "sentence_window"

    def __init__(self, options: RenderOptions | None = None, *, window: int = SENTENCE_WINDOW) -> None:
        super().__init__(options)
        if window < 0:
            raise ValueError("window no puede ser negativa")
        self.window = window

    @property
    def params(self) -> str:
        return f"{self.window}"

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        part = 0
        for block in source.blocks:
            found = splitting.sentences(block.text)
            for i, sentence in enumerate(found):
                around = " ".join(found[max(0, i - self.window) : i + self.window + 1])
                self.add(draft, source, sentence, level="sentence", part=part, suffix=f"s{part}", blocks=[block], return_body=around)
                part += 1


class BlockWindowChunker(Chunker):
    """Ventana de bloques contiguos (turnos de una reunión) hasta llenar el tamaño: un turno suelto no es un chunk."""

    name = "block_window"

    def __init__(self, options: RenderOptions | None = None, *, size: int = TURN_WINDOW_TOKENS, overlap: int = TURN_OVERLAP) -> None:
        super().__init__(options)
        if size < 1 or overlap < 0:
            raise ValueError("size debe ser positivo y overlap no negativo")
        self.size, self.overlap = size, overlap

    @property
    def params(self) -> str:
        return f"{self.size}.{self.overlap}"

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        size, start, part = self.body_budget(source, self.size), 0, 0
        while start < len(source.blocks):
            end = start + 1
            while end < len(source.blocks) and count_tokens(_join(source.blocks[start : end + 1])) <= size:
                end += 1
            part = self._add_window(draft, source, source.blocks[start:end], size, part)
            if end == len(source.blocks):
                return
            start = max(end - self.overlap, start + 1)

    def _add_window(self, draft: Draft, source: SourceDocument, blocks: tuple[Block, ...], size: int, part: int) -> int:
        body = _join(blocks)
        fits = count_tokens(body) <= size
        spans = [(0, len(body))] if fits else splitting.recursive_spans(body, size, min(SPLIT_OVERLAP_TOKENS, size // 4))
        draft.oversized += not fits
        for start, end in spans:  # Solo se parte un bloque único que no cabe: la ventana no se llena con más.
            self.add(draft, source, body[start:end], level="part", part=part, suffix=f"w{part}", blocks=blocks, split=not fits)
            part += 1
        return part


def _join(blocks: tuple[Block, ...]) -> str:
    return "\n".join(block.text for block in blocks)
