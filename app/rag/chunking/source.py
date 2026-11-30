"""De los ``Document`` de la ingesta al documento que se trocea: cabecera del padre y bloques.

Es el **único render** del texto: todas las estrategias cortan lo mismo, así que compararlas no mezcla
la estrategia con la cabecera. Función pura.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import accumulate
from typing import Any, get_args

from app.schemas.chunking import DocumentKind
from app.schemas.ingestion import AUTHORITY_RANK, AccessLevel, Document, DocumentMetadata

# El parser lo pone el pipeline según el catálogo: el cliente no elige cómo se trata un documento.
KIND_BY_PARSER: dict[str, DocumentKind] = {"budget_json": "budget", "transcript_txt": "meeting", "docx": "sections", "pdf": "pages"}

_LABELS = re.compile(r"^Sector: .+\. Tipo de proyecto: ")
_PHASE = re.compile(r"^Fase (?P<name>[^:\n]+): ")
_CONTEXT_LABELS = (("Riesgos: ", "Riesgos"), ("Suposiciones: ", "Suposiciones"))
_FIGURES = re.compile(r"\s*\(\d+(?:[.,]\d+)?\s*h(?:oras)?\)")  # «API móvil (56 h)»: la cifra va a metadatos.


@dataclass(frozen=True)
class RenderOptions:
    """Lo que varía entre experimentos; por defecto, lo decidido (ADR 0006: cabecera sí, cifras no)."""

    header: bool = True
    figures: bool = False

    @property
    def key(self) -> str:
        return "".join(("" if self.header else "-sin_cabecera", "-con_cifras" if self.figures else ""))


@dataclass(frozen=True)
class Block:
    label: str
    text: str
    document_id: str
    component: bool = False  # Unidad de negocio (fase, sección). Lo demás es contexto del documento.
    hours: float | None = None


@dataclass(frozen=True)
class SourceDocument:
    source_name: str
    source_id: str
    kind: DocumentKind
    header: str
    blocks: tuple[Block, ...]
    metadata: DocumentMetadata  # Del documento representativo (sector, autoridad, fecha…), con la protección de todos.
    options: RenderOptions
    header_document_id: str | None = None  # De dónde salen cabecera y filtros: todo chunk depende también de él.

    @property
    def exportable(self) -> bool:
        """Un texto con datos personales sin seudonimizar (o de terceros) no sale hacia ningún modelo."""
        return self.metadata.pseudonymized or not self.metadata.contains_pii

    @cached_property
    def body(self) -> str:
        return "\n".join(block.text for block in self.blocks)

    @cached_property
    def block_starts(self) -> list[int]:
        """Posición de cada bloque en ``body``."""
        return list(accumulate((len(block.text) + 1 for block in self.blocks[:-1]), initial=0))

    def blocks_between(self, start: int, end: int) -> list[Block]:
        """Bloques que toca un tramo del cuerpo: de ahí salen los documentos que hay que invalidar u olvidar."""
        first = bisect_right(self.block_starts, start) - 1
        last = bisect_left(self.block_starts, end)
        inside = self.blocks[max(first, 0) : last]
        # Un tramo que empieza en el salto de línea final de un bloque no lo toca.
        return [b for b, at in zip(inside, self.block_starts[max(first, 0) : last], strict=True) if at + len(b.text) > start]

    @property
    def document_ids(self) -> list[str]:
        return list(dict.fromkeys(block.document_id for block in self.blocks))


class NotExportable(PermissionError):
    """El documento no puede enviarse a un modelo externo."""


class UnknownDocumentKind(ValueError):
    """Ningún tratamiento declarado para ese parser."""


def _labels(meta: DocumentMetadata) -> str:
    parts = [f"Sector: {meta.sector}." if meta.sector else "", f"Tipo de proyecto: {meta.project_type}." if meta.project_type else ""]
    return " ".join(part for part in parts if part)


def _header(kind: DocumentKind, meta: DocumentMetadata, options: RenderOptions) -> str:
    title = {"meeting": "Reunión de requisitos"}.get(kind) or (meta.title or "").strip()
    lines = [f"{title.rstrip('.')}." if title else "", _labels(meta)]
    if options.figures and meta.valid_from:
        lines.append(f"Año: {meta.valid_from.year}.")
    return "\n".join(line for line in lines if line)


def _budget(document: Document, options: RenderOptions) -> SourceDocument:
    """La cabecera llega hasta la línea de sector y tipo; el resto, resumen, fases, riesgos y suposiciones."""
    meta, lines = document.metadata, document.content.split("\n")
    top = next((i + 1 for i, line in enumerate(lines) if _LABELS.match(line)), 1)  # Un título puede ocupar varias líneas.
    hours = meta.extra.get("hours_by_phase") or {}
    summary: list[str] = []
    blocks: list[Block] = []
    for line in lines[top:]:
        phase = _PHASE.match(line)
        label = phase["name"] if phase else next((name for prefix, name in _CONTEXT_LABELS if line.startswith(prefix)), None)
        if label is None and not blocks:
            summary.append(line)
        elif label is None:  # Continuación de una línea partida: se queda con su bloque.
            blocks[-1] = replace(blocks[-1], text=f"{blocks[-1].text}\n{line}")
        else:
            worked = _number(hours.get(label)) if phase else None
            text = f"{line} Horas: {worked:g}." if options.figures and worked is not None else line
            blocks.append(Block(label, text, document.id, component=phase is not None, hours=worked))
    if summary:
        blocks.insert(0, Block("Resumen", "\n".join(summary), document.id))
    header = "\n".join([*lines[:top], *([f"Año: {meta.valid_from.year}."] if options.figures and meta.valid_from else [])])
    return SourceDocument(meta.source_name, meta.source_id, "budget", header, tuple(blocks), meta, options)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0 else None


def _turn_text(document: Document) -> str:
    """Quien habla, por su papel: el nombre (aunque sea seudónimo) no significa nada y ensucia el vector."""
    extra = document.metadata.extra
    speaker, role = extra.get("speaker"), extra.get("role")
    if isinstance(speaker, str) and isinstance(role, str) and document.content.startswith(f"{speaker} ("):
        # El papel del texto puede ir seudonimizado: vale el de los metadatos, ya saneado.
        _, found, said = document.content.partition("): ")
        if found:
            return f"{role}: {said}"
    return document.content


def _grouped(kind: DocumentKind, documents: list[Document], options: RenderOptions) -> SourceDocument:
    blocks = []
    for number, document in enumerate(documents, start=1):
        meta = document.metadata
        if kind == "meeting":
            blocks.append(Block(f"Turno {meta.extra.get('turn', number)}", _turn_text(document), document.id))
            continue
        text = document.content if options.figures else _FIGURES.sub("", document.content)
        label = meta.section_title or (f"Página {meta.page_number}" if meta.page_number else f"Sección {number}")
        blocks.append(Block(label, text.strip() or f"{label}.", document.id, component=kind == "sections"))
    meta = _strictest(documents)
    if kind == "meeting":
        # Solo lo que dicen todos los turnos: así ningún chunk depende del primero y ``document_ids`` es lo que cubre.
        meta, titled = _shared(meta, documents), None
    else:
        titled = documents[0].id
    return SourceDocument(meta.source_name, meta.source_id, kind, _header(kind, meta, options), tuple(blocks), meta, options, titled)


def _shared(meta: DocumentMetadata, documents: list[Document]) -> DocumentMetadata:
    metas = [document.metadata for document in documents]
    update: dict[str, Any] = {
        name: "n/a" if name == "authority" else None
        for name in ("title", "sector", "project_type", "authority", "valid_from")
        if any(getattr(m, name) != getattr(meta, name) for m in metas)
    }
    extra = {key: value for key, value in meta.extra.items() if all(key in m.extra and m.extra[key] == value for m in metas)}
    return meta.model_copy(update={**update, "extra": extra})


def _strictest(documents: list[Document]) -> DocumentMetadata:
    """Los metadatos del primero con la protección más exigente de todos: una página sin seudonimizar no sale con las demás."""
    metas = [document.metadata for document in documents]
    contains = any(meta.contains_pii for meta in metas)
    return metas[0].model_copy(update={
        "contains_pii": contains,
        "pseudonymized": all(m.pseudonymized or not m.contains_pii for m in metas) if contains else metas[0].pseudonymized,
        "access_level": max((m.access_level for m in metas), key=get_args(AccessLevel).index),
    })


def _version(document: Document) -> int:
    version = document.metadata.extra.get("version")
    return version if isinstance(version, int) else 0


def _order(document: Document) -> tuple[int, str]:
    extra, page = document.metadata.extra, document.metadata.page_number
    turn = extra.get("turn")
    return (turn if isinstance(turn, int) else page or 0, document.id)


def best_budget(group: Iterable[Document]) -> Document:
    """De las versiones de un presupuesto, la de mayor autoridad (luego versión e id)."""
    return max(group, key=lambda d: (AUTHORITY_RANK.get(d.metadata.authority, -1), _version(d), d.id))


def build_sources(documents: Iterable[Document], options: RenderOptions | None = None) -> list[SourceDocument]:
    """Un documento por original. De un presupuesto con varias autoridades queda la mayor (``actual`` sobre ``signed``…)."""
    options = options or RenderOptions()
    groups: dict[tuple[str, str], list[Document]] = defaultdict(list)
    for document in documents:
        groups[(document.metadata.source_name, document.metadata.source_id)].append(document)
    sources = []
    for key in sorted(groups):
        group = groups[key]
        parsers = {document.metadata.parser_name for document in group}
        if len(parsers) > 1 or not parsers <= set(KIND_BY_PARSER):
            raise UnknownDocumentKind(f"no hay tratamiento para {key[1]}: parsers {sorted(parsers)}")
        kind = KIND_BY_PARSER[parsers.pop()]
        if kind == "budget":
            sources.append(_budget(best_budget(group), options))
        else:
            sources.append(_grouped(kind, sorted(group, key=_order), options))
    return sources
