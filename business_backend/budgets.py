"""Presupuestos históricos crudos: lectura best-effort de la versión de cada documento.

El backend es el dueño de los documentos y los guarda tal cual (con sus defectos).
"""

from __future__ import annotations

import math
import re
from typing import Any

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def parse_number(value: Any) -> float | None:
    """Número desde ``40``, ``"7,5"`` o ``"26400 €"``; ``None`` si no hay forma de leerlo."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        match = _NUMBER.search(value)
        if match:
            return float(match.group().replace(",", "."))
    return None


def parse_version(value: Any) -> int | None:
    """Versión desde ``2``, ``"2"`` o ``"v2"``."""
    number = parse_number(value)
    return int(number) if number is not None and number >= 0 else None
