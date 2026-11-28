"""Coerciones permisivas sobre un presupuesto crudo. No decide nada: eso es de ``validate``.

Lo que no se puede arreglar se deja tal cual para que la validación estricta lo vea.
Cada cambio queda como ``Repair`` con el *tipo* de cambio, nunca con el valor (puede ser PII).
Aquí también se minimiza (ADR 0007): el nombre del cliente, el contacto, el margen, las
condiciones de pago y las notas internas no salen de esta función.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.ingestion.cleaning import normalize

# Se eliminan al limpiar. ``client`` se procesa aparte: de él sobreviven ``client_key`` y ``kind``.
MINIMIZED_FIELDS = ("client", "margin_pct", "payment_terms", "internal_notes")
_LOWER_FIELDS = ("status", "authority", "sector", "project_type")
_NUMBER_FIELDS = ("total_amount", "estimated_hours")


@dataclass(frozen=True)
class Repair:
    """Un cambio aplicado. ``after`` es un descriptor no sensible (``EUR``, ``hours``, ``None``)."""

    field: str
    before_kind: str
    after: str | None = None


def _number(value: Any, field: str, repairs: list[Repair]) -> Any:
    """Número con coma decimal o miles; lo que no se entiende se devuelve intacto."""
    if isinstance(value, bool) or not isinstance(value, str):
        return value
    if normalize.is_null_placeholder(value):
        repairs.append(Repair(field, "placeholder_to_null"))
        return None
    try:
        parsed = normalize.parse_quantity(value)
    except ValueError:
        return value
    if "," in value:
        repairs.append(Repair(field, "decimal_comma"))
    return parsed


def _text(value: Any, field: str, repairs: list[Repair]) -> Any:
    if not isinstance(value, str):
        return value
    if normalize.is_null_placeholder(value):
        repairs.append(Repair(field, "placeholder_to_null"))
        return None
    return value.strip()


def _clean_role(value: Any, field: str, repairs: list[Repair]) -> Any:
    if not isinstance(value, str):
        return value
    canonical = normalize.canonical_role(value)
    if canonical is None:
        repairs.append(Repair(field, "unknown_role"))
        return value.strip()
    if canonical != value:
        repairs.append(Repair(field, "role_alias", canonical))
    return canonical


def _clean_task(raw: Any, repairs: list[Repair]) -> Any:
    if not isinstance(raw, dict):
        return raw
    task = {key: value for key, value in raw.items() if key not in ("quantity", "unit", "hours")}
    if "role" in task:
        task["role"] = _clean_role(task["role"], "task.role", repairs)
    if "name" in task:
        task["name"] = _text(task["name"], "task.name", repairs)
    quantity = raw.get("quantity", raw.get("hours"))
    unit = raw.get("unit")  # Ausente o en blanco: horas.
    if "quantity" in raw or "hours" in raw:
        try:
            hours = normalize.to_hours(quantity, unit)
        except normalize.UnsupportedUnit:
            repairs.append(Repair("task.unit", "invalid_unit"))  # No se convierte: ``validate`` lo enruta a cuarentena.
            task["hours"] = quantity
        except (ValueError, TypeError, AttributeError):
            task["hours"] = quantity  # Que lo vea la validación estricta.
        else:
            task["hours"] = hours
            if isinstance(unit, str) and unit.strip().lower() in normalize.DAY_UNITS:
                repairs.append(Repair("task.hours", "days_to_hours", "hours"))
            if isinstance(quantity, str) and "," in quantity:
                repairs.append(Repair("task.hours", "decimal_comma"))
    return task


def _clean_phases(raw: Any, repairs: list[Repair]) -> Any:
    if not isinstance(raw, list):
        return raw
    phases = []
    for phase in raw:
        if not isinstance(phase, dict):
            phases.append(phase)
            continue
        cleaned = dict(phase)
        if isinstance(phase.get("tasks"), list):
            cleaned["tasks"] = [_clean_task(task, repairs) for task in phase["tasks"]]
        phases.append(cleaned)
    return phases


def _clean_team(raw: Any, repairs: list[Repair]) -> Any:
    if not isinstance(raw, list):
        return raw
    team = []
    for member in raw:
        if not isinstance(member, dict):
            team.append(member)
            continue
        cleaned = dict(member)
        if "role" in cleaned:
            cleaned["role"] = _clean_role(cleaned["role"], "team.role", repairs)
        for key in ("count", "dedication"):
            if key in cleaned:
                cleaned[key] = _number(cleaned[key], f"team.{key}", repairs)
        team.append(cleaned)
    return team


def _clean_duration(record: dict[str, Any], repairs: list[Repair]) -> None:
    """``duration_weeks`` llega como ``{min, max}`` o como un entero; se aplana."""
    if "duration_weeks" not in record:
        return
    raw = record.pop("duration_weeks")
    if isinstance(raw, dict):
        low, high = raw.get("min"), raw.get("max")
    else:
        low = high = raw
        if isinstance(raw, int) and not isinstance(raw, bool):
            repairs.append(Repair("duration_weeks", "duration_shape"))
    record["duration_weeks_min"] = _number(low, "duration_weeks_min", repairs)
    record["duration_weeks_max"] = _number(high, "duration_weeks_max", repairs)


def _clean_technologies(raw: Any, repairs: list[Repair]) -> Any:
    """Se conserva la escritura original de la primera aparición; ``tech_key`` solo deduplica."""
    if not isinstance(raw, list):
        return raw
    seen: set[str] = set()
    result = []
    for item in raw:
        if not isinstance(item, str):
            result.append(item)
            continue
        if normalize.is_null_placeholder(item):
            repairs.append(Repair("technologies", "placeholder_item_dropped"))
            continue
        key = normalize.tech_key(item)
        if key in seen:
            repairs.append(Repair("technologies", "duplicate_technology"))
            continue
        seen.add(key)
        result.append(item.strip())
    return result


def _clean_string_list(raw: Any, field: str, repairs: list[Repair]) -> Any:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return raw
    kept = []
    for item in raw:
        if isinstance(item, str) and normalize.is_null_placeholder(item):
            repairs.append(Repair(field, "placeholder_item_dropped"))
            continue
        kept.append(item.strip() if isinstance(item, str) else item)
    return kept


def _clean_materialized_risks(record: dict[str, Any], repairs: list[Repair]) -> None:
    """``None`` = desconocido, ``[]`` = ninguno. Una lista de solo ``N/A`` es desconocido."""
    raw = record.get("materialized_risks")
    if raw is None or not isinstance(raw, list):
        record["materialized_risks"] = raw
        return
    kept = [item for item in raw if not (isinstance(item, str) and normalize.is_null_placeholder(item))]
    if raw and not kept:
        record["materialized_risks"] = None
        repairs.append(Repair("materialized_risks", "field_unknown"))
        return
    if len(kept) != len(raw):
        repairs.append(Repair("materialized_risks", "placeholder_item_dropped"))
    record["materialized_risks"] = [item.strip() if isinstance(item, str) else item for item in kept]


def _clean_client(raw: Any, record: dict[str, Any], repairs: list[Repair]) -> None:
    client = raw if isinstance(raw, dict) else {}
    name = client.get("name")
    if isinstance(name, str) and not normalize.is_null_placeholder(name):
        key = normalize.client_key(name)
        record["client_key"] = key or None
    else:
        record["client_key"] = None
        repairs.append(Repair("client_key", "placeholder_to_null"))
    kind = client.get("kind")
    record["client_kind"] = kind.strip().lower() if isinstance(kind, str) else kind


def clean_budget(raw: dict[str, Any]) -> tuple[dict[str, Any], list[Repair]]:
    """Presupuesto crudo -> dict con la forma de ``BudgetRecord`` y la lista de reparaciones.

    Los campos desconocidos se conservan: es la validación estricta quien los rechaza.
    """
    repairs: list[Repair] = []
    record = {key: value for key, value in raw.items() if key not in MINIMIZED_FIELDS}
    _clean_client(raw.get("client"), record, repairs)

    for field in _LOWER_FIELDS:
        value = record.get(field)
        if isinstance(value, str) and value != value.strip().lower():
            record[field] = value.strip().lower()
            repairs.append(Repair(field, "case_normalized"))
    for field in ("title", "summary"):
        if field in record:
            record[field] = _text(record[field], field, repairs)
    profile = record.get("client_profile")
    if isinstance(profile, str):
        if normalize.is_null_placeholder(profile):
            record["client_profile"] = ""  # Perfil desconocido: válido, marcado field_unknown.
            repairs.append(Repair("client_profile", "field_unknown"))
        else:
            record["client_profile"] = profile.strip()

    if "version" in record:
        version = normalize.parse_version(record["version"])
        if version is None:
            repairs.append(Repair("version", "invalid_version"))  # Se descarta: ``validate`` aplica la política.
        else:
            record["version"] = version

    if "currency" in record and isinstance(record["currency"], str):
        currency = normalize.normalize_currency(record["currency"])
        if currency is not None:
            if currency != record["currency"]:
                repairs.append(Repair("currency", "currency_normalized", currency))
            record["currency"] = currency
        elif normalize.is_null_placeholder(record["currency"]):
            record["currency"] = None
            repairs.append(Repair("currency", "placeholder_to_null"))
    if "signed_at" in record and isinstance(record["signed_at"], str):
        if normalize.is_null_placeholder(record["signed_at"]):
            record["signed_at"] = None
            repairs.append(Repair("signed_at", "placeholder_to_null"))
        else:
            parsed = normalize.parse_date(record["signed_at"])
            if parsed is not None:
                if parsed.isoformat() != record["signed_at"]:
                    repairs.append(Repair("signed_at", "date_normalized", "iso"))
                record["signed_at"] = parsed.isoformat()

    for field in _NUMBER_FIELDS:
        if field in record:
            record[field] = _number(record[field], field, repairs)

    record["technologies"] = _clean_technologies(record.get("technologies"), repairs)
    record["phases"] = _clean_phases(record.get("phases"), repairs)
    record["team"] = _clean_team(record.get("team"), repairs)
    _clean_duration(record, repairs)
    for field in ("assumptions", "risks"):
        record[field] = _clean_string_list(record.get(field), field, repairs)
    _clean_materialized_risks(record, repairs)

    # El formato crudo no trae un campo de horas totales (solo ``total_amount``): ``total_hours`` se deriva siempre
    # de las tareas, no hay valor aportado con el que compararlo. Si una exportación futura lo trajera, habría que
    # conservarlo aquí y marcar ``total_mismatch`` en vez de pisarlo.
    phases = record["phases"]
    if isinstance(phases, list) and all(
        isinstance(p, dict)
        and isinstance(p.get("tasks"), list)
        and all(isinstance(t, dict) and isinstance(t.get("hours"), (int, float)) for t in p["tasks"])
        for p in phases
    ):
        record["total_hours"] = round(sum(t["hours"] for p in phases for t in p["tasks"]), 2)
    return record, repairs
