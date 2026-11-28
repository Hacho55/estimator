"""Árbol de decisión CAG / HYBRID / RAG con los números medidos del estimador.

Adaptado de la referencia del curso (cuatro ejes). Adaptación nuestra: con una parte estática
pequeña y estable (`has_static_core`), un veredicto RAG se convierte en HYBRID, porque las
tarifas, reglas y plantillas se quedan en el prompt y solo el histórico va a recuperación.
Números: docs/CAG_LIMITS.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Architecture = Literal["CAG", "HYBRID", "RAG"]
VOLUME_THRESHOLD = 0.7


@dataclass(frozen=True)
class CorpusProfile:
    tokens: int
    refresh_days: int  # Cada cuántos días cambia el corpus.
    traceability_required: bool
    per_user_access: bool
    usage_ratio: float = 1.0  # Fracción del corpus que una consulta usa de verdad.
    selection_ok: bool = True  # ¿Se elige lo pertinente con los topes de producción?
    has_static_core: bool = False


@dataclass(frozen=True)
class ModelProfile:
    context_window: int
    cost_per_turn_usd: float
    budget_per_turn_usd: float
    latency_s: float
    latency_sla_s: float
    latency_cause: str = "entrada"  # "entrada" o "salida".


@dataclass(frozen=True)
class CAGViability:
    fits_window: bool
    cost_ok: bool
    latency_ok: bool
    selection_ok: bool

    @property
    def viable(self) -> bool:
        return self.fits_window and self.cost_ok and self.latency_ok and self.selection_ok

    def failing_constraints(self) -> list[str]:
        names = {
            "ventana": self.fits_window,
            "coste": self.cost_ok,
            "latencia": self.latency_ok,
            "selección": self.selection_ok,
        }
        return [name for name, ok in names.items() if not ok]


def assess_cag_viability(corpus: CorpusProfile, model: ModelProfile) -> CAGViability:
    return CAGViability(
        fits_window=corpus.tokens <= model.context_window,
        cost_ok=model.cost_per_turn_usd <= model.budget_per_turn_usd,
        latency_ok=model.latency_s <= model.latency_sla_s,
        selection_ok=corpus.selection_ok,
    )


def recommend_architecture(corpus: CorpusProfile, model: ModelProfile) -> Architecture:
    viability = assess_cag_viability(corpus, model)
    rag_pressure = (
        corpus.refresh_days < 7
        or corpus.traceability_required
        or corpus.per_user_access
        or corpus.tokens / model.context_window > VOLUME_THRESHOLD
    )
    # Toda recomendación CAG exige que CAG sea viable (ventana, coste, latencia y selección).
    if viability.viable and not rag_pressure:
        return "CAG"
    # RAG gana; si hay un núcleo estático pequeño, ese núcleo se queda en CAG.
    return "HYBRID" if corpus.has_static_core else "RAG"


ESTIMADOR_MEDIDO = (
    CorpusProfile(
        tokens=108_000,  # 400 estimaciones.
        refresh_days=7,
        traceability_required=True,
        per_user_access=True,
        selection_ok=False,  # Con los topes de producción el ejemplo pertinente cae en silencio.
        has_static_core=True,  # Tarifas, reglas y plantillas.
    ),
    ModelProfile(
        context_window=128_000,
        cost_per_turn_usd=0.544,
        budget_per_turn_usd=0.05,
        latency_s=45.0,
        latency_sla_s=25.0,
        latency_cause="salida",  # 8–16 k tokens de salida; RAG no lo arregla.
    ),
)


def main() -> int:
    corpus, model = ESTIMADOR_MEDIDO
    viability = assess_cag_viability(corpus, model)
    print("Perfil ESTIMADOR_MEDIDO (docs/CAG_LIMITS.md)")
    print(f"  volumen: {corpus.tokens / model.context_window:.0%} de la ventana (umbral {VOLUME_THRESHOLD:.0%})")
    print(f"  coste: {model.cost_per_turn_usd} USD frente a {model.budget_per_turn_usd}")
    print(f"  latencia: {model.latency_s} s frente a {model.latency_sla_s} s (causa: {model.latency_cause})")
    print(f"viable = {viability.viable}")
    print(f"restricciones que fallan: {', '.join(viability.failing_constraints())}")
    print(f"recomendación: {recommend_architecture(corpus, model)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
