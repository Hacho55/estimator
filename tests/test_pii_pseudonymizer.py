"""Seudonimización con un analizador simulado (sin spaCy) y, marcados `presidio`, con el real."""

from __future__ import annotations

import logging
import re
from types import SimpleNamespace

import pytest
import structlog

from app.ingestion.pii import Pseudonymizer, generalize_profile, opaque_id, value_hmac
from app.ingestion.pii.pseudonymizer import Span, resolve_overlaps
from app.persistence.repositories import InMemoryMappingStore

SALT = "sal-de-test-0123456789"


def scripted(*pairs: tuple[str, str]):
    """Analizador falso: cada (tipo, texto) se detecta donde aparezca, como haría Presidio."""

    def analyze(text: str):
        found = []
        for entity, needle in pairs:
            for m in re.finditer(re.escape(needle), text):
                found.append(SimpleNamespace(entity_type=entity, start=m.start(), end=m.end(), score=0.85))
        return found

    return analyze


def make(*pairs, store=None, salt=SALT):
    store = store if store is not None else InMemoryMappingStore()
    return Pseudonymizer(store, salt=salt, analyzer=scripted(*pairs)), store


def test_same_value_same_pseudonym_across_calls_and_sources() -> None:
    p, store = make(("PERSON", "Laura Fernández"))
    a = p.apply("Habló Laura Fernández con el equipo.", source_name="actas", source_id="ref-1")
    b = p.apply("Laura Fernández aprobó el alcance.", source_name="presupuestos", source_id="ref-2")
    pseud = store.find_by_hmacs([value_hmac("PERSON", "Laura Fernández", salt=SALT)])[0]
    assert pseud.pseudonym in a.text and pseud.pseudonym in b.text
    assert "Laura" not in a.text + b.text and a.entities == ["PERSON"]
    assert {s["source_name"] for s in pseud.sources} == {"actas", "presupuestos"}


def test_value_hmac_normalizes_case_and_spaces_but_keeps_accents() -> None:
    assert value_hmac("PERSON", "Laura  Fernández", salt=SALT) == value_hmac("PERSON", " laura fernández ", salt=SALT)
    assert value_hmac("PERSON", "María", salt=SALT) != value_hmac("PERSON", "Maria", salt=SALT)
    assert value_hmac("PERSON", "x", salt=SALT) != value_hmac("EMAIL", "x", salt=SALT)
    assert len(value_hmac("PERSON", "x", salt=SALT)) == 64


def test_different_values_get_different_pseudonyms() -> None:
    p, _ = make(("PERSON", "Laura Fernández"), ("PERSON", "Pedro Gil"))
    out = p.apply("Laura Fernández y Pedro Gil", source_name="s", source_id="1").text
    first, second = out.split(" y ")
    assert first != second and "Fernández" not in out


def test_deterministic_across_fresh_stores_and_independent_of_order() -> None:
    names = [f"Persona{i} Apellido{i}" for i in range(30)]
    pairs = [("PERSON", n) for n in names]
    forward, _ = make(*pairs)
    backward, _ = make(*pairs)
    out_f = [forward.apply(n, source_name="s", source_id=str(i)).text for i, n in enumerate(names)]
    out_b = [backward.apply(n, source_name="s", source_id=str(i)).text for i, n in reversed(list(enumerate(names)))]
    assert out_f == list(reversed(out_b))


def test_no_collisions_over_2000_names() -> None:
    names = [f"Nombre{i} Apellido{i}" for i in range(2000)]
    p, store = make(*[("PERSON", n) for n in names])
    outs = {p.apply(n, source_name="s", source_id=str(i)).text for i, n in enumerate(names)}
    assert len(outs) == 2000
    assert len(store._rows) == 2000  # noqa: SLF001


def test_collision_guard_rederives_with_counter(monkeypatch) -> None:
    p, _ = make(("PERSON", "Ana Uno"), ("PERSON", "Ana Dos"))
    original = p._candidate  # noqa: SLF001
    monkeypatch.setattr(p, "_candidate", lambda t, d, attempt: "Fijo Fijo Fijo" if attempt == 0 else original(t, d, attempt))
    one = p.apply("Ana Uno", source_name="s", source_id="1").text
    two = p.apply("Ana Dos", source_name="s", source_id="2").text
    assert one == "Fijo Fijo Fijo" and two != one


