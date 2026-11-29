"""Seudonimización consistente del texto libre (ADR 0007, punto 5).

El mismo valor original recibe el mismo seudónimo en todo el corpus. El seudónimo sale del
propio HMAC del valor (semilla de Faker), así que no depende del orden de proceso ni usa
``random`` sin semilla. Nunca se registra ni se guarda un valor original: la tabla solo
conserva tipo, HMAC, seudónimo y fuentes.

Motor de detección: el analizador de Presidio de ``app.privacy`` (una sola configuración,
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
from app.domain.labels import AMBIGUOUS_WORDS, COMMON_WORDS, KNOWN_LABELS
from app.ingestion.pii.clients import ORGANIZATION, PERSON, ClientDirectory, affiliations
from app.ingestion.pii.hashing import budget_ref, value_hmac
from app.persistence.repositories import MappingStore
from app.privacy import detector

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
# Teléfono español (9 cifras, con o sin +34) más estricto que el del detector: no se come años ni importes.
_PHONE_HEAD = r"(?<![\w.])(?:\+34[\s-]?)?[6-9]\d{2}"
# Fijos con prefijo de dos cifras agrupados 2-3-2-2 (``+34 91 555 01 42``).
_PHONE_LANDLINE = r"(?<![\w.])(?:\+34[\s-]?)?[89]\d[\s-]?\d{3}(?:[\s-]?\d{2}){2}(?!\w)"
PHONE_ES_RE = re.compile(
    rf"{_PHONE_HEAD}(?:[\s-]?\d{{3}}){{2}}(?!\w)|{_PHONE_HEAD}(?:[\s-]?\d{{2}}){{3}}(?!\w)|{_PHONE_LANDLINE}"
)

_REGEX_NET = (
    (detector.EMAIL_RE, "EMAIL", 0.95),
    (detector.IBAN_RE, "IBAN", 0.95),
    (detector.DNI_RE, "DNI", 0.9),
    (detector.NIE_RE, "DNI", 0.9),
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
    generic: bool = False  # Resto de un solapamiento sin valor fiable: se tacha con ``<TIPO>`` y no se mapea.
    value: str | None = None  # Valor con el que se mapea si no es el texto (clave de un autónomo registrado).


@dataclass(frozen=True)
class PseudonymResult:
    text: str
    entities: list[str]


Analyzer = Callable[[str], list[Any]]
"""Devuelve objetos con ``entity_type``, ``start``, ``end`` y ``score`` (p. ej. ``RecognizerResult``)."""


def presidio_analyzer() -> Analyzer:
    """Analizador compartido de ``app.privacy`` (``es_core_news_md``). Falla si Presidio no está disponible:
    seudonimizar sin detectar personas dejaría nombres reales en el corpus."""
    analyzer = detector.presidio_analyzer()
    if analyzer is None:
        raise RuntimeError("presidio_unavailable: la ingesta no seudonimiza solo con regex")

    def analyze(text: str) -> list[Any]:
        return analyzer.analyze(text=text, language="es", entities=PRESIDIO_ENTITIES, score_threshold=0.0)

    return analyze


def _regex_spans(text: str) -> list[Span]:
    return [Span(label, m.start(), m.end(), score) for pattern, label, score in _REGEX_NET for m in pattern.finditer(text)]


_PHRASE_START = re.compile(r"(?:^|[.:;,(]\s*|\n)$")
_PREPOSITION_NEXT = re.compile(r"\s+(?:de|del|con|en|para)\b")
# «Cadena de clínicas», pero no «Cadena de Acme» ni «Cadena en la reunión»: de una palabra que también es apellido solo vale
# un complemento en minúscula o una cantidad.
_NOUN_NEXT = re.compile(r"\s+(?:de\s+[a-záéíóúüñ\d]|con\s+(?:\d|(?:unos|unas|varios|varias|decenas|cientos|miles|más)\b))")


def _is_not_a_name(text: str, start: int, end: int) -> bool:
    """Tecnologías; etiquetas tal como las escribe el código (en minúsculas); y palabras del dominio que abren una frase y
    siguen con una preposición («Cadena de clínicas»). «Lo firmó Cadena» o «Cadena aprobó» sí son personas."""
    value = text[start:end]
    if detector.is_tech_term(value) or value in KNOWN_LABELS:
        return True
    word = value.casefold()
    if word not in COMMON_WORDS | AMBIGUOUS_WORDS or not _PHRASE_START.search(text[:start]):
        return False
    return bool((_NOUN_NEXT if word in AMBIGUOUS_WORDS else _PREPOSITION_NEXT).match(text, end))


def _spans(text: str, analyzer: Analyzer, threshold: float, clients: ClientDirectory) -> list[Span]:
    spans: list[Span] = []
    for item in analyzer(text):
        label = CANONICAL.get(item.entity_type)
        if label is None or item.score < threshold:
            continue
        if label == "PERSON" and _is_not_a_name(text, item.start, item.end):
            continue
        spans.append(Span(label, item.start, item.end, item.score))
    # Las organizaciones se tachan sin mapear; los autónomos son personas y siguen el camino de PERSON.
    clients_found = clients.spans(text)
    people = [(p.start, p.end) for p in (*spans, *clients_found) if p.entity_type == PERSON]
    clients_found += affiliations(text, people, [(c.start, c.end) for c in clients_found if c.value])
    spans += [Span(c.entity_type, c.start, c.end, generic=c.entity_type != PERSON, value=c.value) for c in clients_found]
    return spans + _regex_spans(text)


def _priority(span: Span) -> int:
    """Estructurados, cliente, persona registrada en el histórico y, al final, persona supuesta por el detector."""
    if span.entity_type == PERSON:
        return 2 if span.value else 3
    return 1 if span.entity_type == ORGANIZATION else 0


def resolve_overlaps(spans: list[Span]) -> list[Span]:
    """Ganan los estructurados (email, DNI…), luego CLIENTE y al final PERSON; entre iguales, el más largo, el de más puntuación y el primero."""
    chosen: list[Span] = []
    for span in sorted(spans, key=lambda s: (_priority(s), -(s.end - s.start), -s.score, s.start)):
        if span.end > span.start and all(span.end <= c.start or span.start >= c.end for c in chosen):
            chosen.append(span)
    return sorted(chosen, key=lambda s: s.start)


def _leftover_spans(text: str, spans: list[Span], chosen: list[Span]) -> list[Span]:
    """Tramos detectados que ningún ganador cubre: se publica la unión de lo detectado, nunca un resto en claro."""
    taken = list(chosen)
    rest: list[Span] = []
    for span in sorted(set(spans) - set(chosen), key=lambda s: (-(s.end - s.start), -s.score, s.start)):
        pieces = [(span.start, span.end)]
        for other in taken:
            pieces = [
                (a, b)
                for start, end in pieces
                for a, b in ((start, min(end, other.start)), (max(start, other.end), end))
                if a < b
            ]
        for start, end in pieces:
            while start < end and not text[start].isalnum():
                start += 1
            while end > start and not text[end - 1].isalnum():
                end -= 1
            if start == end:
                continue
            whole = not (start and text[start - 1].isalnum() and text[start].isalnum()) and not (
                end < len(text) and text[end - 1].isalnum() and text[end].isalnum()
            )
            # Si otro span desborda al nombre no se sabe cuál es el valor completo: se tacha y no queda nada que olvidar.
            cut = any(o.start < span.end < o.end or o.start < span.start < o.end for o in chosen)
            # «Dña. Inés Marín»: ganó el nombre registrado y lo que sobra es un tratamiento, no otra persona.
            cut = cut or any(o.value and span.start <= o.start and o.end <= span.end for o in chosen)
            mappable = span.entity_type == "PERSON" and whole and not cut
            piece = Span(span.entity_type, start, end, span.score, generic=not mappable)
            rest.append(piece)
            taken.append(piece)
    return rest


class Pseudonymizer:
    def __init__(
        self,
        store: MappingStore,
        *,
        salt: str | None = None,
        locale: str | None = None,
        analyzer: Analyzer | None = None,
    ) -> None:
        self._store = store
        self._salt = salt
        self._locale = locale or get_settings().PSEUDONYM_FAKER_LOCALE
        self._analyzer = analyzer
        self._faker: Any = None
        # Índice inverso de esta ejecución: (tipo, seudónimo) → HMAC. Guarda contra colisiones.
        self._used: dict[tuple[str, str], str] = {}

    def uses(self, store: MappingStore) -> bool:
        """¿Escribe en ``store`` con la sal de la configuración? Si no, el olvido no encontraría sus filas."""
        return self._store is store and self._salt in (None, get_settings().PSEUDONYM_HASH_SALT.get_secret_value())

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
        if entity_type == "BUDGET_ID":  # No es dato personal: el id opaco del presupuesto, sin mapear, para que enlace.
            return budget_ref(value)  # Con la sal de los ids del corpus, no la de esta tabla.
        digest = value_hmac(entity_type, value, salt=self._salt)
        row = self._store.get_or_create(entity_type, digest, lambda attempt: self._pseudonym(entity_type, digest, attempt), source)
        self._used[(entity_type, row.pseudonym)] = digest
        return row.pseudonym

    def apply(self, text: str, *, source_name: str, source_id: str, clients: ClientDirectory | None = None) -> PseudonymResult:
        if self._analyzer is None:
            self._analyzer = presidio_analyzer()
        found = _spans(text, self._analyzer, get_settings().PII_SCORE_THRESHOLD, clients or ClientDirectory())
        chosen = resolve_overlaps(found)
        spans = sorted(chosen + _leftover_spans(text, found, chosen), key=lambda s: s.start)
        source = {"source_name": source_name, "source_id": source_id}
        # De derecha a izquierda: sustituir no invalida los desplazamientos de los span anteriores.
        for span in reversed(spans):
            value = span.value or text[span.start : span.end]
            new = f"<{span.entity_type}>" if span.generic else self._replacement(span.entity_type, value, source)
            text = text[: span.start] + new + text[span.end :]
        entities = sorted({s.entity_type for s in spans})
        log.info("pseudonymized", source_name=source_name, entities=entities, replacements=len(spans))
        return PseudonymResult(text=text, entities=entities)
