"""Tests del generador del corpus sintético (`scripts/seed_corpus.py`), en modo `--small`."""

from __future__ import annotations

import importlib.util
import json
import re
import statistics
import sys
from pathlib import Path

import pytest
import yaml

from app.domain.rates import RATE_CARD

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_corpus.py"
_spec = importlib.util.spec_from_file_location("seed_corpus", SCRIPT)
seed_corpus = importlib.util.module_from_spec(_spec)
sys.modules["seed_corpus"] = seed_corpus
_spec.loader.exec_module(seed_corpus)

TEXT_SUFFIXES = {".json", ".txt", ".yaml"}


@pytest.fixture(scope="module")
def corpus_dir(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("corpus")
    assert seed_corpus.main(["--small", "--out", str(out)]) == 0
    return out


@pytest.fixture(scope="module")
def manifest(corpus_dir) -> dict:
    return json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8"))


def budgets(corpus_dir: Path) -> dict[str, dict]:
    return {f.name: json.loads(f.read_text(encoding="utf-8")) for f in sorted((corpus_dir / "historical_budgets").glob("*.json"))}


def resolve(record, path: str):
    """Resuelve rutas como `phases[1].tasks[0].quantity` o `assumptions[2]`."""
    node = record
    for part in path.split("."):
        match = re.fullmatch(r"(\w+)(?:\[(\d+)\])?", part)
        node = node[match.group(1)]
        if match.group(2) is not None:
            node = node[int(match.group(2))]
    return node


def test_output_is_deterministic(corpus_dir, tmp_path):
    assert seed_corpus.main(["--small", "--out", str(tmp_path)]) == 0
    first = sorted(p.relative_to(corpus_dir) for p in corpus_dir.rglob("*") if p.is_file() and p.suffix in TEXT_SUFFIXES)
    second = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file() and p.suffix in TEXT_SUFFIXES)
    assert first == second and len(first) > 20
    for rel in first:
        assert (corpus_dir / rel).read_bytes() == (tmp_path / rel).read_bytes(), rel


def test_different_seed_changes_output(corpus_dir, tmp_path):
    seed_corpus.main(["--small", "--seed", "7", "--out", str(tmp_path)])
    assert (tmp_path / "manifest.json").read_bytes() != (corpus_dir / "manifest.json").read_bytes()


def test_file_naming_and_layout(corpus_dir):
    for name in budgets(corpus_dir):
        assert re.fullmatch(r"BUDGET-\d{4}-\d{4}(-v\d+)?\.json", name)
    for f in (corpus_dir / "meeting_transcripts").glob("*.txt"):
        assert re.fullmatch(r"TR-\d{4}-\d{4}\.txt", f.name)
        assert re.fullmatch(rf"# {f.stem} · \w+ · \d{{4}}-\d{{2}}-\d{{2}}", f.read_text(encoding="utf-8").splitlines()[0])
    assert len(list((corpus_dir / "rate_cards").glob("rate_card_*.xlsx"))) == 3
    assert list((corpus_dir / "proposals_docx").glob("*.docx")) and list((corpus_dir / "signed_contracts_pdf").glob("*.pdf"))


