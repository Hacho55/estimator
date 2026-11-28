"""Política de fallos como dato (plan de la sesión 6, §4.4).

Cada código de fallo o de reparación tiene un destino. Cambiar la política es cambiar esta
tabla, no el código que enruta. Ningún valor de esta tabla es un dato del registro.
"""

from __future__ import annotations

from typing import Literal

Destination = Literal["repair", "quarantine", "discard", "field_unknown"]

# Cuando un registro acumula varios fallos gana el destino más severo.
DISCARD_WINS: tuple[str, ...] = ("discard", "quarantine", "valid")

POLICY: dict[str, Destination] = {
    # --- Reparar en clean(): se recupera sin perder significado.
    "days_to_hours": "repair",
    "decimal_comma": "repair",
    "role_alias": "repair",
    "currency_normalized": "repair",
    "date_normalized": "repair",
    "case_normalized": "repair",
    "placeholder_to_null": "repair",
    "placeholder_item_dropped": "repair",
    "duplicate_technology": "repair",
    "duration_shape": "repair",
    "version_superseded": "repair",  # Mismo budget_id y misma autoridad: gana la versión más reciente.
    # --- Válido, pero el campo se marca desconocido en los metadatos.
    "field_unknown": "field_unknown",
    # --- Cuarentena: puede ser legítimo y lo decide una persona.
    "unknown_role": "quarantine",  # Rol fuera de RATE_CARD tras los alias (antes: coste 0 en silencio).
    "possible_duplicate": "quarantine",  # Se emite como ``possible_duplicate:<otro_id>``.
    "client_unknown": "quarantine",  # Cliente en blanco o TBD: no se puede cruzar.
    "placeholder_required": "quarantine",  # Un campo obligatorio llegó como TBD / N/A.
    "hours_outlier": "quarantine",  # Más de 10 veces la mediana de su tipo de proyecto.
    "invalid_currency": "quarantine",
    "invalid_unit": "quarantine",  # Unidad de tarea que no es de horas ni de días: lo decide una persona.
    "invalid_date": "quarantine",
    # --- Descartar: no describe un proyecto terminado y comparable, o es un fallo estructural.
    "status_not_completed": "discard",
    "ratio_out_of_range": "discard",  # horas reales / estimadas fuera de [0,5; 3].
    "negative_amount": "discard",
    "negative_hours": "discard",
    "invalid_source_id": "discard",
    "invalid_version": "discard",  # Versión no entera, fuera de rango o ilegible.
    "duration_inverted": "discard",
    "total_mismatch": "discard",
    "unknown_field": "discard",  # Contrato estricto; en desarrollo ver DEV_OVERRIDES.
    "missing_field": "discard",
    "type_error": "discard",
    "invalid_enum": "discard",
    "out_of_range": "discard",
    "structural_error": "discard",
}

# Reparaciones que en realidad son fallos que detecta ``clean``: ``validate`` los enruta con la política.
REPAIR_FAILURES = frozenset({"invalid_unit", "invalid_version"})

# El contrato no se relaja; se relaja la política (artículo, §4.4). Solo con ``dev=True``.
DEV_OVERRIDES: dict[str, Destination] = {"unknown_field": "quarantine"}

# Se informan pero no cambian el destino del registro.
REPORT_ONLY = frozenset({"k_anonymity_risk"})

# Proporción real / estimada admitida (§4.3) y umbral de atípicos por tipo de proyecto.
RATIO_RANGE = (0.5, 3.0)
OUTLIER_FACTOR = 10.0  # Caza errores gruesos (un cero de más), no proyectos grandes.
OUTLIER_MIN_GROUP = 5
# Contra los ejemplos del CAG (sin project_type): mismo client_key y título parecido.
DUPLICATE_TITLE_SIMILARITY = 0.6
# Dentro del corpus: mismo client_key y project_type, y título o resumen casi iguales.
DUPLICATE_CORPUS_TITLE_SIMILARITY = 0.85
DUPLICATE_CORPUS_SUMMARY_SIMILARITY = 0.75
# Mismo cliente y tipo con años de diferencia es un encargo recurrente, no un duplicado.
DUPLICATE_CORPUS_MAX_DAYS = 180
K_ANONYMITY_MIN = 2


def base_code(code: str) -> str:
    """``possible_duplicate:BUDGET-…`` -> ``possible_duplicate``."""
    return code.split(":", 1)[0]


def destination_for(code: str, *, dev: bool = False) -> Destination:
    key = base_code(code)
    if dev and key in DEV_OVERRIDES:
        return DEV_OVERRIDES[key]
    return POLICY.get(key, "discard")  # Un código sin política es un fallo estructural.


def resolve(destinations: list[str]) -> str:
    """``discard`` > ``quarantine`` > ``valid`` (``DISCARD_WINS``)."""
    for candidate in DISCARD_WINS:
        if candidate in destinations:
            return candidate
    return "valid"
