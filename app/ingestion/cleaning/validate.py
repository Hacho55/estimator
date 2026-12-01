"""Validación en dos niveles y enrutado según la política (plan de la sesión 6, §4.4 y §7.1).

* **Por registro**: ``BudgetRecord`` (Pydantic estricto) más las reglas de negocio que necesitan
  contexto (rol desconocido, estado, proporción real/estimada).
* **Por conjunto**: Pandera sobre la vista plana (atípicos), más versiones y duplicados.

pandas y Pandera solo se importan dentro de la función que los usa: nunca en el camino online.
Ningún ``Rejected`` ni el informe llevan valores crudos, solo códigos y rutas de campo.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import ValidationError

from app.config import get_settings
from app.domain import normalize
from app.ingestion.cleaning import policy
from app.ingestion.cleaning.clean import Repair, clean_budget
from app.schemas.ingestion import AUTHORITY_RANK, BudgetRecord

if TYPE_CHECKING:
    from app.schemas.ingestion import CatalogSource

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
SIZE_BUCKETS = ((200, "S"), (800, "M"), (2000, "L"))
PROMPT_EXAMPLES_PATH = Path(__file__).resolve().parents[3] / "data" / "catalog" / "prompt_examples.yaml"


@lru_cache(maxsize=1)
def _prompt_examples() -> list[dict[str, str]]:
    """Cliente y título de cada ejemplo del prompt (``app/prompts/estimation/examples.md`` no los lleva).

    Se valida al cargar: una clave mal escrita apagaría la regla de duplicados sin avisar.
    """
    data = yaml.safe_load(PROMPT_EXAMPLES_PATH.read_text(encoding="utf-8"))
    if data is None:
        data = []
    if not isinstance(data, list):
        raise ValueError(f"{PROMPT_EXAMPLES_PATH.name}: debe ser una lista de ejemplos.")
    for position, item in enumerate(data, start=1):
        if not isinstance(item, dict) or set(item) != {"id", "client_name", "title"}:
            raise ValueError(f"{PROMPT_EXAMPLES_PATH.name}: la entrada {position} necesita exactamente id, client_name y title.")
        if not all(isinstance(item[key], str) and item[key].strip() for key in item):
            raise ValueError(f"{PROMPT_EXAMPLES_PATH.name}: la entrada {position} tiene un campo vacío.")
    return data


@dataclass
class Rejected:
    """Registro que no entra. Sin valores crudos: identificador, versión, códigos y motivos."""

    budget_id: str
    version: int | None
    codes: list[str]
    reasons: list[str]
    destination: str = "discard"
    source: str | None = None


@dataclass
class ValidationOutcome:
    valid: list[BudgetRecord] = field(default_factory=list)
    quarantined: list[Rejected] = field(default_factory=list)
    discarded: list[Rejected] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)
    # ``(budget_id, authority, version)`` -> campos que el parser debe marcar ``field_unknown`` en los metadatos.
    unknown_fields: dict[tuple[str, str, int], list[str]] = field(default_factory=dict)


# --------------------------------------------------------------------------- por registro


def _code_for(error: dict[str, Any]) -> str:
    loc = tuple(error.get("loc", ()))
    kind = error.get("type", "")
    field_name = str(loc[0]) if loc else ""
    value_is_null = error.get("input") is None and kind != "missing"
    if kind == "extra_forbidden":
        return "unknown_field"
    if field_name == "client_key":
        return "client_unknown"
    if kind == "missing":
        return "missing_field"
    if field_name == "budget_id":
        return "invalid_source_id"
    if field_name == "currency":
        return "placeholder_required" if value_is_null else "invalid_currency"
    if field_name == "signed_at":
        return "placeholder_required" if value_is_null else "invalid_date"
    if value_is_null:
        return "placeholder_required"
    if kind == "value_error":
        message = str(error.get("msg", ""))
        if "duration" in message:
            return "duration_inverted"
        if "no cuadra" in message:
            return "total_mismatch"
        return "structural_error"
    if kind in ("greater_than_equal", "greater_than", "less_than_equal", "less_than"):
        if "hours" in loc and kind == "greater_than_equal":
            return "negative_hours"
        if field_name == "total_amount":
            return "negative_amount"
        return "out_of_range"
    if kind == "literal_error":
        return "invalid_enum"
    if kind == "too_short":
        return "missing_field"
    if kind.endswith("_parsing") or kind.endswith("_type") or kind == "finite_number":
        return "type_error"
    return "structural_error"


def _path(error: dict[str, Any]) -> str:
    return ".".join(str(part) for part in error.get("loc", ())) or "(registro)"


def _roles(cleaned: dict[str, Any]) -> list[str]:
    roles: list[str] = []
    phases = cleaned.get("phases")
    if isinstance(phases, list):
        for phase in phases:
            tasks = phase.get("tasks") if isinstance(phase, dict) else None
            for task in tasks if isinstance(tasks, list) else []:
                if isinstance(task, dict) and isinstance(task.get("role"), str):
                    roles.append(task["role"])
    team = cleaned.get("team")
    for member in team if isinstance(team, list) else []:
        if isinstance(member, dict) and isinstance(member.get("role"), str):
            roles.append(member["role"])
    return roles


def validate_record(
    cleaned: dict[str, Any],
) -> tuple[BudgetRecord | None, list[tuple[str, str]]]:
    """Pydantic estricto + reglas de negocio. Devuelve el registro (si formó) y ``(código, motivo)``."""
    failures: list[tuple[str, str]] = []
    record: BudgetRecord | None = None
    try:
        record = BudgetRecord.model_validate(cleaned)
    except ValidationError as exc:
        unknown = 0
        for error in exc.errors():
            code = _code_for(error)
            if code == "unknown_field":  # El nombre del campo viene del origen y puede ser un dato: solo un contador.
                unknown += 1
                failures.append((code, f"unknown_field:{unknown}"))
            else:
                failures.append((code, _path(error)))

    status = cleaned.get("status")
    if isinstance(status, str) and status != "completed":
        failures.append(("status_not_completed", "status"))
    if any(normalize.canonical_role(role) is None for role in _roles(cleaned)):
        failures.append(("unknown_role", "phases/team.role"))
    if record is not None and record.authority == "actual" and record.estimated_hours:
        ratio = record.total_hours / record.estimated_hours
        low, high = policy.RATIO_RANGE
        if not low <= ratio <= high:
            failures.append(("ratio_out_of_range", "total_hours/estimated_hours"))

    return record, list(dict.fromkeys(failures))


# --------------------------------------------------------------------------- por conjunto


def _strip(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _title_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _strip(a), _strip(b)).ratio()


def _label(record: BudgetRecord) -> str:
    """Solo para informes legibles (``superseded``); las búsquedas usan ``record.key``."""
    return f"{record.budget_id}:v{record.version}"


def _supersede(records: list[BudgetRecord]) -> tuple[list[BudgetRecord], list[str]]:
    """Mismo ``budget_id`` y misma autoridad: se queda la versión más reciente (son versiones)."""
    best: dict[tuple[str, str], int] = {}
    for index, record in enumerate(records):
        key = (record.budget_id, record.authority)
        if key not in best or record.version >= records[best[key]].version:
            best[key] = index
    kept = set(best.values())
    dropped = [_label(record) for index, record in enumerate(records) if index not in kept]
    return [record for index, record in enumerate(records) if index in kept], dropped


def _possible_duplicates(records: list[BudgetRecord]) -> dict[tuple[str, str, int], set[str]]:
    """``clave del registro -> otros ids``. Mismo ``client_key`` y títulos parecidos; la decisión es humana."""
    found: dict[tuple[str, str, int], set[str]] = defaultdict(set)
    by_client: dict[str, list[BudgetRecord]] = defaultdict(list)
    for record in records:
        by_client[record.client_key].append(record)
    threshold = policy.DUPLICATE_TITLE_SIMILARITY
    title_min = policy.DUPLICATE_CORPUS_TITLE_SIMILARITY
    summary_min = policy.DUPLICATE_CORPUS_SUMMARY_SIMILARITY
    for group in by_client.values():
        for i, left in enumerate(group):
            for right in group[i + 1 :]:
                if left.budget_id == right.budget_id or left.project_type != right.project_type:
                    continue
                if abs((left.signed_at - right.signed_at).days) > policy.DUPLICATE_CORPUS_MAX_DAYS:
                    continue
                if (
                    _title_similarity(left.title, right.title) >= title_min
                    or _title_similarity(left.summary, right.summary) >= summary_min
                ):
                    found[left.key].add(right.budget_id)
                    found[right.key].add(left.budget_id)
    examples = [
        (normalize.client_key(item["client_name"]), item["title"], item["id"])
        for item in _prompt_examples()
        if item.get("client_name")
    ]
    for record in records:
        for key, title, example_id in examples:
            if key == record.client_key and _title_similarity(record.title, title) >= threshold:
                found[record.key].add(example_id)
    return found


def _hours_outliers(records: list[BudgetRecord]) -> set[tuple[str, str, int]]:
    """Pandera sobre la vista plana: horas > 10 × mediana de su tipo de proyecto."""
    import pandas as pd
    import pandera.pandas as pa
    from pandera.errors import SchemaErrors

    if not records:
        return set()
    frame = pd.DataFrame(
        {
            "position": list(range(len(records))),
            "budget_id": [r.budget_id for r in records],
            "authority": [r.authority for r in records],
            "version": [r.version for r in records],
            "project_type": [r.project_type for r in records],
            "total_hours": [float(r.total_hours) for r in records],
        }
    )
    sizes = frame.groupby("project_type")["total_hours"].transform("size")
    medians = frame.groupby("project_type")["total_hours"].transform("median")
    frame["hours_over_median"] = (frame["total_hours"] / medians).where(sizes >= policy.OUTLIER_MIN_GROUP)
    schema = pa.DataFrameSchema(
        {
            "total_hours": pa.Column(float, pa.Check.gt(0)),
            "hours_over_median": pa.Column(float, pa.Check.le(policy.OUTLIER_FACTOR), nullable=True),
        },
        unique=["budget_id", "authority", "version"],
    )
    try:
        schema.validate(frame, lazy=True)
    except SchemaErrors as exc:
        cases = exc.failure_cases
        bad = cases[cases["column"] == "hours_over_median"]["index"].dropna().astype(int)
        return {records[int(frame.loc[index, "position"])].key for index in bad}
    return set()


def _size_bucket(hours: float) -> str:
    for limit, name in SIZE_BUCKETS:
        if hours < limit:
            return name
    return "XL"


def _k_anonymity(records: list[BudgetRecord]) -> list[dict[str, Any]]:
    """Combinaciones sector + año + tamaño con menos de k proyectos distintos."""
    latest: dict[str, BudgetRecord] = {}
    for record in records:
        current = latest.get(record.budget_id)
        if current is None or AUTHORITY_RANK[record.authority] > AUTHORITY_RANK[current.authority]:
            latest[record.budget_id] = record
    combos: dict[tuple[str, int, str], list[str]] = defaultdict(list)
    for record in latest.values():
        combos[(record.sector, record.signed_at.year, _size_bucket(record.total_hours))].append(
            record.budget_id
        )
    return [
        {"budget_id": ids[0], "combination": f"{sector}|{year}|{bucket}", "k": len(ids)}
        for (sector, year, bucket), ids in sorted(combos.items())
        if len(ids) < policy.K_ANONYMITY_MIN
    ]


# --------------------------------------------------------------------------- orquestación


def _with_repair_failures(failures: list[tuple[str, str]], repairs: list[Repair]) -> list[tuple[str, str]]:
    """``clean`` detecta unidades y versiones ilegibles: aquí pasan a fallos que enruta la política."""
    extra = [(r.before_kind, r.field) for r in repairs if r.before_kind in policy.REPAIR_FAILURES]
    if any(code == "invalid_version" for code, _ in extra):  # El tipo erróneo de ``version`` ya lo explica ``invalid_version``.
        failures = [f for f in failures if f[1] != "version"]
    return list(dict.fromkeys([*failures, *extra]))


def _safe_id(raw: Any) -> str:
    value = raw.get("budget_id") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and _SAFE_ID.match(value) else "desconocido"


def _safe_version(raw: Any) -> int | None:
    value = raw.get("version") if isinstance(raw, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def clean_and_validate(
    records: list[dict[str, Any]], source: CatalogSource | None = None, *, dev: bool = False
) -> ValidationOutcome:
    """Limpia, valida y enruta cada registro. ``dev`` relaja la política, no el contrato."""
    source_name = source.name if source is not None else None
    outcome = ValidationOutcome()
    repairs_by_kind: Counter[str] = Counter()
    failures_by_code: Counter[str] = Counter()
    candidates: list[tuple[BudgetRecord, list[Repair]]] = []

    def reject(rejected: Rejected) -> None:
        bucket = outcome.quarantined if rejected.destination == "quarantine" else outcome.discarded
        bucket.append(rejected)
        for code in set(policy.base_code(c) for c in rejected.codes):
            failures_by_code[code] += 1

    for raw in records:
        if not isinstance(raw, dict):
            reject(Rejected("desconocido", None, ["structural_error"], ["(registro): no es un objeto"],
                            "discard", source_name))
            continue
        cleaned, repairs = clean_budget(raw)
        repairs_by_kind.update(r.before_kind for r in repairs if r.before_kind not in policy.REPAIR_FAILURES)
        record, failures = validate_record(cleaned)
        failures = _with_repair_failures(failures, repairs)
        destinations = [policy.destination_for(code, dev=dev) for code, _ in failures]
        verdict = policy.resolve(destinations)
        if verdict != "valid" or record is None:
            codes = list(dict.fromkeys(code for code, _ in failures)) or ["structural_error"]
            reject(Rejected(_safe_id(raw), _safe_version(raw), codes,
                            [path if path.startswith("unknown_field:") else f"{path}: {code}" for code, path in failures],
                            verdict if verdict != "valid" else "discard", source_name))
            continue
        candidates.append((record, repairs))

    records_ok = [record for record, _ in candidates]
    repairs_of = {record.key: repairs for record, repairs in candidates}
    records_ok, superseded = _supersede(records_ok)
    repairs_by_kind["version_superseded"] += len(superseded)

    duplicates = _possible_duplicates(records_ok)
    outliers = _hours_outliers(records_ok)
    final: list[BudgetRecord] = []
    for record in records_ok:
        codes = [f"possible_duplicate:{other}" for other in sorted(duplicates.get(record.key, ()))]
        reasons = ["mismo cliente y título similar" for _ in codes]
        if record.key in outliers:
            codes.append("hours_outlier")
            reasons.append("total_hours > 10 x mediana de su project_type")
        if not codes:
            final.append(record)
            continue
        verdict = policy.resolve([policy.destination_for(code, dev=dev) for code in codes])
        reject(Rejected(record.budget_id, record.version, codes, reasons,
                        "quarantine" if verdict != "discard" else "discard", source_name))

    outcome.valid = final
    for record in final:
        unknown = [r.field for r in repairs_of[record.key] if r.before_kind == "field_unknown"]
        if record.authority == "actual" and record.materialized_risks is None:
            unknown.append("materialized_risks")  # Independiente de otros campos desconocidos.
        if unknown:
            outcome.unknown_fields[record.key] = sorted(set(unknown))

    coverage = Counter(record.sector for record in final)
    declared = list(source.coverage) if source is not None else []
    outcome.report = {
        "source": source_name,
        "totals": {
            "input": len(records),
            "valid": len(final),
            "quarantined": len(outcome.quarantined),
            "discarded": len(outcome.discarded),
            "superseded": len(superseded),
        },
        "failures_by_code": dict(sorted(failures_by_code.items())),
        "coverage": dict(sorted(coverage.items())),
        "coverage_gaps": sorted(sector for sector in declared if coverage.get(sector, 0) == 0),
        "k_anonymity_risk": _k_anonymity(final),
        "repairs_by_kind": dict(sorted(repairs_by_kind.items())),
        "superseded": superseded,
    }
    return outcome


def write_quarantine(
    outcome: ValidationOutcome, run_id: str, directory: str | Path | None = None
) -> Path:
    """JSONL con un registro por línea: cuarentena y descartes, sin valores crudos."""
    if not _SAFE_RUN_ID.match(run_id):
        raise ValueError("run_id no válido")
    target = Path(directory or get_settings().INGESTION_QUARANTINE_DIR)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{run_id}.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for rejected in [*outcome.quarantined, *outcome.discarded]:
            handle.write(json.dumps({"run_id": run_id, **asdict(rejected)}, ensure_ascii=False) + "\n")
    return path