def test_replacement_right_to_left_with_overlaps() -> None:
    spans = [Span("PERSON", 0, 5, 0.5), Span("PERSON", 3, 12, 0.5), Span("EMAIL", 20, 30, 0.9), Span("PERSON", 12, 14, 0.5)]
    assert [(s.start, s.end) for s in resolve_overlaps(spans)] == [(3, 12), (12, 14), (20, 30)]
    p, _ = make(("PERSON", "Laura"), ("PERSON", "Laura Fernández"))  # el nombre largo gana sobre el corto
    out = p.apply("Laura Fernández escribió a laura@acme.es hoy", source_name="s", source_id="1")
    assert "Laura" not in out.text and "acme.es" not in out.text and out.entities == ["EMAIL", "PERSON"]
    assert out.text.endswith(" hoy") and "@example.test" in out.text


def test_domain_codes_and_regex_net_without_analyzer_help() -> None:
    p, store = make()
    text = "CLI-0042 pidió BUDGET-2024-0007; DNI 12345678Z, tel +34 612 345 678, IBAN ES9121000418450200051332."
    out = p.apply(text, source_name="s", source_id="1")
    assert "CLI-0042" not in out.text and "BUDGET-" not in out.text and "12345678Z" not in out.text
    assert "612 345" not in out.text and "ES9121" not in out.text and "<IBAN>" in out.text
    assert re.search(r"CLI-\d{4}", out.text) and re.search(r"ref-[0-9a-f]{12}", out.text)
    assert set(out.entities) == {"CLIENT_CODE", "BUDGET_ID", "DNI", "PHONE", "IBAN", "EMAIL"} - {"EMAIL"}
    assert all(r.entity_type != "IBAN" for r in store._rows.values())  # noqa: SLF001 — el IBAN ni se guarda


def test_years_and_amounts_are_not_phones() -> None:
    p, _ = make()
    text = "Entre 2020 2021 2022 y 1234567 horas, 15000 euros."
    assert p.apply(text, source_name="s", source_id="1").text == text


def test_technology_names_are_kept() -> None:
    p, _ = make(("PERSON", "Kafka"), ("PERSON", "Docker Kubernetes"), ("PERSON", "Laura Gil"))
    out = p.apply("Usan Kafka y Docker Kubernetes; contacto Laura Gil.", source_name="s", source_id="1").text
    assert "Kafka" in out and "Docker Kubernetes" in out and "Laura Gil" not in out


def test_no_original_value_in_store_rows_or_logs(capsys) -> None:
    structlog.configure(processors=[structlog.processors.KeyValueRenderer()], logger_factory=structlog.PrintLoggerFactory())
    secrets = ["Laura Fernández", "laura.f@acme.es", "CLI-0042", "BUDGET-2024-0007", "12345678Z"]
    p, store = make(("PERSON", "Laura Fernández"))
    p.apply(" ".join(secrets), source_name="s", source_id="1")
    dumped = repr(store._rows) + capsys.readouterr().out  # noqa: SLF001
    structlog.reset_defaults()
    for secret in secrets:
        assert secret not in dumped and secret.casefold() not in dumped.casefold()


def test_opaque_id_is_stable_salted_and_hides_numbering() -> None:
    a = opaque_id("presupuestos", "BUDGET-2024-0007", salt=SALT)
    assert a == opaque_id("presupuestos", "BUDGET-2024-0007", salt=SALT)
    assert re.fullmatch(r"ref-[0-9a-f]{12}", a) and "BUDGET" not in a and "2024" not in a and "0007" not in a
    assert a != opaque_id("presupuestos", "BUDGET-2024-0008", salt=SALT)
    assert a != opaque_id("presupuestos", "BUDGET-2024-0007", salt="otra-sal")


def test_salt_rotation_breaks_consistency() -> None:
    a, _ = make(("PERSON", "Laura Gil"), salt="sal-1")
    b, _ = make(("PERSON", "Laura Gil"), salt="sal-2")
    assert a.apply("Laura Gil", source_name="s", source_id="1").text != b.apply("Laura Gil", source_name="s", source_id="1").text


def test_fake_values_are_clearly_fake() -> None:
    p, _ = make()
    out = p.apply("a@b.es 12345678Z", source_name="s", source_id="1").text
    assert out.endswith("example.test 99") is False  # orden: email primero
    assert re.search(r"@example\.test", out) and re.search(r"\b99\d{6}[A-Z]\b", out)


# ---------------------------------------------------------------- generalización


