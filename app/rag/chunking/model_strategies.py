"""Estrategias que llaman a un modelo al trocear. Nunca se ejecutan sin pedirlas por su nombre y con un tope de unidades.

El modelo se inyecta (``EmbedMany``, ``Ask``): este paquete no conoce el cliente. Un fallo no tira el lote, pero se cuenta en
``degraded``: un chunk sin su contexto no puede pasar por bueno en la tabla.
"""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass

from app.errors import ServiceError, spent_before
from app.rag.analysis import segmentation
from app.rag.analysis.stats import percentile
from app.rag.chunking import splitting
from app.rag.chunking.base import OVERSIZED_TOKENS, SPLIT_OVERLAP_TOKENS, Chunker, Draft
from app.rag.chunking.source import Block, NotExportable, RenderOptions, SourceDocument
from app.rag.chunking.strategies import SIZE_TOKENS, unit_groups
from app.rag.tokens import bounded, count_tokens
from app.schemas.chunking import ChunkingResult
from app.schemas.embedding import EmbeddingBatch

MAX_PAID_UNITS = 500
CONCURRENCY = 8
SEMANTIC_PERCENTILE = 95
TOPIC_PERCENTILE = 80
TOPIC_MIN_TOKENS = 100
TOPIC_WINDOW = 4
ASK_TOKENS = 4_000  # De documento y de fragmento en cada pregunta.


MAX_COST_USD = 0.10


class CostExceeded(RuntimeError):
    """Se alcanzó el tope de gasto. Lo ya pagado se pierde a propósito: media estrategia no se compara con nada."""


class TooManyUnits(ValueError):
    """Más llamadas al modelo de las permitidas: se sube el tope a conciencia o se recorta el corpus."""


@dataclass(frozen=True)
class Answer:
    """Respuesta del modelo. Vacía si falló o no validó; el coste cuenta igual. ``None``: coste desconocido."""

    texts: list[str]
    tokens: int = 0
    cost_usd: float | None = 0.0


EmbedMany = Callable[[list[str]], Awaitable[EmbeddingBatch]]
Ask = Callable[[str, str], Awaitable[Answer]]
"""``(contexto, fragmento)`` → respuesta. No lanza: un fallo vuelve como respuesta vacía."""


class ModelChunker(Chunker):
    paid = True

    def __init__(
        self, options: RenderOptions | None = None, *, max_units: int = MAX_PAID_UNITS, max_cost_usd: float = MAX_COST_USD,
        model_id: str = "",
    ) -> None:
        super().__init__(options)
        self.max_units, self.max_cost_usd, self.model_id = max_units, max_cost_usd, model_id

    @property
    def key(self) -> str:
        return f"{super().key}-{self.model_id}" if self.model_id else super().key

    async def run(self, sources: Iterable[SourceDocument]) -> ChunkingResult:
        sources = self.accepted(sources)
        if blocked := next((source for source in sources if not source.exportable), None):
            raise NotExportable(f"{blocked.source_id} no puede enviarse a un modelo externo")
        units = sum(self.units(source) for source in sources)
        if units > self.max_units:
            raise TooManyUnits(f"{self.key}: {units} unidades superan el tope de {self.max_units}")
        draft = Draft()
        for source in sources:
            await self._run_one(source, draft)
            self.check_cost(draft)
        return self.result(draft, len(sources))

    def check_cost(self, draft: Draft) -> None:
        """Por dinero y no solo por unidades: el precio depende del modelo, y el modelo se cambia en otro sitio."""
        if draft.known_cost > self.max_cost_usd:
            raise CostExceeded(f"{self.key}: {draft.known_cost:.4f} USD superan el tope de {self.max_cost_usd}")

    def chunk(self, sources: Iterable[SourceDocument]) -> ChunkingResult:
        raise TypeError("las estrategias con modelo son asíncronas: usa run")  # Abrir otro bucle rompe el cliente compartido.

    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None:
        raise NotImplementedError

    @abstractmethod
    def units(self, source: SourceDocument) -> int:
        """Textos o llamadas que costará este documento."""

    @abstractmethod
    async def _run_one(self, source: SourceDocument, draft: Draft) -> None: ...


