"""Nombres de cliente en el texto libre: directorio y red por forma jurídica (ADR 0007).

El presupuesto minimiza el cliente como campo, pero propuestas y reuniones lo citan en la prosa.
Presidio no cubre organizaciones ni ve bien los nombres en mayúsculas, así que se busca con el
directorio que sale del propio histórico (en memoria; nunca se escribe) y, para los que no
están en él, con la forma jurídica.

Un cliente potencial sin presupuesto no está en el directorio y puede no llevar forma jurídica: se
reconoce por la filiación de una persona ya detectada («Ana Ruiz, de Aeroestructuras del Tajo»).

* Empresa u organismo → ``<CLIENTE>``: no identifica, no se mapea y no hay nada que olvidar.
* Autónomo → ``PERSON``: es una persona física y sigue el camino de los seudónimos.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from app.ingestion.cleaning import normalize
from app.services import guardrails

ORGANIZATION = "CLIENTE"
PERSON = "PERSON"
FREELANCER_KIND = "freelancer"
SHORT_NAME = 4

_COMBINING = "[\u0300-\u036f]*"
_LEGAL_SUFFIX = r"(?:[\s,]+s\.?\s?(?:l\.?(?:\s?n\.?\s?e\.?|\s?u\.?)?|a\.?(?:\s?u\.?)?))?"
_WORD = r"(?!(?:CON|PARA|POR|EN)\b)[A-ZÁÉÍÓÚÜÑ][\w&'’-]*"
_LINK = r"(?:(?:de|del|la|las|los|el|y|e|&)[ \t]+){0,3}"
_FIRST = rf"(?!(?:De|Del|La|Las|Los|El|Y|E|En|Con|Para|Por|Un|Una|Al|A)\b){_WORD}"
_DOTTED = r"[Ss]\.[ ]?[Ll]\.(?:[ ]?[Nn]\.[ ]?[Ee]\.|[ ]?[Uu]\.)?|[Ss]\.[ ]?[Aa]\.(?:[ ]?[Uu]\.)?"
_PLAIN = r"SLNE|SLU?|SAU?"
# Empresas que no están en el directorio: palabras en mayúscula seguidas de la forma jurídica. Sin puntos ni coma
# hacen falta dos palabras («Servidor SA» no es una empresa).
LEGAL_FORM_RE = re.compile(
    rf"(?<!\w)(?:{_FIRST}(?:[ \t]+{_LINK}{_WORD}){{0,6}}(?:,?[ \t]+(?:{_DOTTED})|,[ \t]+(?:{_PLAIN}))"
    rf"|{_FIRST}(?:[ \t]+{_LINK}{_WORD}){{1,6}}[ \t]+(?:{_PLAIN}))(?!\w)"
)

_AFFILIATION_RE = re.compile(rf",[ \t]+(?:de|del|de parte de|en nombre de|en representación de)[ \t]+(?:(?:la|el|los|las)[ \t]+)?"
                             rf"(?P<org>{_WORD}(?:[ \t]+(?:(?:para|por)[ \t]+(?:la|el|los|las)[ \t]+)?{_LINK}{_WORD}){{0,6}})")


@dataclass(frozen=True)
class ClientSpan:
    entity_type: str
    start: int
    end: int
    value: str | None = None  # Autónomos: clave sin acentos ni mayúsculas, para que toda grafía comparta correspondencia.


def _fold(text: str) -> str:
    """Sin acentos y en minúsculas, **con la misma longitud**: los desplazamientos valen para el original."""
    return "".join(unicodedata.normalize("NFD", char)[0].casefold()[:1] or char for char in text)


def _pattern(key: str) -> str:
    tokens = ["".join(re.escape(char) + _COMBINING for char in token) for token in key.split()]
    return r"[\W_]{1,10}".join(tokens)  # Holgura para espacios de maquetación.


def _usable(name: object, key: str) -> bool:
    if not isinstance(name, str) or normalize.is_null_placeholder(name) or len(key) < 2:
        return False
    # Un nombre de una sola palabra que además es una tecnología destrozaría el texto técnico.
    return " " in key or not guardrails.is_tech_term(key)


class ClientDirectory:
    """Nombres de cliente conocidos. ``names`` son pares ``(nombre, tipo)`` tal como vienen en el histórico."""

    def __init__(self, names: Iterable[tuple[str, str]] = ()) -> None:
        kinds: dict[str, str] = {}
        for name, kind in names:
            key = normalize.client_key(name) if isinstance(name, str) else ""
            if _usable(name, key):
                # Persona en algún registro: persona siempre, sea cual sea el orden de lectura.
                label = PERSON if kind == FREELANCER_KIND or kinds.get(key) == PERSON else ORGANIZATION
                kinds[key] = label
        self._size = len(kinds)
        self._patterns = [
            (label, self._compile([key for key, kind in kinds.items() if kind == label], suffix))
            for label, suffix in ((ORGANIZATION, _LEGAL_SUFFIX), (PERSON, ""))
        ]

    @staticmethod
    def _compile(keys: list[str], suffix: str) -> re.Pattern[str] | None:
        if not keys:
            return None
        longest_first = sorted(keys, key=lambda key: (-len(key), key))
        return re.compile(rf"(?<!\w)(?:{'|'.join(map(_pattern, longest_first))}){suffix}(?!\w)")

    def __len__(self) -> int:
        return self._size

    def spans(self, text: str) -> list[ClientSpan]:
        folded = _fold(text)
        found: list[ClientSpan] = []
        for label, pattern in self._patterns:
            for match in pattern.finditer(folded) if pattern is not None else ():
                key = normalize.client_key(match.group())
                written = text[match.start() : match.end()]
                # Un nombre muy corto («3M», «Li») en minúsculas sería cualquier abreviatura o sílaba.
                if len(key) < SHORT_NAME and not (written.isupper() or (label == PERSON and written[:1].isupper())):
                    continue
                # La clave es la identidad: no cambia aunque el histórico añada otra grafía del mismo nombre.
                found.append(ClientSpan(label, match.start(), match.end(), key if label == PERSON else None))
        return found + [ClientSpan(ORGANIZATION, m.start(), m.end()) for m in LEGAL_FORM_RE.finditer(text)]


def affiliations(text: str, people: Iterable[tuple[int, int]], registered: Iterable[tuple[int, int]] = ()) -> list[ClientSpan]:
    """Organización citada justo detrás de una persona detectada. Si lo citado es otra persona, sigue siendo persona.

    ``registered`` son las personas del directorio: lo citado se recorta antes de la primera, que conserva su correspondencia.
    """
    people, starts = set(people), sorted(start for start, _ in registered)
    found = []
    for _, end in people:
        match = _AFFILIATION_RE.match(text, end)
        if match is None or guardrails.is_tech_term(match["org"]):
            continue
        start, stop = match.span("org")
        stop = next((s for s in starts if start <= s < stop), stop)
        # Una detección parcial («Tajo») no destapa el resto del nombre.
        if start < stop and not any(p_start <= start and stop <= p_end for p_start, p_end in people):
            found.append(ClientSpan(ORGANIZATION, start, start + len(text[start:stop].rstrip())))
    return found
