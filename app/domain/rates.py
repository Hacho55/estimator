"""Tarifas por rol: dato de referencia, sin lógica. Lo usan el prompt, los cálculos, la limpieza y las evals."""

from __future__ import annotations

RATE_CARD: dict[str, dict[str, float]] = {
    "frontend": {"rate_eur_hour": 55, "min_eur_hour": 45, "max_eur_hour": 70},
    "backend": {"rate_eur_hour": 60, "min_eur_hour": 50, "max_eur_hour": 80},
    "fullstack": {"rate_eur_hour": 65, "min_eur_hour": 55, "max_eur_hour": 85},
    "ux_ui": {"rate_eur_hour": 50, "min_eur_hour": 40, "max_eur_hour": 70},
    "qa": {"rate_eur_hour": 45, "min_eur_hour": 35, "max_eur_hour": 60},
    "devops": {"rate_eur_hour": 70, "min_eur_hour": 55, "max_eur_hour": 90},
    "pm": {"rate_eur_hour": 60, "min_eur_hour": 45, "max_eur_hour": 80},
}
