"""Presupuestos históricos crudos: lectura best-effort para derivar ``projects``.

El backend es el dueño de los documentos y los guarda tal cual (con sus defectos);
este módulo solo intenta sacar de ellos una fila de proyecto y, si no puede, la descarta.
"""

from __future__ import annotations

import math
import re
from typing import Any

HOURS_PER_DAY = 8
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


def total_hours(document: dict) -> float:
    """Suma las tareas de todas las fases; ignora las ilegibles o negativas."""
    total = 0.0
    for phase in document.get("phases") or []:
        for task in (phase or {}).get("tasks") or []:
            quantity = parse_number((task or {}).get("quantity"))
            unit = str((task or {}).get("unit") or "hours").strip().casefold()
            if quantity is None or quantity < 0:
                continue
            total += quantity * HOURS_PER_DAY if unit.startswith("day") or unit.startswith("d") else quantity
    return total


def _weeks(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("max") if value.get("max") is not None else value.get("min")
    number = parse_number(value)
    return max(1, math.ceil(number)) if number is not None and number > 0 else None


def _margin(value: Any) -> float:
    number = parse_number(value)
    if number is None:
        return 0.0
    return round(number / 100 if number > 1 else number, 4)


def _team_size(document: dict) -> int:
    count = 0
    for member in document.get("team") or []:
        number = parse_number((member or {}).get("count"))
        count += int(number) if number and number > 0 else 0
    return max(1, count)


def _risks(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip() and str(item).strip().upper() != "N/A"]


def project_row(budget_id: str, chosen: dict, signed: dict | None) -> dict | None:
    """Fila de ``projects`` desde el documento elegido; ``None`` si no se puede leer.

    Las horas reales salen de las tareas de la versión elegida; las estimadas, del campo
    ``estimated_hours`` de la versión ``actual`` o, si no, de las tareas de la firmada.
    Sin versión ``actual`` ambas coinciden: no hay desviación que contar.
    """
    title = str(chosen.get("title") or "").strip()
    scope = str(chosen.get("summary") or title).strip()
    actual_hours = total_hours(chosen)
    if not title or actual_hours <= 0:
        return None
    estimated = parse_number(chosen.get("estimated_hours"))
    if estimated is None or estimated <= 0:
        estimated = total_hours(signed) if signed is not None else actual_hours
    if round(estimated) <= 0:  # Sin horas estimadas utilizables no se deriva el proyecto (la desviación no tendría sentido).
        return None
    weeks = _weeks(chosen.get("duration_weeks"))
    if weeks is None:
        return None
    technologies = [str(item).strip() for item in chosen.get("technologies") or [] if str(item).strip()]
    client = chosen.get("client") if isinstance(chosen.get("client"), dict) else {}
    return {
        "id": budget_id,
        "title": title,
        "client_name": str(client.get("name") or "").strip(),
        "status": "completed",
        "technologies": technologies,
        "scope_summary": scope,
        "team_size": _team_size(chosen),
        "estimated_hours": round(estimated),
        "actual_hours": round(actual_hours),
        "duration_weeks": weeks,
        "materialized_risks": _risks(chosen.get("materialized_risks")),
        "margin_pct": _margin(chosen.get("margin_pct")),
    }
