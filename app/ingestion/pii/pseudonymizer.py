"""Seudonimización consistente del texto libre (ADR 0007, punto 5).

El mismo valor original recibe el mismo seudónimo en todo el corpus. El seudónimo sale del
propio HMAC del valor (semilla de Faker), así que no depende del orden de proceso ni usa
``random`` sin semilla. Nunca se registra ni se guarda un valor original: la tabla solo
conserva tipo, HMAC, seudónimo y fuentes.

Motor de detección: el analizador de Presidio de ``guardrails`` (una sola configuración,
con su canario y su lista de tecnologías) más las regex de guardrails y dos reconocedores de
dominio (``CLIENT_CODE``, ``BUDGET_ID``). Se puede inyectar otro analizador (tests).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog

from app.config import get_settings
from app.ingestion.pii.hashing import value_hmac
from app.persistence.repositories import MappingStore
from app.services import guardrails

log = structlog.get_logger(__name__)

# Nombre canónico de cada entidad (Presidio → tipo guardado en la tabla).
CANONICAL = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "EMAIL": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "PHONE": "PHONE",
    "DNI_NIE": "DNI",
    "DNI": "DNI",
    "IBAN_CODE": "IBAN",
    "IBAN": "IBAN",
    "CLIENT_CODE": "CLIENT_CODE",
    "BUDGET_ID": "BUDGET_ID",
}
PRESIDIO_ENTITIES = ["PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", "DNI_NIE", "IBAN_CODE"]

CLIENT_CODE_RE = re.compile(r"\bCLI-\d{4}\b")
BUDGET_ID_RE = re.compile(r"\bBUDGET-\d{4}-\d{4}\b")
# Teléfono español (9 cifras, con o sin +34) más estricto que el de guardrails: no se come años ni importes.
_PHONE_HEAD = r"(?<![\w.])(?:\+34[\s-]?)?[6-9]\d{2}"
# Fijos con prefijo de dos cifras agrupados 2-3-2-2 (``+34 91 555 01 42``).
_PHONE_LANDLINE = r"(?<![\w.])(?:\+34[\s-]?)?[89]\d[\s-]?\d{3}(?:[\s-]?\d{2}){2}(?!\w)"
PHONE_ES_RE = re.compile(
    rf"{_PHONE_HEAD}(?:[\s-]?\d{{3}}){{2}}(?!\w)|{_PHONE_HEAD}(?:[\s-]?\d{{2}}){{3}}(?!\w)|{_PHONE_LANDLINE}"
)

_REGEX_NET = (
    (guardrails.EMAIL_RE, "EMAIL", 0.95),
    (guardrails.IBAN_RE, "IBAN", 0.95),
    (guardrails.DNI_RE, "DNI", 0.9),
    (guardrails.NIE_RE, "DNI", 0.9),
    (PHONE_ES_RE, "PHONE", 0.9),
    (CLIENT_CODE_RE, "CLIENT_CODE", 0.95),
    (BUDGET_ID_RE, "BUDGET_ID", 0.95),
)
_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
FAKE_EMAIL_DOMAIN = "example.test"


@dataclass(frozen=True)
class Span:
    entity_type: str
    start: int
    end: int
    score: float = 1.0


@dataclass(frozen=True)
class PseudonymResult:
    text: str
    entities: list[str]


Analyzer = Callable[[str], list[Any]]
"""Devuelve objetos con ``entity_type``, ``start``, ``end`` y ``score`` (p. ej. ``RecognizerResult``)."""


def presidio_analyzer() -> Analyzer:
    """Analizador compartido de ``guardrails`` (``es_core_news_md``). Falla si Presidio no está disponible:
    seudonimizar sin detectar personas dejaría nombres reales en el corpus."""
    analyzer = guardrails.presidio_analyzer()
    if analyzer is None:
        raise RuntimeError("presidio_unavailable: la ingesta no seudonimiza solo con regex")

    def analyze(text: str) -> list[Any]:
        return analyzer.analyze(text=text, language="es", entities=PRESIDIO_ENTITIES, score_threshold=0.0)

    return analyze


def _regex_spans(text: str) -> list[Span]:
    return [Span(label, m.start(), m.end(), score) for pattern, label, score in _REGEX_NET for m in pattern.finditer(text)]


def _spans(text: str, analyzer: Analyzer, threshold: float) -> list[Span]:
    spans: list[Span] = []
    for item in analyzer(text):
        label = CANONICAL.get(item.entity_type)
        if label is None or item.score < threshold:
            continue
        if label == "PERSON" and guardrails.is_tech_term(text[item.start : item.end]):
            continue
        spans.append(Span(label, item.start, item.end, item.score))
    return spans + _regex_spans(text)


def resolve_overlaps(spans: list[Span]) -> list[Span]:
    """Gana el span más largo (a igualdad, el de más puntuación y el primero); los solapados se descartan."""
    chosen: list[Span] = []
    for span in sorted(spans, key=lambda s: (-(s.end - s.start), -s.score, s.start)):
        if span.end > span.start and all(span.end <= c.start or span.start >= c.end for c in chosen):
            chosen.append(span)
    return sorted(chosen, key=lambda s: s.start)


class Pseudonymizer:
    def __init__(self, store: MappingStore, *, salt: str | None = None, locale: str | None = None, analyzer: Analyzer | None = None) -> None:
        self._store = store
        self._salt = salt
        self._locale = locale or get_settings().PSEUDONYM_FAKER_LOCALE
        self._analyzer = analyzer
        self._faker: Any = None
        # Índice inverso de esta ejecución: (tipo, seudónimo) → HMAC. Guarda contra colisiones.
        self._used: dict[tuple[str, str], str] = {}

    # ------------------------------------------------------------------ generadores

    def _fake(self, seed: int):
        if self._faker is None:
            from faker import Faker

            self._faker = Faker(self._locale)
        self._faker.seed_instance(seed)
        return self._faker

    def _candidate(self, entity_type: str, digest: str, attempt: int) -> str:
        seed = int(digest[:16], 16) + attempt
        if entity_type == "PERSON":
            f = self._fake(seed)
            return f"{f.first_name()} {f.last_name()} {f.last_name()}"
        if entity_type == "EMAIL":
            f = self._fake(seed)
            return f"{f.user_name()}{int(digest[16:20], 16) % 100 + attempt}@{FAKE_EMAIL_DOMAIN}"
        if entity_type == "PHONE":
            return "+34 6" + f"{seed % 10**8:08d}"
        if entity_type == "DNI":
            number = 99_000_000 + seed % 1_000_000  # Rango 99… para que sea evidente que es ficticio.
            return f"{number}{_DNI_LETTERS[number % 23]}"
        if entity_type == "CLIENT_CODE":
            return f"CLI-{seed % 10000:04d}"
        if entity_type == "BUDGET_ID":
            return "ref-" + (digest if attempt == 0 else value_hmac("BUDGET_ID", f"{digest}:{attempt}", salt=self._salt))[:12]
        raise ValueError(entity_type)

    def _pseudonym(self, entity_type: str, digest: str, attempt: int = 0) -> str:
        """Determinista; si ya lo usa otro HMAC del mismo tipo (o se retiró), se rederiva con un contador.

        ``attempt`` es el primer intento: la tabla pide el siguiente cuando su restricción única rechaza el candidato.
        """
        while True:
            candidate = self._candidate(entity_type, digest, attempt)
            if self._used.get((entity_type, candidate), digest) == digest:
                return candidate
            attempt += 1

    def retire(self, entity_type: str, pseudonyms: list[str]) -> None:
        """Marca seudónimos olvidados como usados: si el valor reaparece, se rederiva uno distinto."""
        for pseudonym in pseudonyms:
            self._used[(entity_type, pseudonym)] = "<olvidado>"

    # ------------------------------------------------------------------ aplicación

    def _replacement(self, entity_type: str, value: str, source: dict[str, str]) -> str:
        if entity_type == "IBAN":  # Nunca se inventan datos bancarios ni se guardan.
            return "<IBAN>"
        digest = value_hmac(entity_type, value, salt=self._salt)
        row = self._store.get_or_create(entity_type, digest, lambda attempt: self._pseudonym(entity_type, digest, attempt), source)
        self._used[(entity_type, row.pseudonym)] = digest
        return row.pseudonym

    def apply(self, text: str, *, source_name: str, source_id: str) -> PseudonymResult:
        if self._analyzer is None:
            self._analyzer = presidio_analyzer()
        spans = resolve_overlaps(_spans(text, self._analyzer, get_settings().PII_SCORE_THRESHOLD))
        source = {"source_name": source_name, "source_id": source_id}
        # De derecha a izquierda: sustituir no invalida los desplazamientos de los span anteriores.
        for span in reversed(spans):
            text = text[: span.start] + self._replacement(span.entity_type, text[span.start : span.end], source) + text[span.end :]
        entities = sorted({s.entity_type for s in spans})
        log.info("pseudonymized", source_name=source_name, entities=entities, replacements=len(spans))
        return PseudonymResult(text=text, entities=entities)
