"""Fuente CAG: la tabla de tarifas y los ejemplos fijos, el mismo texto en cada llamada (ADR 0012).

Los ejemplos son texto escrito a mano en ``app/prompts/estimation/examples.md``. Cambiarlos
cambia el prompt de todas las versiones, y su huella (``tests/prompts/test_prompt_fingerprints.py``).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.domain.rates import RATE_CARD
from app.schemas.context import ContextBlock

EXAMPLES_PATH = Path(__file__).resolve().parents[1] / "prompts" / "estimation" / "examples.md"


def _format_number(value: float) -> str:
    rounded = round(value)
    if abs(value - rounded) < 0.05:
        return f"{rounded:,}".replace(",", ".")
    return f"{value:.1f}".replace(".", ",")


def render_rate_card() -> str:
    lines = ["Tabla de tarifas de la empresa (EUR por hora):"]
    for role, entry in RATE_CARD.items():
        lines.append(
            f"- {role}: {_format_number(entry['rate_eur_hour'])} EUR/hora "
            f"(rango {_format_number(entry['min_eur_hour'])}-{_format_number(entry['max_eur_hour'])})"
        )
    return "\n".join(lines)


@lru_cache(maxsize=1)
def get_context_block() -> ContextBlock:
    return ContextBlock(static_text=render_rate_card(), examples_text=EXAMPLES_PATH.read_text(encoding="utf-8"))