# ----------------------------------------------------------------------------- con embeddings


class _EmbeddingChunker(ModelChunker):
    def __init__(
        self, embed_many: EmbedMany, options: RenderOptions | None = None, *, max_units: int = 5_000, max_cost_usd: float = MAX_COST_USD,
        model_id: str = "",
    ) -> None:
        super().__init__(options, max_units=max_units, max_cost_usd=max_cost_usd, model_id=model_id)
        self._embed_many = embed_many

    async def _similarity(self, texts: list[str], draft: Draft) -> Callable[[range, range], float]:
        """Cohesión entre textos. Si el modelo falla, con palabras y contado como degradado: no se pierde lo ya pagado."""
        try:
            batch = await self._embed_many([bounded(text) for text in texts])
        except ServiceError as exc:
            calls, known = spent_before(exc)
            draft.degraded += 1
            draft.spend(0, None, calls=calls, known=known)
            return segmentation.lexical(texts)
        draft.spend(batch.input_tokens, batch.cost_usd, calls=batch.calls, known=batch.known_cost_usd)
        return segmentation.dense(batch.vectors)


class TopicChunker(_EmbeddingChunker):
    """Segmenta una reunión por temas: corta donde cae la cohesión entre ventanas, con mínimo y máximo por bloque."""

    name = "topic"
    version = "2"

    def __init__(
        self, embed_many: EmbedMany, options: RenderOptions | None = None, *, size: int = SIZE_TOKENS, minimum: int = TOPIC_MIN_TOKENS,
        pct: float = TOPIC_PERCENTILE, max_units: int = 5_000, max_cost_usd: float = MAX_COST_USD, model_id: str = "",
    ) -> None:
        super().__init__(embed_many, options, max_units=max_units, max_cost_usd=max_cost_usd, model_id=model_id)
        self.size, self.minimum, self.pct = size, minimum, pct

    @property
    def params(self) -> str:
        return f"{self.size}.{self.minimum}.{self.pct:g}"

    def units(self, source: SourceDocument) -> int:
        return len(unit_groups(source.blocks))

    async def _run_one(self, source: SourceDocument, draft: Draft) -> None:
        groups = unit_groups(source.blocks)
        texts = ["\n".join(b.text for b in group) for group in groups]
        size = self.body_budget(source, self.size)
        if len(texts) < 2:
            self.add_segments(draft, source, [source.blocks], size)
            return
        scores = segmentation.gap_scores(len(texts), TOPIC_WINDOW, await self._similarity(texts, draft))
        cuts = segmentation.boundaries(scores, [count_tokens(t) for t in texts], minimum=self.minimum, maximum=size, pct=self.pct)
        self.add_segments(draft, source, _segments(groups, cuts), size)


class SemanticChunker(_EmbeddingChunker):
    """Corta entre frases donde la similitud con la anterior cae por debajo del percentil. Pensada para texto sin estructura."""

    name = "semantic"

    def __init__(
        self, embed_many: EmbedMany, options: RenderOptions | None = None, *, pct: float = SEMANTIC_PERCENTILE, max_units: int = 5_000,
        max_cost_usd: float = MAX_COST_USD, model_id: str = "",
    ) -> None:
        super().__init__(embed_many, options, max_units=max_units, max_cost_usd=max_cost_usd, model_id=model_id)
        self.pct = pct

    @property
    def params(self) -> str:
        return f"{self.pct:g}"

    def units(self, source: SourceDocument) -> int:
        return len(splitting.sentence_spans(source.body))

    async def _run_one(self, source: SourceDocument, draft: Draft) -> None:
        spans = splitting.sentence_spans(source.body)
        cuts: list[int] = []
        if len(spans) > 1:
            similarity = await self._similarity([source.body[a:b] for a, b in spans], draft)
            distances = [1 - similarity(range(i, i + 1), range(i + 1, i + 2)) for i in range(len(spans) - 1)]
            limit = percentile(distances, self.pct)
            cuts = [i + 1 for i, d in enumerate(distances) if d >= limit and d > 0]
        starts = [0, *cuts, len(spans)]
        size = self.body_budget(source, OVERSIZED_TOKENS)
        part = 0
        for first, last in zip(starts, starts[1:], strict=False):
            if first == last:
                continue
            a, b = spans[first][0], spans[last - 1][1]
            fits = count_tokens(source.body[a:b]) <= size
            inner = [(0, b - a)] if fits else splitting.recursive_spans(source.body[a:b], size, min(SPLIT_OVERLAP_TOKENS, size - 1))
            pieces = [(a + x, a + y) for x, y in inner]
            draft.oversized += not fits
            for x, y in pieces:
                self.add(
                    draft, source, source.body[x:y], level="part", part=part, suffix=f"p{part}", blocks=source.blocks_between(x, y),
                    split=not fits,
                )
                part += 1


