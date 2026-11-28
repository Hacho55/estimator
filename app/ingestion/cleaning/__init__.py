"""Limpieza, normalización y validación de la ingesta (sesión 6, fase 4).

Las reglas de negocio viven en ``normalize``; ``clean`` aplica coerciones permisivas;
``validate`` decide según ``policy``. Las importaciones son perezosas a propósito: ``normalize``
lo usa el camino online (CAG) y no debe arrastrar pandas ni Pandera.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_LAZY = {
    "clean_budget": "clean",
    "Repair": "clean",
    "clean_and_validate": "validate",
    "write_quarantine": "validate",
    "ValidationOutcome": "validate",
    "Rejected": "validate",
}

__all__ = sorted(_LAZY)


def __getattr__(name: str) -> Any:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f"{__name__}.{module}"), name)