def test_every_defect_is_where_the_manifest_says(corpus_dir, manifest):
    all_budgets = budgets(corpus_dir)
    # Primer ejemplo del prompt (inv-2024, app/prompts/estimation/examples.md): 175 horas.
    example = {"title": "Plataforma web de inventario", "client_profile": "SaaS B2B de logística, unos 200 almacenes"}
    example_hours = 175.0
    seen = set()
    for d in manifest["defects"]:
        assert d["expected_destination"] in {"repaired", "quarantine", "discard", "field_unknown", "pii_removed"}
        path = corpus_dir / d["file"]
        assert path.exists(), d
        seen.add(d["defect"])
        kind = d["defect"]
        if not d["file"].startswith("historical_budgets/"):
            if kind == "scanned_pdf":
                assert b"BT" not in path.read_bytes() and b"Tj" not in path.read_bytes()
            continue
        raw = all_budgets[path.name]
        value = resolve(raw, d["field"]) if kind not in {"version_same_authority", "version_different_authority"} else None
        if kind == "currency_lower":
            assert value == "eur"
        elif kind == "currency_symbol":
            assert value == "€"
        elif kind == "date_dmy":
            assert re.fullmatch(r"\d{2}/\d{2}/\d{4}", value)
        elif kind == "date_text":
            assert re.fullmatch(r"[A-Z][a-z]{2} \d{1,2} \d{4}", value)
        elif kind == "amount_string":
            assert isinstance(value, str) and value.isdigit()
        elif kind == "placeholder_client_name":
            assert value == "TBD"
        elif kind == "placeholder_client_profile":
            assert value in {"N/A", "TBD"}
        elif kind == "materialized_risks_empty":
            assert value == [] and raw["authority"] == "actual"
        elif kind == "materialized_risks_na":
            assert value == ["N/A"]
        elif kind == "materialized_risks_null":
            assert "materialized_risks" in raw and value is None
        elif kind == "negative_amount":
            assert value < 0
        elif kind == "role_outside_rate_card":
            assert value == "data scientist" and value not in RATE_CARD
        elif kind == "days_unit":
            task = resolve(raw, d["field"].rsplit(".", 1)[0])
            assert task["unit"] == "days" and "," in task["quantity"]
        elif kind == "hours_comma":
            task = resolve(raw, d["field"].rsplit(".", 1)[0])
            assert task["unit"] == "hours" and "," in task["quantity"]
        elif kind == "cancelled_zero_margin":
            assert raw["status"] == "cancelled" and value == 0.0
        elif kind == "version_same_authority":
            later = [r for n, r in all_budgets.items() if r["budget_id"] == raw["budget_id"] and r["version"] > raw["version"]]
            assert later and any(r["authority"] == raw["authority"] for r in later)
        elif kind == "version_different_authority":
            siblings = [r for r in all_budgets.values() if r["budget_id"] == raw["budget_id"] and r["authority"] != raw["authority"]]
            assert siblings
        elif kind.startswith("pii_") or kind == "client_profile_inference":
            assert str(d["value"]) in json.dumps(raw, ensure_ascii=False)
        elif kind == "duplicate_of_example_inv_2024":
            hours = sum(float(t["quantity"]) for ph in raw["phases"] for t in ph["tasks"])
            assert raw["title"] == example["title"] and raw["client_profile"] == example["client_profile"]
            assert hours != example_hours
            assert "Norte" in raw["client"]["name"] or "NORTE" in raw["client"]["name"]
    expected = {"currency_lower", "currency_symbol", "date_dmy", "date_text", "amount_string", "placeholder_client_name",
               "materialized_risks_empty", "materialized_risks_na", "materialized_risks_null", "negative_amount", "version_same_authority",
               "version_different_authority", "duplicate_of_example_inv_2024", "role_outside_rate_card", "days_unit", "pii_person_name",
               "pii_email", "pii_phone", "pii_dni", "pii_client_code", "client_profile_inference", "cancelled_zero_margin", "scanned_pdf",
               "expired_rate_card"}
    assert expected <= seen


def test_quarantine_and_discard_files_carry_a_single_defect(manifest):
    per_file: dict[str, list[str]] = {}
    for d in manifest["defects"]:
        per_file.setdefault(d["file"], []).append(d["expected_destination"])
    for file, dests in per_file.items():
        if {"quarantine", "discard"} & set(dests) and file.startswith("historical_budgets/"):
            assert len(dests) == 1, (file, dests)


def test_golden_references_existing_budgets(corpus_dir, manifest):
    golden = yaml.safe_load((corpus_dir / "retrieval_golden.yaml").read_text(encoding="utf-8"))
    ids = {r["budget_id"] for r in budgets(corpus_dir).values()}
    transcripts = {f.stem for f in (corpus_dir / "meeting_transcripts").glob("*.txt")}
    assert golden["queries"]
    for q in golden["queries"]:
        assert q["transcript_id"] in transcripts
        assert 1 <= len(q["relevant_budget_ids"]) <= 3
        assert set(q["relevant_budget_ids"]) <= ids
    assert len(golden["out_of_coverage"]) == 5
    for q in golden["out_of_coverage"]:
        assert q["transcript_id"] in transcripts and q["relevant_budget_ids"] == [] and q["sector"] in manifest["sectors_uncovered"]


def test_uncovered_sectors_have_no_budgets(corpus_dir, manifest):
    assert set(manifest["sectors_uncovered"]) == {"aeroespacial", "defensa"}
    assert not {r["sector"] for r in budgets(corpus_dir).values()} & set(manifest["sectors_uncovered"])


def test_every_covered_sector_has_a_budget(corpus_dir, manifest):
    found = {r["sector"] for r in budgets(corpus_dir).values()}
    assert len(manifest["sectors_covered"]) == 14
    assert found == set(manifest["sectors_covered"])
    types = {r["project_type"] for r in budgets(corpus_dir).values()}
    assert len(types) >= 7