# ----------------------------------------------------------------------------- con un LLM por unidad


@dataclass(frozen=True)
class Fragment:
    """Lo que se pregunta de una vez: un bloque o uno de sus trozos."""

    number: int  # Del bloque.
    part: int
    text: str

    @property
    def stem(self) -> str:
        return f"b{self.number}" + (f".{self.part}" if self.part else "")


class _AskingChunker(ModelChunker):
    def __init__(
        self, ask: Ask, options: RenderOptions | None = None, *, max_units: int = MAX_PAID_UNITS, max_cost_usd: float = MAX_COST_USD,
        model_id: str = "",
    ) -> None:
        super().__init__(options, max_units=max_units, max_cost_usd=max_cost_usd, model_id=model_id)
        self._ask = ask

    def units(self, source: SourceDocument) -> int:
        return len(self.fragments(source))

    def fragments(self, source: SourceDocument) -> list[Fragment]:
        """Una pregunta por fragmento: el bloque, o sus trozos si no cabe en la pregunta: la cola también cuenta."""
        return [
            Fragment(number, part, block.text[a:b])
            for number, block in enumerate(source.blocks)
            for part, (a, b) in enumerate(splitting.recursive_spans(block.text, ASK_TOKENS))
        ]

    def question(self, source: SourceDocument, fragment: Fragment) -> tuple[str, str]:
        raise NotImplementedError

    def emit(self, draft: Draft, source: SourceDocument, fragment: Fragment, answer: Answer) -> None:
        raise NotImplementedError

    async def _run_one(self, source: SourceDocument, draft: Draft) -> None:
        gate = asyncio.Semaphore(CONCURRENCY)

        async def one(fragment: Fragment) -> Answer:
            async with gate:
                self.check_cost(draft)  # Antes de cada llamada: como mucho se pasan las que ya estaban en vuelo.
                answer = await self._ask(*self.question(source, fragment))
                draft.spend(answer.tokens, answer.cost_usd)
                return answer

        fragments = self.fragments(source)
        tasks = [asyncio.ensure_future(one(fragment)) for fragment in fragments]
        try:
            answers = await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        for fragment, answer in zip(fragments, answers, strict=True):
            draft.degraded += not any(text.strip() for text in answer.texts)
            self.emit(draft, source, fragment, answer)

    def level(self, block: Block) -> str:
        return "component" if block.component else "part"

    def pieces(self, draft: Draft, source: SourceDocument, text: str, prefix: str = "") -> list[str]:
        """El texto entero si cabe con su prefijo; si no, partido y con el prefijo en cada trozo."""
        if count_tokens(self.render(source, prefix + text)) <= OVERSIZED_TOKENS:
            return [prefix + text]
        draft.oversized += 1
        size = self.body_budget(source, OVERSIZED_TOKENS) - count_tokens(prefix)
        return [prefix + text[a:b] for a, b in splitting.recursive_spans(text, size, min(SPLIT_OVERLAP_TOKENS, size - 1))]

    def leaves_room(self, source: SourceDocument, prefix: str) -> bool:
        """¿Deja el prefijo al menos la mitad del chunk para el texto? Si no, repetirlo en cada trozo lo llenaría todo."""
        return 2 * count_tokens(prefix) <= self.body_budget(source, OVERSIZED_TOKENS)


