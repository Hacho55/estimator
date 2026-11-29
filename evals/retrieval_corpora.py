"""Corpus locales de evaluación de la recuperación (plan de la sesión 7, §3.6). Ninguno se versiona ni entra en el producto.

* ``classes``: transcripciones de las clases y sus notas con minuto. Son grabaciones de terceros: **no salen del equipo**
  (D-7.14), así que solo admiten recuperadores locales.
* ``tenders``: licitaciones TIC de la PLACSP. Públicas; la relevancia es compartir un CPV específico.
"""

from __future__ import annotations

import json
import random
import re
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

from app.rag.analysis.bm25 import tokenize
from app.rag.analysis.retrieval import Question
from app.rag.chunking.source import Block, RenderOptions, SourceDocument
from app.schemas.ingestion import DocumentMetadata
from scripts.fetch_placsp import safe_iterparse

ROOT = Path(__file__).resolve().parents[1]
TRANSCRIPTS = ROOT / "memory" / "_raw" / "videos"
NOTES = ROOT / "memory" / "videos"
TENDERS = ROOT / "data" / "corpus" / "public_tenders" / "raw"
TOLERANCE_SECONDS = 60  # La nota cita el minuto, no el segundo.
MIN_QUERY_WORDS = 6

_CUE = re.compile(r"([\d:.]+) --> ([\d:.]+)[^\n]*\n(.+?)(?=\n\n|\Z)", re.DOTALL)
_STAMP = re.compile(r"\[(\d):(\d\d):(\d\d)\]")
_NOISE = re.compile(r"`?\[\d:\d\d:\d\d\]`?|`?\(diapositiva\)`?")


class CorpusMissing(FileNotFoundError):
    """El material local no está en este equipo."""


@dataclass(frozen=True)
class EvalCorpus:
    name: str
    sources: list[SourceDocument]
    questions: list[Question]
    local_only: bool  # No puede enviarse a ningún servicio externo.


def _metadata(source_id: str, title: str, name: str, *, third_parties: bool = False) -> DocumentMetadata:
    """``third_parties``: personas que no han dado permiso. El documento no es exportable y ningún modelo lo recibe."""
    return DocumentMetadata(
        source_name=name, source_location="local", layer="eval", access_level="internal", contains_pii=third_parties, catalog_version="eval",
        source_id=source_id, title=title, ingested_at=datetime(2026, 1, 1, tzinfo=UTC), parser_name="eval", parser_version="1",
    )


# ----------------------------------------------------------------------------- clases


def seconds(stamp: str) -> float:
    return sum(float(part) * 60**power for power, part in enumerate(reversed(stamp.split(":"))))


def parse_cues(vtt: str) -> list[tuple[float, float, str]]:
    return [(seconds(a), seconds(b), " ".join(text.split())) for a, b, text in _CUE.findall(vtt)]


def parse_notes(markdown: str) -> list[tuple[str, list[float]]]:
    """Viñetas con minuto: ``(texto sin marcas, segundos citados)``. Las imágenes y las muy cortas no son preguntas."""
    notes = []
    for line in markdown.splitlines():
        line = line.strip()
        if not line.startswith("- ") or line.startswith("- !["):
            continue
        stamps = [int(h) * 3600 + int(m) * 60 + int(s) for h, m, s in _STAMP.findall(line)]
        text = " ".join(_NOISE.sub("", line[2:]).split())
        if stamps and len(tokenize(text)) >= MIN_QUERY_WORDS:
            notes.append((text, [float(s) for s in stamps]))
    return notes


def relevant_cues(cues: list[tuple[float, float, str]], stamps: list[float], prefix: str) -> set[str]:
    """Intervenciones a menos de un minuto de alguno de los momentos citados."""
    # Recorrido entero: los finales no tienen por qué ir en orden (dos personas hablan a la vez).
    return {
        f"{prefix}:{i:05d}"
        for i, (start, end, _) in enumerate(cues)
        if any(start <= stamp + TOLERANCE_SECONDS and end >= stamp - TOLERANCE_SECONDS for stamp in stamps)
    }


def load_classes(transcripts: Path = TRANSCRIPTS, notes: Path = NOTES, options: RenderOptions | None = None) -> EvalCorpus:
    sources, questions = [], []
    for position, folder in enumerate(sorted(transcripts.glob("s*")), start=1):
        path, note_path = folder / "audio.vtt", notes / f"{folder.name}.md"
        if not path.is_file() or not note_path.is_file():
            continue
        cues = parse_cues(path.read_text(encoding="utf-8"))
        if not cues:
            continue
        source_id = f"class-{position}"  # Sin el nombre de la carpeta: los ids llegan a la línea base.
        blocks = tuple(Block(f"{start:.0f}s", text, f"{source_id}:{i:05d}") for i, (start, _, text) in enumerate(cues))
        sources.append(
            SourceDocument(
                "classes", source_id, "meeting", f"Clase {position}.", blocks,
                _metadata(source_id, f"Clase {position}", "classes", third_parties=True),
                options or RenderOptions(),
            )
        )
        for number, (text, stamps) in enumerate(parse_notes(note_path.read_text(encoding="utf-8"))):
            relevant = relevant_cues(cues, stamps, source_id)
            if relevant:
                questions.append(Question(f"c{position}-{number:03d}", text, frozenset(relevant)))
    if not sources:
        raise CorpusMissing(f"no hay transcripciones en {transcripts}")
    return EvalCorpus("classes", sources, questions, local_only=True)


# ----------------------------------------------------------------------------- licitaciones

IT_PREFIXES = ("72", "48")