def test_seeded_people_appear_where_the_manifest_says(corpus_dir, manifest):
    people = yaml.safe_load((corpus_dir / "seeded_people.yaml").read_text(encoding="utf-8"))["people"]
    assert len(people) == 3
    texts = {f"{p.parent.name}/{p.name}": p.read_text(encoding="utf-8") for sub in ("historical_budgets", "meeting_transcripts")
             for p in (corpus_dir / sub).iterdir()}
    for person in people:
        assert len(person["files"]) >= 2
        assert any(f.startswith("meeting_transcripts/") for f in person["files"])
        assert any(f.startswith("historical_budgets/") for f in person["files"])
        hits = {name for name, text in texts.items() if any(i in text for i in person["identifiers"])}
        assert hits == set(person["files"])
    assert {p["key"]: p["files"] for p in people} == {p["key"]: p["files"] for p in manifest["seeded_people"]}


def test_transcripts_mix_formats_and_carry_pii(corpus_dir):
    texts = [f.read_text(encoding="utf-8") for f in (corpus_dir / "meeting_transcripts").glob("*.txt")]
    tagged = [t for t in texts if re.search(r"^\[\d\d:\d\d:\d\d\] .+ \(.+\): ", t, re.M)]
    legacy = [t for t in texts if t not in tagged]
    assert tagged and legacy
    for text in legacy:
        assert int(text.split("·")[2].strip()[:4]) < 2024
    assert all(re.search(r"[\w.]+@[\w.]+\.test", t) for t in texts)


def test_budget_shape_is_cleanable(corpus_dir):
    for name, raw in budgets(corpus_dir).items():
        assert raw["authority"] in {"draft", "proposal", "signed", "actual"}
        assert 1 <= len(raw["phases"]) and raw["client"]["kind"] in {"company", "freelancer", "public"}
        assert (raw["authority"] == "actual") == ("estimated_hours" in raw)
        assert 2 <= raw["duration_weeks"]["min"] <= raw["duration_weeks"]["max"] <= 40


def test_rate_cards(corpus_dir):
    from openpyxl import load_workbook

    sheets = {y: load_workbook(corpus_dir / "rate_cards" / f"rate_card_{y}.xlsx").active for y in (2023, 2024, 2025)}
    for sheet in sheets.values():
        assert [c.value for c in sheet[1][:4]] == ["role", "rate_eur_hour", "min", "max"]
        assert sheet["F1"].value == "valid_from" and sheet["G1"].value is not None
    current = {row[0].value: row[1].value for row in sheets[2025].iter_rows(min_row=2, max_col=4) if row[0].value}
    assert current == {role: rates["rate_eur_hour"] for role, rates in RATE_CARD.items()}
    assert all(sheets[2023][f"B{i}"].value < sheets[2025][f"B{i}"].value for i in range(2, 9))


def test_proposals_have_the_four_sections(corpus_dir):
    from docx import Document

    for path in (corpus_dir / "proposals_docx").glob("*.docx"):
        headings = [p.text for p in Document(path).paragraphs if p.style.name == "Heading 1"]
        assert headings == ["Alcance", "Entregables", "Cronograma", "Riesgos"]


def test_pdf_classes(manifest):
    classes = {p["pdf_class"] for p in manifest["pdfs"]}
    assert classes == {"digital", "digital_with_tables", "scanned"}
    assert [p for p in manifest["pdfs"] if p["should_reject"]][0]["pdf_class"] == "scanned"


def test_full_run_hours_distribution_is_long_tailed():
    corpus = seed_corpus.build_corpus(6, small=False)
    assert len({p.budget_id for p in corpus.projects}) == 150
    assert 200 <= len(corpus.files) <= 240
    stats = seed_corpus.hours_stats(corpus)
    assert 400 <= stats["hours_median"] <= 600
    assert 1400 <= stats["hours_p90"] <= 2400
    assert 40 <= stats["hours_min"] and stats["hours_max"] <= 4000
    assert stats["team_min"] >= 1 and stats["team_max"] <= 8 and stats["weeks_min"] >= 2 and stats["weeks_max"] <= 40
    assert -0.15 <= stats["overrun_min"] and stats["overrun_max"] <= 0.5
    by_sector = {s: len({p.budget_id for p in corpus.projects if p.sector == s}) for s in seed_corpus.SECTORS}
    assert min(by_sector.values()) >= 5
    hours = [h for p in corpus.projects for h in [p.versions[0].total_hours]]
    assert statistics.mean(hours) > statistics.median(hours)  # cola larga