class PropositionalChunker(_AskingChunker):
    """Un LLM reescribe cada unidad en afirmaciones autocontenidas. Se embebe la afirmación y se devuelve la unidad."""

    name = "propositional"
    version = "2"

    def question(self, source: SourceDocument, fragment: Fragment) -> tuple[str, str]:
        return self.header(source), fragment.text

    def emit(self, draft: Draft, source: SourceDocument, fragment: Fragment, answer: Answer) -> None:
        block, stem = source.blocks[fragment.number], fragment.stem
        texts = list(dict.fromkeys(text.strip() for text in answer.texts if text.strip()))
        if not texts:  # Si falla, la unidad no se pierde.
            bodies = self.pieces(draft, source, fragment.text)
            split = len(bodies) > 1 or fragment.text != block.text
            for index, body in enumerate(bodies):
                self.add(
                    draft, source, body, level=self.level(block), part=fragment.number, suffix=f"{stem}-{index}", blocks=[block], split=split,
                )
            return
        for index, text in enumerate(texts):
            self.add(
                draft, source, text, level=self.level(block), part=fragment.number, suffix=f"{stem}-{index}", blocks=[block],
                return_body=fragment.text,
            )


class ContextualChunker(_AskingChunker):
    """Contextual Retrieval: un LLM escribe una o dos frases que sitúan la unidad y se anteponen a su texto."""

    name = "contextual"
    version = "2"

    def neighbours(self, source: SourceDocument, number: int) -> list[Block]:
        """Bloques alrededor del fragmento que caben en el contexto, de cerca a lejos. Un documento largo no se manda entero."""
        chosen, used = {number}, count_tokens(self.render(source, source.blocks[number].text))
        open_sides = {-1, 1}
        for distance in range(1, len(source.blocks)):
            if not open_sides:
                break
            for side in sorted(open_sides):
                other = number + side * distance
                cost = count_tokens(f"\n{source.blocks[other].text}") if 0 <= other < len(source.blocks) else ASK_TOKENS
                if used + cost > ASK_TOKENS:  # Por ese lado ya no hay vecino contiguo que quepa; por el otro quizá sí.
                    open_sides.discard(side)
                    continue
                used += cost
                chosen.add(other)
        return [source.blocks[i] for i in sorted(chosen)]

    def question(self, source: SourceDocument, fragment: Fragment) -> tuple[str, str]:
        around = "\n".join(block.text for block in self.neighbours(source, fragment.number))
        document = f"{self.header(source)}\n\n{around}".strip()
        return bounded(document, ASK_TOKENS), fragment.text

    def emit(self, draft: Draft, source: SourceDocument, fragment: Fragment, answer: Answer) -> None:
        number, block = fragment.number, source.blocks[fragment.number]
        context = " ".join(" ".join(answer.texts).split())
        if context and not self.leaves_room(source, f"{context}\n"):
            draft.degraded += 1
            context = ""
        # El contexto puede citar cualquier bloque que vio: también depende de sus documentos.
        seen = self.neighbours(source, number) if context else []
        bodies = self.pieces(draft, source, fragment.text, f"{context}\n" if context else "")
        for index, body in enumerate(bodies):
            suffix = fragment.stem if len(bodies) == 1 else f"{fragment.stem}-{index}"
            self.add(
                draft, source, body, level=self.level(block), part=number, suffix=suffix, blocks=[block], depends=seen,
                return_body=body.removeprefix(f"{context}\n") if context else None,
                split=len(bodies) > 1 or fragment.text != block.text,
            )


def _segments(groups: Sequence[tuple[Block, ...]], cuts: Sequence[int]) -> list[tuple[Block, ...]]:
    limits = [0, *cuts, len(groups)]
    return [tuple(block for group in groups[a:b] for block in group) for a, b in zip(limits, limits[1:], strict=False) if a < b]
