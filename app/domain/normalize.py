"""Reglas de negocio de normalización: una sola implementación para el CAG y la ingesta.

Pura y sin pandas: la usan el camino online (``app/context/preprocessing.py``) y la ingesta.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime

from app.domain.rates import RATE_CARD

HOURS_PER_DAY = 8

ROLE_ALIASES = {
    "frontend": "frontend",
    "front": "frontend",
    "front-end": "frontend",
    "backend": "backend",
    "back": "backend",
    "back-end": "backend",
    "fullstack": "fullstack",
    "full-stack": "fullstack",
    "full stack": "fullstack",
    "ux_ui": "ux_ui",
    "ux": "ux_ui",
    "ui": "ux_ui",
    "ux/ui": "ux_ui",
    "diseñador ux": "ux_ui",
    "diseñador de ux": "ux_ui",
    "diseñador ui": "ux_ui",
    "qa": "qa",
    "calidad": "qa",
    "devops": "devops",
    "pm": "pm",
    "product manager": "pm",
    # Variantes del histórico de presupuestos (ingesta). No aparecen en los ejemplos del CAG.
    "desarrollador front": "frontend",
    "backend dev": "backend",
    "fullstack dev": "fullstack",
    "ui/ux": "ux_ui",
    "diseño": "ux_ui",
    "tester": "qa",
    "testing": "qa",
    "sysadmin cloud": "devops",
    "infra": "devops",
    "jefe de proyecto": "pm",
    "project manager": "pm",
}

# Nulos disfrazados: valores que significan «no se sabe» y no deben leerse como datos.
NULL_PLACEHOLDERS = frozenset({"", "tbd", "n/a", "-", "pendiente"})

DAY_UNITS = frozenset({"days", "day", "dias", "días", "dia", "día", "d"})
HOUR_UNITS = frozenset({"hours", "hour", "h", "horas", "hora"})
MAX_VERSION = 999_999
_ASCII_VERSION = re.compile(r"v?([0-9]{1,6})")


class UnsupportedUnit(ValueError):
    """La unidad de una tarea no es de horas ni de días: no se adivina."""
_CURRENCIES = {
    "eur": "EUR",
    "€": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "usd": "USD",
    "$": "USD",
    "dolar": "USD",
    "dolares": "USD",
    "dólares": "USD",
    "gbp": "GBP",
    "£": "GBP",
}
_LEGAL_FORMS = frozenset({"sl", "sa", "slu", "slne", "sau"})
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%b %d %Y", "%b %d, %Y")


def parse_quantity(value: float | str) -> float:
    """Número con coma decimal o separador de miles. ``ValueError`` si no se puede."""
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = value.strip().replace(" ", "")
        if "," in text and "." in text:
            text = text.replace(".", "").replace(",", ".")
        elif "," in text:
            text = text.replace(",", ".")
        number = float(text)
    if not math.isfinite(number):  # ``nan`` e ``inf`` también se parsean como float: no son cantidades.
        raise ValueError("cantidad no finita")
    return number


def parse_version(value: object) -> int | None:
    """Versión entera acotada (1…``MAX_VERSION``) desde ``2``, ``"2"``, ``"v2"`` o ``2.0``; ``None`` si no es legible.

    Solo dígitos ASCII: ``str.isdigit`` acepta ``"²"`` y ``int()`` lo rechaza con una excepción.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        value = int(value) if math.isfinite(value) and value.is_integer() else None
    if isinstance(value, int):
        return value if 1 <= value <= MAX_VERSION else None
    if isinstance(value, str):
        match = _ASCII_VERSION.fullmatch(value.strip().lower())
        if match:
            number = int(match[1])
            return number if 1 <= number <= MAX_VERSION else None
    return None


def to_hours(quantity: float | str, unit: str | None = None) -> float:
    """Horas con dos decimales; un día son ``HOURS_PER_DAY`` horas.

    Unidades admitidas: horas (``hours``, ``h``, ``horas``) y días (``days``, ``días``, ``d``). Sin unidad (``None`` o
    en blanco) son horas; cualquier otra lanza ``UnsupportedUnit``.
    """
    key = unit.strip().lower() if isinstance(unit, str) else unit
    if key is not None and key != "" and not isinstance(key, str):
        raise UnsupportedUnit("unidad no textual")
    hours = parse_quantity(quantity)
    if key in DAY_UNITS:
        hours *= HOURS_PER_DAY
    elif key and key not in HOUR_UNITS:
        raise UnsupportedUnit("unidad no admitida")
    result = round(hours, 2)
    if not math.isfinite(result):
        raise ValueError("horas no finitas")
    return result


def canonical_role(role: str) -> str | None:
    """Rol canónico (clave de ``RATE_CARD``) o ``None`` si no existe tras los alias."""
    key = role.strip().lower()
    canonical = ROLE_ALIASES.get(key, key.replace(" ", "_"))
    return canonical if canonical in RATE_CARD else None


def normalize_currency(value: str) -> str | None:
    """``EUR``, ``USD`` o ``GBP``; ``None`` si la moneda no se reconoce."""
    return _CURRENCIES.get(value.strip().lower())


def parse_date(value: str | date) -> date | None:
    """Fechas ISO, ``dd/mm/yyyy`` y ``Mon dd yyyy``. ``None`` si no se reconoce."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = value.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def is_null_placeholder(value: object) -> bool:
    """Cadena que dice «no se sabe» (TBD, N/A, -, pendiente, vacía o en blanco)."""
    return isinstance(value, str) and value.strip().lower() in NULL_PLACEHOLDERS


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def client_key(name: str) -> str:
    """Clave para cruzar clientes: minúsculas, sin acentos ni forma jurídica. No se muestra."""
    text = _strip_accents(name).lower()
    text = re.sub(r"\b([a-z])\.", r"\1", text)  # "s.l." -> "sl"
    tokens = re.sub(r"[^a-z0-9]+", " ", text).split()
    while tokens and tokens[-1] in _LEGAL_FORMS:
        tokens.pop()
    return " ".join(tokens)


def client_kind(value: object) -> str:
    """Tipo de cliente sin espacios ni mayúsculas. La misma lectura para la limpieza y para saber quién es persona."""
    return value.strip().lower() if isinstance(value, str) else ""


def tech_key(name: str) -> str:
    """Clave de una tecnología para filtrar y deduplicar (``Node.js`` y ``nodejs`` coinciden)."""
    return re.sub(r"[\s.\-_/]+", "", _strip_accents(name).lower())