def test_generalize_numbers_and_places() -> None:
    out = generalize_profile("Cadena con unos 200 almacenes y 35 empleados en Madrid, Barcelona y Valencia.")
    assert out == "Cadena con cientos de almacenes y decenas de empleados en España."


def test_generalize_keeps_time_units_small_counts_and_years() -> None:
    text = "Fundada en 2008, 3 sedes, 18 meses de contrato y 120 horas."
    assert generalize_profile(text) == text


def test_generalize_thousands_and_region_prefix() -> None:
    assert generalize_profile("1.200 usuarios en la Comunidad de Madrid") == "miles de usuarios en la España"


def test_generalize_honours_k_anonymity_risk() -> None:
    text = "Fundada en 2008 (antes Logis SL), 40 empleados"
    assert "2008" in generalize_profile(text)
    risky = generalize_profile(text, k_anonymity_risk=True)
    assert "2008" not in risky and "Logis" not in risky and "decenas de empleados" in risky


# ---------------------------------------------------------------- Presidio real


@pytest.mark.presidio
def test_presidio_real_detects_people_and_keeps_tech() -> None:
    p = Pseudonymizer(InMemoryMappingStore(), salt=SALT)
    out = p.apply(
        "María López pidió una app con Kafka y Docker. Escribe a maria@acme.es o al 612 345 678.", source_name="actas", source_id="ref-1"
    )
    assert "María López" not in out.text and "maria@acme.es" not in out.text and "Kafka" in out.text and "Docker" in out.text
    again = p.apply("Reunión con María López.", source_name="actas", source_id="ref-2")
    assert again.text.split("con ")[1].rstrip(".") in out.text


@pytest.mark.presidio
def test_presidio_real_over_seeded_files_if_present() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "data" / "corpus"
    people = root / "seeded_people.yaml"
    transcripts = sorted((root / "meeting_transcripts").glob("*")) if (root / "meeting_transcripts").is_dir() else []
    if not people.is_file() or not transcripts:
        pytest.skip("el corpus sembrado aún no existe")
    import yaml

    data = yaml.safe_load(people.read_text(encoding="utf-8"))
    names = [x["name"] if isinstance(x, dict) else x for x in (data.get("people", data) if isinstance(data, dict) else data)]
    names = [n for n in names if isinstance(n, str)]
    p = Pseudonymizer(InMemoryMappingStore(), salt=SALT)
    text = "\n".join(t.read_text(encoding="utf-8", errors="ignore") for t in transcripts[:5] if t.is_file())
    out = p.apply(text, source_name="actas", source_id="ref-seed").text
    leaked = [n for n in names if n in text and n in out]
    assert len(leaked) <= max(1, len(names) // 10), f"nombres sin seudonimizar: {len(leaked)}"


@pytest.fixture(autouse=True)
def _quiet_logging():
    logging.getLogger().setLevel(logging.WARNING)
    yield


def test_closed_labels_and_common_domain_words_are_not_people() -> None:
    """Presidio tomaba «mvp», «Conector» o «Retrasos» por personas y metía un nombre falso en la cabecera del presupuesto."""
    text = "Tipo de proyecto: mvp. Fase Backend: Conector con el ERP. Retrasos en la entrega. Firma Rosa Conector."
    p, store = make(("PERSON", "mvp"), ("PERSON", "Conector"), ("PERSON", "Retrasos"), ("PERSON", "Rosa Conector"))
    out = p.apply(text, source_name="s", source_id="r").text
    assert out.startswith("Tipo de proyecto: mvp. Fase Backend: Conector con el ERP. Retrasos en la entrega. Firma ")
    assert "Rosa" not in out  # Dentro de un nombre detectado entero sí es una persona.
    p, _ = make(("PERSON", "Cadena"))
    out = p.apply("Cadena de clínicas. Lo revisó Cadena. Firma: Cadena. Cadena aprobó.", source_name="s", source_id="r").text
    assert out.startswith("Cadena de clínicas. Lo revisó ") and out.count("Cadena") == 1
    out = p.apply("Cadena con cientos de almacenes. Cadena de Acme aprobó. Cadena en la reunión pidió.", source_name="s", source_id="r").text
    assert out.startswith("Cadena con cientos") and out.count("Cadena") == 1  # Ante la duda es un apellido.
    p, _ = make(("PERSON", "Banca"))
    assert "Banca" not in p.apply("Firma Banca hoy", source_name="s", source_id="r").text  # La etiqueta va en minúsculas.
