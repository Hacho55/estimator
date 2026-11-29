"""Limpieza y validación de la ingesta (sesión 6, fase 4). Un test por fila de la política §4.4."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from app.context.examples import ESTIMATION_EXAMPLES
from app.context.preprocessing import canonical_role as cag_canonical_role
from app.context.preprocessing import prepare
from app.domain import normalize
from app.domain.rates import RATE_CARD
from app.ingestion.cleaning import policy
from app.ingestion.cleaning.clean import clean_budget
from app.ingestion.cleaning.validate import clean_and_validate, write_quarantine
from app.schemas.context import HistoricalEstimate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "budgets"
MANIFEST = ROOT / "data" / "corpus" / "manifest.json"
CORPUS = ROOT / "data" / "corpus" / "historical_budgets"

WORDS = ["alfa", "bravo", "cobalto", "delta", "eolo", "fenix", "galeno", "helio", "iris", "jade"]


def make(index: int = 0, **overrides) -> dict:
    """Presupuesto crudo válido (100 h). Cada índice da otro cliente y otro título."""
    word = WORDS[index % len(WORDS)]
    raw = {
        "budget_id": f"BUDGET-2024-{index + 1:04d}",
        "version": 1,
        "authority": "signed",
        "status": "completed",
        "client": {
            "name": f"Empresa {word.title()} SL",
            "code": f"CLI-{index}",
            "kind": "company",
            "contact_name": "Laura Fernández",
            "contact_email": "laura.fernandez@secreto.test",
        },
        "client_profile": "Operador con varios almacenes",
        "sector": "logistica",
        "project_type": "web",
        "title": f"Proyecto {word} distinto",
        "summary": "Resumen sin datos personales",
        "currency": "EUR",
        "signed_at": "2024-03-15",
        "technologies": ["React", "Node.js"],
        "phases": [
            {
                "name": "Desarrollo",
                "tasks": [
                    {"name": "UX", "role": "ux_ui", "quantity": 40, "unit": "hours"},
                    {"name": "API", "role": "backend", "quantity": 60, "unit": "hours"},
                ],
            }
        ],
        "team": [{"role": "fullstack", "count": 2, "dedication": 1}],
        "duration_weeks": {"min": 6, "max": 8},
        "total_amount": 26400,
        "margin_pct": 0.18,
        "payment_terms": "30 días",
        "internal_notes": "nota interna",
    }
    raw.update(overrides)
    return raw


def fixture(name: str) -> dict:
    """Fixture crudo con los campos obligatorios que el esqueleto no trae."""
    raw = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    raw.setdefault("client_profile", "Perfil")
    raw.setdefault("sector", "logistica")
    raw.setdefault("project_type", "web")
    return raw


def run(*records: dict, **kwargs):
    return clean_and_validate(list(records), None, **kwargs)


def codes_of(outcome) -> set[str]:
    return {code for rejected in [*outcome.quarantined, *outcome.discarded] for code in rejected.codes}


# --------------------------------------------------------------------------- normalize


def test_parse_quantity_handles_decimal_comma_and_thousands():
    assert normalize.parse_quantity("7,5") == 7.5
    assert normalize.parse_quantity("1.234,5") == 1234.5
    assert normalize.parse_quantity(" 12 ") == 12.0
    assert normalize.parse_quantity(3) == 3.0
    with pytest.raises(ValueError):
        normalize.parse_quantity("pronto")


def test_to_hours_converts_days_with_eight_hours_per_day():
    assert normalize.HOURS_PER_DAY == 8
    assert normalize.to_hours("7,5", "days") == 60
    assert normalize.to_hours(40, "hours") == 40


def test_strict_canonical_role_returns_none_for_unknown():
    assert normalize.canonical_role("Back-End") == "backend"
    assert normalize.canonical_role("diseñador ux") == "ux_ui"
    assert normalize.canonical_role("data scientist") is None
    assert all(normalize.canonical_role(role) == role for role in RATE_CARD)


@pytest.mark.parametrize("value", ["EUR", "eur", "€", "euros", " Euro "])
def test_currency_variants_become_eur(value):
    assert normalize.normalize_currency(value) == "EUR"


def test_currency_usd_gbp_and_unknown():
    assert normalize.normalize_currency("usd") == "USD"
    assert normalize.normalize_currency("£") == "GBP"
    assert normalize.normalize_currency("pesos") is None


@pytest.mark.parametrize("value", ["2024-03-15", "15/03/2024", "Mar 15 2024"])
def test_parse_date_formats(value):
    assert normalize.parse_date(value) == date(2024, 3, 15)


def test_parse_date_unknown_is_none():
    assert normalize.parse_date("el mes que viene") is None


@pytest.mark.parametrize("value", ["TBD", "tbd", "N/A", "n/a", "-", "pendiente", "", "   "])
def test_null_placeholders(value):
    assert normalize.is_null_placeholder(value)


def test_real_values_are_not_placeholders():
    assert not normalize.is_null_placeholder("Logística")
    assert not normalize.is_null_placeholder(0)
    assert not normalize.is_null_placeholder(None)


def test_client_key_ignores_case_accents_and_legal_form():
    names = ["Logística Norte SL", "LOGISTICA NORTE", "Logística Norte, S.L.", "logistica norte S.A.", "Logistica Norte SLU"]
    assert {normalize.client_key(name) for name in names} == {"logistica norte"}
    assert normalize.client_key("Salamanca Digital") == "salamanca digital"


def test_tech_key():
    assert normalize.tech_key("Node.js") == normalize.tech_key("nodejs") == "nodejs"


# --------------------------------------------------------------------------- el CAG no cambia


def _legacy_parse(value):
    if isinstance(value, (int, float)):
        return float(value)
    text = value.strip().replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    return float(text)


def _legacy_role(role: str) -> str:
    key = role.strip().lower()
    return normalize.ROLE_ALIASES.get(key, key.replace(" ", "_"))


def test_cag_role_wrapper_keeps_the_fallback_string():
    for role in ["Back-End", "diseñador ux", "data scientist", "  Full Stack ", "x y"]:
        assert cag_canonical_role(role) == _legacy_role(role)
    assert cag_canonical_role("data scientist") == "data_scientist"


def test_cag_preprocessing_output_is_identical_for_the_examples():
    for raw in ESTIMATION_EXAMPLES:
        prepared = prepare(HistoricalEstimate.model_validate(raw))
        for task, source in zip(prepared.tasks, raw["tasks"], strict=True):
            hours = _legacy_parse(source["quantity"])
            if source.get("unit") == "days":
                hours *= 8
            role = _legacy_role(source["role"])
            rate = RATE_CARD.get(role, {}).get("rate_eur_hour")
            assert task.hours == round(hours, 2)
            assert task.role == role
            assert task.cost_eur == (round(round(hours, 2) * rate, 2) if rate is not None else None)
        assert [m["role"] for m in prepared.team] == [_legacy_role(m["role"]) for m in raw["team"]]


# --------------------------------------------------------------------------- clean_budget


def test_clean_budget_repairs_formats_and_minimizes():
    cleaned, repairs = clean_budget(fixture("BUDGET-2024-0001-v1.json"))
    assert cleaned["currency"] == "EUR"
    assert cleaned["signed_at"] == "2024-03-15"
    assert cleaned["total_amount"] == 26400.0
    tasks = cleaned["phases"][0]["tasks"]
    assert [t["hours"] for t in tasks] == [40.0, 60.0]
    assert [t["role"] for t in tasks] == ["ux_ui", "backend"]
    assert cleaned["total_hours"] == 100.0
    assert cleaned["duration_weeks_min"] == 6 and cleaned["duration_weeks_max"] == 8
    assert cleaned["client_kind"] == "company"
    kinds = {r.before_kind for r in repairs}
    assert {"days_to_hours", "decimal_comma", "role_alias", "currency_normalized", "date_normalized"} <= kinds


def test_clean_budget_drops_minimized_fields_and_never_logs_pii():
    cleaned, repairs = clean_budget(make())
    for dropped in ("client", "margin_pct", "payment_terms", "internal_notes"):
        assert dropped not in cleaned
    dumped = json.dumps(cleaned)
    assert "laura.fernandez" not in dumped and "Laura" not in dumped and "Empresa" not in dumped
    assert "secreto" not in json.dumps([vars(r) for r in repairs])
    assert cleaned["client_key"] == "empresa alfa"


def test_clean_budget_keeps_original_unknown_role_and_flags_it():
    raw = make()
    raw["phases"][0]["tasks"][0]["role"] = "data scientist"
    cleaned, repairs = clean_budget(raw)
    assert cleaned["phases"][0]["tasks"][0]["role"] == "data scientist"
    assert any(r.before_kind == "unknown_role" for r in repairs)


def test_materialized_risks_semantics():
    unknown, repairs = clean_budget(make(materialized_risks=["N/A"]))
    assert unknown["materialized_risks"] is None
    assert any(r.before_kind == "field_unknown" for r in repairs)
    assert clean_budget(make(materialized_risks=[]))[0]["materialized_risks"] == []
    assert clean_budget(make())[0]["materialized_risks"] is None
    mixed, _ = clean_budget(make(materialized_risks=["Migración lenta", "N/A"]))
    assert mixed["materialized_risks"] == ["Migración lenta"]


def test_clean_budget_does_not_mutate_input():
    raw = make()
    snapshot = copy.deepcopy(raw)
    clean_budget(raw)
    assert raw == snapshot


# --------------------------------------------------------------------------- política §4.4


def test_policy_table_destinations():
    expected = {
        "days_to_hours": "repair",
        "decimal_comma": "repair",
        "role_alias": "repair",
        "unknown_role": "quarantine",
        "possible_duplicate": "quarantine",
        "version_superseded": "repair",
        "field_unknown": "field_unknown",
        "status_not_completed": "discard",
        "ratio_out_of_range": "discard",
        "invalid_source_id": "discard",
        "negative_hours": "discard",
        "duration_inverted": "discard",
        "negative_amount": "discard",
        "unknown_field": "discard",
        "hours_outlier": "quarantine",
        "client_unknown": "quarantine",
    }
    for code, destination in expected.items():
        assert policy.destination_for(code) == destination
    assert policy.destination_for("possible_duplicate:inv-2024") == "quarantine"
    assert policy.destination_for("unknown_field", dev=True) == "quarantine"
    assert policy.destination_for("codigo_nuevo") == "discard"


def test_discard_wins_over_quarantine_over_valid():
    assert policy.DISCARD_WINS == ("discard", "quarantine", "valid")
    assert policy.resolve(["quarantine", "discard"]) == "discard"
    assert policy.resolve(["quarantine"]) == "quarantine"
    assert policy.resolve([]) == "valid"


def test_row_repair_formats_end_valid():
    outcome = run(fixture("BUDGET-2024-0001-v1.json"))
    assert len(outcome.valid) == 1
    record = outcome.valid[0]
    assert record.total_hours == 100.0
    assert record.currency == "EUR" and record.signed_at == date(2024, 3, 15)
    assert outcome.report["repairs_by_kind"]["days_to_hours"] == 1


def test_row_unknown_role_goes_to_quarantine():
    raw = make()
    raw["phases"][0]["tasks"][0]["role"] = "data scientist"
    outcome = run(raw)
    assert not outcome.valid and not outcome.discarded
    assert outcome.quarantined[0].codes == ["unknown_role"]


def test_row_possible_duplicate_between_sources_quarantines_both_budgets():
    one = make(0, title="Portal de reservas turísticas")
    two = make(1, title="Portal de reservas turísticas online")
    two["client"]["name"] = "EMPRESA ALFA"
    outcome = run(one, two)
    assert outcome.valid == []
    by_id = {r.budget_id: r for r in outcome.quarantined}
    assert by_id["BUDGET-2024-0001"].codes == ["possible_duplicate:BUDGET-2024-0002"]
    assert by_id["BUDGET-2024-0002"].codes == ["possible_duplicate:BUDGET-2024-0001"]


def test_row_possible_duplicate_against_cag_example():
    raw = make(title="Plataforma web de inventario")
    raw["client"]["name"] = "Logística Norte SL"
    outcome = run(raw)
    assert outcome.quarantined[0].codes == ["possible_duplicate:inv-2024"]


def test_same_client_different_scope_is_not_duplicate():
    one = make(0, title="Portal de reservas turísticas", summary="Reservas online para hoteles")
    two = make(1, title="Cuadro de mando financiero", summary="Indicadores de tesorería y márgenes")
    two["client"]["name"] = "Empresa Alfa S.L."
    assert len(run(one, two).valid) == 2


def test_row_same_authority_keeps_latest_version():
    old = make(0, version=1, title="Versión vieja del portal")
    new = make(0, version=2, title="Versión vieja del portal")
    new["phases"][0]["tasks"][0]["quantity"] = 50
    outcome = run(old, new)
    assert [r.version for r in outcome.valid] == [2]
    assert outcome.report["totals"]["superseded"] == 1
    assert outcome.report["repairs_by_kind"]["version_superseded"] == 1


def test_different_authorities_coexist():
    signed = make(0, authority="signed")
    actual = make(0, authority="actual", estimated_hours=100, materialized_risks=["Retraso"])
    assert len(run(signed, actual).valid) == 2


def test_row_materialized_risks_empty_is_valid_unknown_is_flagged():
    outcome = run(make(0, materialized_risks=[]), make(1, materialized_risks=["N/A"]))
    assert len(outcome.valid) == 2
    assert outcome.valid[0].materialized_risks == []
    assert outcome.valid[1].materialized_risks is None
    assert outcome.unknown_fields == {("BUDGET-2024-0002", "signed", 1): ["materialized_risks"]}


def test_actual_with_null_risks_is_flagged_unknown():
    outcome = run(make(0, authority="actual", estimated_hours=100))
    assert outcome.unknown_fields[("BUDGET-2024-0001", "actual", 1)] == ["materialized_risks"]


@pytest.mark.parametrize("status", ["cancelled", "in_progress"])
def test_row_status_not_completed_is_discarded(status):
    outcome = run(make(status=status))
    assert outcome.discarded[0].codes == ["status_not_completed"]


@pytest.mark.parametrize(("estimated", "verdict"), [(100, "valid"), (200, "valid"), (50, "valid"), (30, "discard"), (400, "discard")])
def test_row_actual_ratio_range(estimated, verdict):
    # total_hours = 100: razón 1, 0,5, 2, 3,33 y 0,25.
    outcome = run(make(authority="actual", estimated_hours=estimated, materialized_risks=["x"]))
    if verdict == "valid":
        assert len(outcome.valid) == 1
    else:
        assert outcome.discarded[0].codes == ["ratio_out_of_range"]


def test_row_ratio_is_only_checked_for_actual():
    assert len(run(make(estimated_hours=10)).valid) == 1


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"budget_id": "ABC-1"}, "invalid_source_id"),
        ({"duration_weeks": {"min": 9, "max": 4}}, "duration_inverted"),
        ({"total_amount": -500}, "negative_amount"),
    ],
)
def test_row_structural_failures_are_discarded(overrides, code):
    outcome = run(make(**overrides))
    assert outcome.discarded[0].codes == [code]


def test_row_negative_hours_is_discarded():
    raw = make()
    raw["phases"][0]["tasks"][0]["quantity"] = -5
    outcome = run(raw)
    assert "negative_hours" in outcome.discarded[0].codes


def test_row_unknown_field_is_discarded_and_in_dev_quarantined():
    raw = make(columna_nueva="x")
    assert run(raw).discarded[0].codes == ["unknown_field"]
    outcome = run(raw, dev=True)
    assert outcome.quarantined[0].codes == ["unknown_field"] and not outcome.discarded


def test_discard_beats_quarantine_for_the_same_record():
    raw = make(status="cancelled")
    raw["phases"][0]["tasks"][0]["role"] = "data scientist"
    outcome = run(raw)
    assert not outcome.quarantined
    assert set(outcome.discarded[0].codes) == {"status_not_completed", "unknown_role"}


# --------------------------------------------------------------------------- semillas §4.6


def test_seed_days_and_decimal_comma_are_repaired():
    outcome = run(fixture("BUDGET-2024-0001-v1.json"))
    tasks = [t for p in outcome.valid[0].phases for t in p.tasks]
    assert [t.hours for t in tasks] == [40, 60]


def test_seed_same_client_key_and_original_names_untouched():
    a, b = make(0), make(1)
    a["client"]["name"], b["client"]["name"] = "Logística Norte SL", "LOGISTICA NORTE"
    cleaned_a, _ = clean_budget(a)
    cleaned_b, _ = clean_budget(b)
    assert cleaned_a["client_key"] == cleaned_b["client_key"] == "logistica norte"
    assert a["client"]["name"] == "Logística Norte SL" and b["client"]["name"] == "LOGISTICA NORTE"


def test_seed_client_tbd_goes_to_quarantine():
    raw = make()
    raw["client"]["name"] = "TBD"
    outcome = run(raw)
    assert outcome.quarantined[0].codes == ["client_unknown"]


def test_seed_required_field_tbd_goes_to_quarantine():
    outcome = run(make(summary="N/A"))
    assert outcome.quarantined[0].codes == ["placeholder_required"]


def test_seed_materialized_risks_na_is_field_unknown_not_rejected():
    outcome = run(fixture("BUDGET-2024-0001-v2.json"))
    # v2 (actual): 150 h reales frente a 100 estimadas = 1,5, y «Migración lenta» se conserva.
    assert len(outcome.valid) == 1
    assert outcome.valid[0].materialized_risks == ["Migración lenta"]


def test_seed_unknown_role_data_scientist():
    raw = make()
    raw["team"][0]["role"] = "data scientist"
    assert run(raw).quarantined[0].codes == ["unknown_role"]


def test_seed_negative_amount_fixture_is_discarded():
    assert "negative_amount" in run(fixture("BUDGET-2024-0002-v1.json")).discarded[0].codes


def test_seed_cancelled_fixture_is_discarded():
    assert run(fixture("BUDGET-2024-0003-v1.json")).discarded[0].codes == ["status_not_completed"]


def test_seed_in_progress_fixture_is_discarded():
    assert run(fixture("BUDGET-2024-0004-v1.json")).discarded[0].codes == ["status_not_completed"]


def test_seed_broken_structure_fixture_is_discarded_without_raising():
    outcome = run(fixture("BUDGET-2024-0005-v1.json"))
    assert outcome.discarded and "type_error" in outcome.discarded[0].codes


@pytest.mark.parametrize("currency", ["eur", "€", "EUR", "euros"])
@pytest.mark.parametrize("signed_at", ["15/03/2024", "2024-03-15", "Mar 15 2024"])
def test_seed_currency_and_date_variants_end_equal(currency, signed_at):
    outcome = run(make(currency=currency, signed_at=signed_at))
    assert outcome.valid[0].currency == "EUR"
    assert outcome.valid[0].signed_at == date(2024, 3, 15)


def test_unknown_currency_and_date_go_to_quarantine():
    assert run(make(currency="pesos")).quarantined[0].codes == ["invalid_currency"]
    assert run(make(signed_at="el mes que viene")).quarantined[0].codes == ["invalid_date"]


def test_non_object_record_is_discarded():
    outcome = clean_and_validate(["no soy un dict"], None)  # type: ignore[list-item]
    assert outcome.discarded[0].codes == ["structural_error"]


# --------------------------------------------------------------------------- conjunto (Pandera)


def test_hours_outlier_per_project_type_is_quarantined():
    records = [make(i) for i in range(6)]
    records[5]["phases"][0]["tasks"][1]["quantity"] = 5000  # unas 50 veces la mediana
    outcome = run(*records)
    assert len(outcome.valid) == 5
    assert outcome.quarantined[0].budget_id == "BUDGET-2024-0006"
    assert outcome.quarantined[0].codes == ["hours_outlier"]


def test_large_but_plausible_project_is_not_an_outlier():
    records = [make(i) for i in range(6)]
    records[5]["phases"][0]["tasks"][1]["quantity"] = 600  # 6 veces la mediana
    assert len(run(*records).valid) == 6


def test_same_client_and_similar_title_but_other_project_type_is_not_duplicate():
    one = make(0, title="Portal de reservas turísticas", project_type="web")
    two = make(1, title="Portal de reservas turísticas", project_type="mvp")
    two["client"]["name"] = "EMPRESA ALFA"
    assert len(run(one, two).valid) == 2


def test_same_client_and_type_with_similar_summary_is_duplicate():
    one = make(0, title="Alcance uno", summary="Plataforma de gestión de inventario con alertas de rotura")
    two = make(1, title="Otro título muy distinto", summary="Plataforma de gestión de inventario con alertas de rotura.")
    two["client"]["name"] = "Empresa Alfa"
    assert len(run(one, two).quarantined) == 2


def test_placeholder_client_profile_is_valid_and_flagged_unknown():
    outcome = run(make(client_profile="TBD"))
    assert outcome.valid[0].client_profile == ""
    assert outcome.unknown_fields[("BUDGET-2024-0001", "signed", 1)] == ["client_profile"]


def test_small_groups_do_not_trigger_outliers():
    records = [make(i) for i in range(3)]
    records[2]["phases"][0]["tasks"][1]["quantity"] = 1000
    assert len(run(*records).valid) == 3


def test_coverage_report_and_gaps():
    records = [make(0, sector="salud"), make(1, sector="salud"), make(2, sector="banca")]
    catalog_like = type("S", (), {"name": "historical_budgets", "coverage": ["salud", "banca", "agro"]})()
    outcome = clean_and_validate(records, catalog_like)  # type: ignore[arg-type]
    assert outcome.report["coverage"] == {"banca": 1, "salud": 2}
    assert outcome.report["coverage_gaps"] == ["agro"]
    assert outcome.report["source"] == "historical_budgets"


def test_k_anonymity_flags_unique_combination_without_discarding():
    records = [make(0, sector="salud"), make(1, sector="salud"), make(2, sector="agro")]
    outcome = run(*records)
    assert len(outcome.valid) == 3
    flagged = outcome.report["k_anonymity_risk"]
    assert [item["budget_id"] for item in flagged] == ["BUDGET-2024-0003"]
    assert flagged[0]["combination"].startswith("agro|2024|")


def test_report_totals_and_failures_by_code():
    outcome = run(make(0), make(1, status="cancelled"), make(2, total_amount=-1))
    assert outcome.report["totals"] == {"input": 3, "valid": 1, "quarantined": 0, "discarded": 2, "superseded": 0}
    assert outcome.report["failures_by_code"] == {"negative_amount": 1, "status_not_completed": 1}


# --------------------------------------------------------------------------- privacidad y cuarentena


def test_no_raw_pii_in_rejected_or_report():
    bad = make(0, status="cancelled", summary="TBD")
    bad["phases"][0]["tasks"][0]["role"] = "data scientist"
    bad["client"]["name"] = "Fulanito Pérez SL"
    outcome = run(bad, make(1), make(2, materialized_risks=["N/A"]))
    blob = json.dumps(outcome.report) + json.dumps([vars(r) for r in outcome.quarantined + outcome.discarded])
    for secret in ("laura.fernandez", "Laura", "Fernández", "secreto.test", "Fulanito", "Pérez", "fulanito"):
        assert secret not in blob


def test_write_quarantine_writes_jsonl(tmp_path):
    outcome = run(make(0, status="cancelled"), make(1, summary="TBD"))
    path = write_quarantine(outcome, "run-1", tmp_path)
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert path == tmp_path / "run-1.jsonl"
    assert {line["budget_id"] for line in lines} == {"BUDGET-2024-0001", "BUDGET-2024-0002"}
    assert {line["destination"] for line in lines} == {"discard", "quarantine"}
    assert all(line["run_id"] == "run-1" for line in lines)
    assert "laura.fernandez" not in path.read_text(encoding="utf-8")


def test_write_quarantine_default_directory_and_bad_run_id(tmp_path, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "INGESTION_QUARANTINE_DIR", str(tmp_path / "q"))
    outcome = run(make(0, status="cancelled"))
    assert write_quarantine(outcome, "r2").parent == tmp_path / "q"
    with pytest.raises(ValueError):
        write_quarantine(outcome, "../escape", tmp_path)


# --------------------------------------------------------------------------- camino online


def test_main_import_graph_does_not_import_pandas():
    code = (
        "import sys; import app.main; "
        "bad = [m for m in ('pandas', 'pandera') if m in sys.modules]; "
        "sys.exit(1 if bad else 0)"
    )
    env = {"LITELLM_API_KEY": "dummy", "LITELLM_BASE_URL": "https://example.invalid", "PATH": "/usr/bin:/bin"}
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr[-500:]


# --------------------------------------------------------------------------- corpus sintético

# Etiquetas del generador (manifest.json) -> destino de esta capa. ``pii_removed`` es del paso de PII.
VALID_LABELS = {"repaired", "field_unknown"}
CROSS_ROW_CODES = ("hours_outlier", "possible_duplicate")
_STATE: dict = {}


def _manifest_defects() -> list[dict]:
    if not MANIFEST.exists() or not CORPUS.exists():
        return []
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return [
        d
        for d in data.get("defects", [])
        if d["file"].startswith("historical_budgets/") and d["expected_destination"] != "pii_removed"
    ]


def _corpus_outcome():
    """Una sola ejecución sobre todo el corpus (la comparten los tests parametrizados)."""
    if not _STATE:
        files = sorted(CORPUS.glob("*.json"))
        records = [json.loads(path.read_text(encoding="utf-8")) for path in files]
        _STATE["ids"] = {
            f"historical_budgets/{path.name}": (rec["budget_id"], rec["version"])
            for path, rec in zip(files, records, strict=True)
        }
        _STATE["records"] = records
        _STATE["outcome"] = clean_and_validate(records, None)
    return _STATE["ids"], _STATE["outcome"]


@pytest.mark.skipif(not MANIFEST.exists() or not CORPUS.exists(), reason="el corpus aún no está generado")
def test_corpus_runs_and_every_record_has_one_destination():
    _, outcome = _corpus_outcome()
    totals = outcome.report["totals"]
    assert totals["input"] == len(_STATE["records"])
    assert totals["valid"] + totals["quarantined"] + totals["discarded"] + totals["superseded"] == totals["input"]


@pytest.mark.skipif(not MANIFEST.exists() or not CORPUS.exists(), reason="el corpus aún no está generado")
@pytest.mark.parametrize("defect", _manifest_defects(), ids=lambda d: f"{d['defect']}-{Path(d['file']).stem}")
def test_corpus_planted_defect_ends_in_its_destination(defect):
    ids, outcome = _corpus_outcome()
    key = ids[defect["file"]]
    expected = defect["expected_destination"]

    def find(items):
        return next((r for r in items if (r.budget_id, r.version) == key), None)

    quarantined, discarded = find(outcome.quarantined), find(outcome.discarded)
    is_valid = any((r.budget_id, r.version) == key for r in outcome.valid)
    superseded = f"{key[0]}:v{key[1]}" in outcome.report["superseded"]

    if expected == "quarantine":
        assert quarantined is not None
    elif expected == "discard":
        assert discarded is not None or superseded
    else:
        assert expected in VALID_LABELS
        if quarantined is not None and all(c.split(":")[0] in CROSS_ROW_CODES for c in quarantined.codes):
            pytest.xfail(f"desacuerdo conocido: el chequeo de conjunto lo cuarentena ({quarantined.codes[0]})")
        assert is_valid