@dataclass(frozen=True)
class Tender:
    uid: str
    title: str
    lots: tuple[str, ...]
    cpv: frozenset[str]

    @property
    def specific(self) -> frozenset[str]:
        """Sin los códigos de división («48000000»): los comparte casi todo y no dicen nada."""
        return frozenset(code for code in self.cpv if not code.endswith("00000"))


def _local(element: ElementTree.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _child_text(element: ElementTree.Element, name: str) -> str:
    return next((" ".join((c.text or "").split()) for c in element if _local(c) == name), "")


def iter_tenders(archive: Path) -> Iterator[Tender]:
    """Última versión de cada licitación TIC (CPV 72 o 48), en orden estable."""
    latest: dict[str, tuple[datetime, Tender | None]] = {}
    with zipfile.ZipFile(archive) as bundle:
        for name in sorted(n for n in bundle.namelist() if n.endswith(".atom")):
            with bundle.open(name) as handle:
                for entry in safe_iterparse(handle):  # Dato no confiable: sin DOCTYPE ni entidades.
                    if _local(entry) != "entry":
                        continue
                    uid, updated = _child_text(entry, "id"), _instant(_child_text(entry, "updated"))
                    # Primero la versión más reciente y luego el filtro: una corrección puede sacarla de TIC.
                    if uid and (uid not in latest or updated >= latest[uid][0]):
                        latest[uid] = (updated, _tender(entry))
    yield from (tender for _, (_, tender) in sorted(latest.items()) if tender is not None)


def _instant(text: str) -> datetime:
    """Fecha Atom como instante: comparada como texto, la zona horaria cambia el orden. Sin fecha legible, la más antigua."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _tender(entry: ElementTree.Element) -> Tender | None:
    project = next((e for e in entry.iter() if _local(e) == "ProcurementProject"), None)
    uid = _child_text(entry, "id")
    if project is None or not uid:
        return None
    codes = frozenset(e.text.strip() for e in project.iter() if _local(e) == "ItemClassificationCode" and e.text)
    title = _child_text(project, "Name")
    if not title or not any(code.startswith(IT_PREFIXES) for code in codes):
        return None
    lots_found = [lot for lot in entry.iter() if _local(lot) == "ProcurementProjectLot"]
    names = [_child_text(p, "Name") for lot in lots_found for p in lot.iter() if _local(p) == "ProcurementProject"]
    lots = tuple(dict.fromkeys(n for n in names if len(n) > 15 and n != title))
    return Tender(uid, title, lots, frozenset(code for code in codes if code.startswith(IT_PREFIXES)))


def tender_questions(tenders: list[Tender], *, sample: int = 400, seed: int = 7, minimum: int = 5) -> list[Question]:
    """Consulta = título de una licitación; relevantes = otras con un CPV específico en común. No cuentan ella ni sus duplicados."""
    frequency = Counter(code for t in tenders for code in t.specific)
    eligible = [t for t in tenders if any(frequency[code] >= minimum for code in t.specific)]
    chosen = random.Random(seed).sample(eligible, min(sample, len(eligible)))
    questions = []
    for tender in sorted(chosen, key=lambda t: t.uid):
        same_title = {t.uid for t in tenders if t.title.casefold() == tender.title.casefold()}
        relevant = {t.uid for t in tenders if t.specific & tender.specific} - same_title
        if relevant:
            questions.append(Question(tender.uid, tender.title, frozenset(relevant), frozenset(same_title), by_label=True))
    return questions


def load_tenders(folder: Path = TENDERS, options: RenderOptions | None = None, *, sample: int = 400) -> EvalCorpus:
    archives = sorted(folder.glob("*.zip"))
    if not archives:
        raise CorpusMissing(f"no hay ZIP de la PLACSP en {folder}; pasos en data/corpus/public_tenders/LICENSE_NOTES.md")
    tenders = list(iter_tenders(archives[-1]))
    sources = [
        SourceDocument(
            "tenders", t.uid, "sections", "", tuple(Block(f"b{i}", text, t.uid, component=True) for i, text in enumerate((t.title, *t.lots))),
            _metadata(t.uid, t.title, "tenders"), options or RenderOptions(),
        )
        for t in tenders
    ]
    return EvalCorpus("tenders", sources, tender_questions(tenders, sample=sample), local_only=False)


# ----------------------------------------------------------------------------- curso

COURSE = ROOT / "memory" / "_raw" / "course" / "budgets_sample.json"


def load_course(path: Path = COURSE, options: RenderOptions | None = None) -> list[SourceDocument]:
    """Presupuestos de muestra del curso (17, con 60 componentes), para reproducir su tabla. Se leen de una copia local."""
    if not path.is_file():
        raise CorpusMissing(f"no está la muestra del curso en {path}")
    options = options or RenderOptions()
    sources = []
    for budget in json.loads(path.read_text(encoding="utf-8")):
        year = f" Year: {budget['year']}." if options.figures else ""
        header = (
            f"{budget['project_summary']}\nClient sector: {budget['client_metadata']['sector']}. "
            f"Main tech: {budget['main_technology']}.{year}"
        )
        blocks = []
        for component in budget["components"]:
            lines = [
                f"Component: {component['name']}", f"Description: {component['description']}", f"Tech stack: {', '.join(component['tech_stack'])}",
                f"Complexity: {component['complexity']}",
            ]
            if options.figures:
                lines.append(f"Estimated hours: {component['estimated_hours']}")
            uid = f"{budget['budget_id']}::{component['component_id']}"
            blocks.append(Block(component["name"], "\n".join(lines), uid, component=True, hours=float(component["estimated_hours"])))
        meta = _metadata(budget["budget_id"], budget["project_summary"], "course")
        sources.append(SourceDocument("course", budget["budget_id"], "sections", header, tuple(blocks), meta, options))
    return sources


LOADERS = {"classes": load_classes, "tenders": load_tenders}
