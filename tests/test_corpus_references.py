"""Clientes en el texto libre y enlace de las fuentes con el presupuesto que citan (sesión 7, F0)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.domain import normalize
from app.ingestion.loaders import FilesystemLoader, LoaderError
from app.ingestion.loaders.base import Blob
from app.ingestion.orchestrator import IngestionError, run_ingestion
from app.ingestion.parsers import default_registry
from app.ingestion.parsers.base import ParsedUnit
from app.ingestion.pii import Pseudonymizer, forget_subject
from app.ingestion.pii.clients import ClientDirectory
from app.ingestion.pii.hashing import budget_ref, legacy_variants, opaque_id, value_hmac
from app.ingestion.references import CorpusReferences, budget_labels, drop_proposed_refs, link_units, links
from app.persistence.repositories import InMemoryJobsRepository, InMemoryMappingStore
from tests.ingestion_helpers import build_small_corpus, fake_analyzer, known_person_names, real_catalog, seeded_phones

CLIENTS = [
    ("Clínicas Mediterráneo, S.L.", "company"),
    ("CENTRO MEDICO AURORA", "company"),
    ("Servicio de Salud del Alto Tajo", "public"),
    ("Inés Marín", "freelancer"),
]


class NoRows(InMemoryMappingStore):
    def get_or_create(self, *args, **kwargs):
        raise AssertionError("no debía crear una correspondencia")


def scrub(text: str, *, clients=CLIENTS, analyzer=lambda _t: [], store=None) -> str:
    pseudonymizer = Pseudonymizer(store or InMemoryMappingStore(), analyzer=analyzer)
    return pseudonymizer.apply(text, source_name="s", source_id="r", clients=ClientDirectory(clients)).text


# ----------------------------------------------------------------------------- directorio


@pytest.mark.parametrize(
    "written",
    [
        "Clínicas Mediterráneo, S.L.", "Clínicas Mediterráneo SL", "CLINICAS MEDITERRANEO", "clínicas  mediterráneo",
        "Clínicas Mediterráneo S.L.U.", "Clínicas \t   Mediterráneo", "Clínicas Mediterráneo", "Centro Médico Aurora",
        "Centro Médico Aurora SA", "SERVICIO DE SALUD DEL ALTO TAJO",
    ],
)
def test_known_clients_are_masked_whatever_the_spelling(written) -> None:
    store = NoRows()  # Nada que mapear: nada que olvidar.
    assert scrub(f"Preparada para {written} (Alcance).", store=store) == "Preparada para <CLIENTE> (Alcance)."


def test_the_rest_of_the_sentence_survives() -> None:
    out = scrub("Reunión con Clínicas Mediterráneo, S.L. Sobre la app móvil en React Native y PostgreSQL.")
    assert "<CLIENTE>" in out and "app móvil en React Native y PostgreSQL" in out
    assert scrub("Las clínicas del Mediterráneo usan la app") == "Las clínicas del Mediterráneo usan la app"


def test_unknown_companies_are_caught_by_their_legal_form() -> None:
    assert scrub("Un acuerdo con Suministros del Ebro, S.A. para el portal.") == "Un acuerdo con <CLIENTE> para el portal."
    assert scrub("Contrato con Talleres Ruiz SLU.") == "Contrato con <CLIENTE>."
    assert scrub("Un acuerdo con Suministros del Ebro, s.l. para el portal.") == "Un acuerdo con <CLIENTE> para el portal."
    assert scrub("REUNIÓN CON TALLERES RUIZ SLU para el portal") == "REUNIÓN CON <CLIENTE> para el portal"
    for text in ("Migración a SQL Server y SAP", "La API usa SLA de 99,9 %", "Fase de salida (SL) interna", "Servidor SA de pruebas"):
        assert scrub(text) == text


def test_freelancers_are_people_even_in_capitals() -> None:
    store = InMemoryMappingStore()
    out = scrub("Reunión con INES MARIN sobre el portal.", store=store)
    assert "INES MARIN" not in out and "<CLIENTE>" not in out
    again = scrub("Firma INES MARIN.", store=store)
    pseudonym = out.removeprefix("Reunión con ").removesuffix(" sobre el portal.")
    assert again == f"Firma {pseudonym}."


@pytest.mark.parametrize(
    "names",
    [
        [("Inés Marín", "freelancer"), ("INES MARIN", "freelancer")],
        [("INES MARIN", "freelancer"), ("Inés Marín", "freelancer")],
    ],
)
def test_every_spelling_of_a_freelancer_shares_the_registered_identity(names) -> None:
    """El olvido pide el nombre registrado: si cada grafía tuviera su correspondencia, dejaría documentos atrás."""
    store = InMemoryMappingStore()
    for written in ("Inés Marín", "INES MARIN", "Ines Marin"):
        scrub(f"Firma {written}.", clients=names, store=store)
    assert len({scrub(f"Firma {w}.", clients=names, store=store) for w in ("Inés Marín", "INES MARIN", "Ines Marin")}) == 1
    # Aunque el histórico gane o pierda una grafía, la correspondencia no cambia.
    assert scrub("Firma INES MARIN.", clients=names[:1], store=store) == scrub("Firma INES MARIN.", clients=names[1:], store=store)
    assert registered(store)


def registered(store) -> bool:
    """Un olvido pedido con el nombre acentuado encuentra la correspondencia del autónomo."""
    return len(store.find_by_hmacs([value_hmac("PERSON", v) for v in legacy_variants("PERSON", "Inés Marín")])) == 1


@pytest.mark.parametrize(
    "names",
    [
        [("Inés Marín", "freelancer"), ("INES MARIN", "")],
        [("INES MARIN", "company"), ("Inés Marín", "freelancer")],
    ],
)
def test_the_kind_of_a_client_does_not_depend_on_the_reading_order(names) -> None:
    assert "<CLIENTE>" not in scrub("Firma Inés Marín.", clients=names)


def test_the_kind_is_read_like_the_cleaning_reads_it() -> None:
    assert "<CLIENTE>" not in scrub("Firma Inés Marín.", clients=[("Inés Marín", "  Freelancer ")])


@pytest.mark.parametrize("name", ["Ana Pérez-Gómez", "José M.ª O'Donnell", "Íñigo  Sáez·Díaz"])
def test_a_freelancer_with_punctuation_can_be_forgotten_with_any_spelling(name, tmp_path) -> None:
    store = InMemoryMappingStore()
    scrub(f"Firma {name} hoy.", clients=[(name, "freelancer")], store=store)
    for asked in (name, name.upper()):
        report = forget_subject([asked], store=store, documents_dir=tmp_path, operator="dpo", dry_run=True)
        assert report.mappings_deleted == 1, asked


@pytest.mark.parametrize(
    "written",
    ["Firma Inés Marín de Acme Retail S.L. hoy",
     "Firma Talleres Inés Marín, S.L. hoy", "Firma Acme y Inés Marín SLU hoy", "Firma Inés Marín S.L. hoy"],
)
def test_a_company_name_does_not_swallow_a_registered_freelancer(written) -> None:
    store = InMemoryMappingStore()
    out = scrub(written, store=store)
    assert registered(store) and "<CLIENTE>" in out
    assert not {"Inés", "Marín", "Acme", "Talleres", "Retail"} & set(re.findall(r"\w+", out))


def test_the_identity_is_the_registered_key_and_not_the_one_in_the_text() -> None:
    store = InMemoryMappingStore()
    scrub("Firma J.R. Pérez hoy.", clients=[("J. R. Pérez", "freelancer")], store=store)
    for asked in ("J. R. Pérez", "J.R. Pérez", "JR Pérez"):
        assert len(store.find_by_hmacs([value_hmac("PERSON", v) for v in legacy_variants("PERSON", asked)])) == 1, asked
    store = InMemoryMappingStore()
    assert "Pérez" not in scrub("Firma J. R. Pérez hoy.", clients=[("J.R. Pérez", "freelancer")], store=store)
    for asked in ("J.R. Pérez", "J. R. Pérez", "JR Pérez", "j r perez"):
        assert len(store.find_by_hmacs([value_hmac("PERSON", v) for v in legacy_variants("PERSON", asked)])) == 1, asked
    assert scrub("El portal de 3M sl y de 3m.", clients=[("3M", "company")]) == "El portal de <CLIENTE> y de 3m."


def test_an_affiliation_does_not_split_a_registered_name() -> None:
    store = InMemoryMappingStore()
    partial = lambda text: [SimpleNamespace(entity_type="PERSON", start=6, end=11, score=0.9)]  # noqa: E731
    out = scrub("Firma María, de la Cruz hoy", clients=[("María de la Cruz", "freelancer")], analyzer=partial, store=store)
    assert "Cruz" not in out and "<" not in out
    assert store.find_by_hmacs([value_hmac("PERSON", v) for v in legacy_variants("PERSON", "María de la Cruz")])


def test_a_registered_company_does_not_swallow_a_registered_freelancer_either() -> None:
    store = InMemoryMappingStore()
    out = scrub("Firma Inés Marín Consultoría hoy", clients=[*CLIENTS, ("Inés Marín Consultoría", "company")], store=store)
    assert registered(store) and "Marín" not in out and "Consultoría" not in out


def test_the_registered_name_wins_over_a_longer_guess() -> None:
    def longer(text: str):
        start = text.find("Dña.")
        return [] if start < 0 else [SimpleNamespace(entity_type="PERSON", start=start, end=start + len("Dña. INES MARIN"), score=0.99)]

    store = InMemoryMappingStore()
    out = scrub("Firma Dña. INES MARIN hoy", analyzer=longer, store=store)
    assert "INES" not in out and registered(store)
    assert store.get("PERSON", value_hmac("PERSON", "Dña. INES MARIN")) is None


def test_structured_identifiers_win_over_a_client_name() -> None:
    store = InMemoryMappingStore()
    out = scrub("Escribe a Clínicas Mediterráneo SL@acme.es hoy", store=store)
    assert store.get("EMAIL", value_hmac("EMAIL", "SL@acme.es")) is not None
    assert "Mediterr" not in out and "acme" not in out


def test_a_partial_person_detection_does_not_leave_half_a_client_name() -> None:
    def half(text: str):
        start = text.index("Clínicas")
        return [SimpleNamespace(entity_type="PERSON", start=start, end=start + len("Clínicas"), score=0.99)]

    assert scrub("De Clínicas Mediterráneo, S.L. vino el gerente", analyzer=half) == "De <CLIENTE> vino el gerente"


def test_a_prospect_is_caught_by_the_affiliation_of_a_detected_person() -> None:
    def people(text: str):
        start = text.find("Ana Ruiz")
        return [] if start < 0 else [SimpleNamespace(entity_type="PERSON", start=start, end=start + len("Ana Ruiz"), score=0.9)]

    out = scrub("Reunión con Ana Ruiz, de Aeroestructuras del Tajo. Por parte de la agencia", analyzer=people)
    assert ", de <CLIENTE>. Por parte de la agencia" in out
    assert "<CLIENTE>" not in scrub("Reunión con Ana Ruiz, de INES MARIN. Por parte", analyzer=people)  # Autónoma: persona.
    assert ", de <CLIENTE>." in scrub("Con Ana Ruiz, de Fundación para la Investigación Biomédica.", analyzer=people)
    store = InMemoryMappingStore()
    out = scrub("Con Ana Ruiz, de Acme Norte y INES MARIN.", analyzer=people, store=store)
    assert "Acme" not in out and "INES" not in out and registered(store)
    assert "<CLIENTE>" not in scrub("Con Ana Ruiz, de INES MARIN Responsable del proyecto", analyzer=people)
    both = lambda text: [*people(text), *(SimpleNamespace(entity_type="PERSON", start=i, end=i + 4, score=0.9)  # noqa: E731
                                          for i in [text.find("Tajo")] if i >= 0)]
    assert "Aeroestructuras" not in scrub("Con Ana Ruiz, de Aeroestructuras del Tajo. Por", analyzer=both)
    assert "Kafka" in scrub("Habla Ana Ruiz, de Kafka sobre todo", analyzer=people)
    assert scrub("El módulo, de Aeroestructuras del Tajo") == "El módulo, de Aeroestructuras del Tajo"  # Sin persona no se adivina.


def test_placeholders_and_technologies_are_not_client_names() -> None:
    assert scrub("Preparada para 3M. El 3m no", clients=[("3M", "company")]) == "Preparada para <CLIENTE>. El 3m no"
    short = [("RÍO", "company"), ("Li", "freelancer")]
    out = scrub("Reunión con RÍO; firma LI. El río y la lista siguen", clients=short)
    assert "RÍO" not in out and "LI." not in out and "El río y la lista siguen" in out
    directory = ClientDirectory([("TBD", "company"), ("", "company"), ("N/A", "public"), ("Kafka", "company"), (None, "company")])
    assert len(directory) == 0
    assert directory.spans("Kafka con TBD y N/A") == []


# ----------------------------------------------------------------------------- referencias


def test_a_cited_budget_gets_the_same_opaque_id_as_its_document() -> None:
    out = scrub("Referencia BUDGET-2024-0007.", store=NoRows())
    assert out == f"Referencia {opaque_id('historical_budgets', 'BUDGET-2024-0007')}."
    assert budget_ref("BUDGET-2024-0007") == opaque_id("historical_budgets", "BUDGET-2024-0007")


def test_units_inherit_labels_and_reference_from_the_only_budget_they_cite() -> None:
    units = [
        ParsedUnit("PROP-1", "sec-0001", "Referencia BUDGET-2024-0007.", {"title": "Propuesta"}),
        ParsedUnit("PROP-1", "sec-0002", "Entregables.", {"project_type": "propio"}),
        ParsedUnit("PROP-5", "sec-0001", "Alcance.", {"title": "Propuesta BUDGET-2024-0008"}),
        ParsedUnit("PROP-2", "sec-0001", "Referencia BUDGET-2024-0007.", {"section_title": "Alcance BUDGET-2024-0008"}),
        ParsedUnit("PROP-3", "sec-0001", "Referencia BUDGET-2020-9999."),
        ParsedUnit("PROP-4", "sec-0001", "Sin referencia."),
    ]
    references = CorpusReferences(budgets={
        "BUDGET-2024-0007": {"sector": "banca", "project_type": "movil"},
        "BUDGET-2024-0008": {"sector": "salud", "project_type": "web"},
    })
    assert link_units(units, references) == {"linked": 2, "ambiguous": 1, "unknown": 1}
    first, second, third, *others = units
    assert (first.metadata["sector"], first.metadata["project_type"]) == ("banca", "movil")
    assert (second.metadata["sector"], second.metadata["project_type"]) == ("banca", "propio")  # No pisa al parser.
    assert first.metadata["extra"]["budget_ref"] == second.metadata["extra"]["budget_ref"] == budget_ref("BUDGET-2024-0007")
    assert third.metadata["extra"]["budget_ref"] == budget_ref("BUDGET-2024-0008") and third.metadata["sector"] == "salud"
    assert all("sector" not in unit.metadata and "extra" not in unit.metadata for unit in others)


def test_a_reference_proposed_by_a_parser_is_dropped() -> None:
    units = [ParsedUnit("X", "p", "Sin cita.", {"extra": {"budget_ref": "Ana Ruiz", "turn": 1}})]
    drop_proposed_refs(units)
    assert units[0].metadata["extra"] == {"turn": 1}


def test_only_sources_with_a_declared_authority_link() -> None:
    catalog = real_catalog()
    assert links(catalog.find("proposals_docx")) and not links(catalog.find("meeting_transcripts"))


# ----------------------------------------------------------------------------- de punta a punta


@pytest.fixture(scope="module")
def corpus(tmp_path_factory) -> Path:
    return build_small_corpus(tmp_path_factory.mktemp("corpus"))


def ingest(corpus: Path, tmp_path: Path, name: str, **overrides):
    store = InMemoryMappingStore()
    args = dict(
        catalog=real_catalog(), loader=FilesystemLoader(corpus), registry=default_registry(), jobs=InMemoryJobsRepository(),
        mapping_store=store, pseudonymizer=Pseudonymizer(store, analyzer=fake_analyzer(known_person_names(corpus), seeded_phones(corpus))),
        write_dir=tmp_path / "documents", quarantine_dir=tmp_path / "quarantine",
    )
    return run_ingestion(name, **{**args, **overrides})


def raw_client_names(corpus: Path) -> set[str]:
    names = set()
    for path in (corpus / "historical_budgets").glob("*.json"):
        name = (json.loads(path.read_text(encoding="utf-8")).get("client") or {}).get("name")
        if isinstance(name, str) and not normalize.is_null_placeholder(name):
            names.add(name)
    return names


@pytest.mark.parametrize("source", ["historical_budgets", "meeting_transcripts", "proposals_docx"])
def test_no_client_name_survives_in_any_source(corpus, tmp_path, source) -> None:
    result = ingest(corpus, tmp_path, source)
    assert result.documents and result.report["client_directory"] > 0
    names = {normalize.client_key(name) for name in raw_client_names(corpus)}
    cited = cited_names(names, raw_text(corpus, source))
    assert cited  # Si la entrada no nombrara a nadie, no probaría nada.
    assert cited_names(names, "\n".join(d.model_dump_json() for d in result.documents)) == set()


def cited_names(keys: set[str], text: str) -> set[str]:
    """En cualquier grafía: sin acentos, mayúsculas ni puntuación."""
    folded = f" {normalize.client_key(text)} "
    return {key for key in keys if f" {key} " in folded}


def raw_text(corpus: Path, name: str) -> str:
    source = real_catalog().find(name)
    parser = default_registry().for_format(source.format)
    parsed = [parser.parse(blob) for blob in FilesystemLoader(corpus).load(source)]
    return "\n".join([unit.text for p in parsed for unit in p.units] + [json.dumps(r, ensure_ascii=False) for p in parsed for r in p.records])


def test_proposals_link_to_their_budget_and_get_its_labels(corpus, tmp_path) -> None:
    published = {d.metadata.source_id: d.metadata for d in ingest(corpus, tmp_path, "historical_budgets").documents}
    result = ingest(corpus, tmp_path, "proposals_docx")
    linked = [d for d in result.documents if "budget_ref" in d.metadata.extra]
    assert linked and result.report["budget_links"]["linked"] == len({d.metadata.source_id for d in linked})
    cited = {d.metadata.source_id: re.search(r"ref-[0-9a-f]{12}", d.content)[0] for d in result.documents if "Referencia" in d.content}
    assert len(set(cited.values())) > 1
    for document in linked:
        ref = document.metadata.extra["budget_ref"]
        assert ref == cited[document.metadata.source_id]  # El de su propia cita, no el de otra.
        assert (document.metadata.sector, document.metadata.project_type) == (published[ref].sector, published[ref].project_type)


def test_meetings_do_not_learn_which_budget_they_belong_to(corpus, tmp_path) -> None:
    """El enlace reunión → presupuesto es la respuesta del golden de recuperación: no puede estar en el corpus."""
    result = ingest(corpus, tmp_path, "meeting_transcripts")
    assert "budget_links" not in result.report
    assert all("budget_ref" not in d.metadata.extra for d in result.documents)


def test_a_meeting_can_be_rebuilt_from_its_turns(corpus, tmp_path) -> None:
    meetings: dict[str, list] = {}
    for document in ingest(corpus, tmp_path, "meeting_transcripts").documents:
        meetings.setdefault(document.metadata.source_id, []).append(document)
    for turns in meetings.values():
        numbers = [d.metadata.extra["turn"] for d in turns]
        assert numbers == sorted(set(numbers)) and numbers[0] == 1
        assert len({(d.metadata.sector, d.metadata.valid_from) for d in turns}) == 1


def test_without_the_history_nothing_with_pii_is_published(corpus, tmp_path) -> None:
    class Broken:
        def load(self, source):
            if source.name == "historical_budgets":
                raise LoaderError("location_missing", "no está")
            yield Blob("a.txt", b"# TR-2026-0001 \xc2\xb7 salud \xc2\xb7 2026-01-10\nUn p\xc3\xa1rrafo.\n")

    jobs = InMemoryJobsRepository()
    with pytest.raises(IngestionError) as error:
        ingest(corpus, tmp_path, "meeting_transcripts", loader=Broken(), jobs=jobs)
    assert error.value.code == "references_unavailable"
    assert not (tmp_path / "documents").exists() or not list((tmp_path / "documents").glob("*.jsonl"))


def test_an_unreadable_history_file_stops_the_ingestion(corpus, tmp_path) -> None:
    """Puede ser el único fichero que nombra a un cliente: con el directorio a medias no se publica."""
    class OneBroken(FilesystemLoader):
        def load(self, source):
            yield from super().load(source)
            if source.name == "historical_budgets":
                yield Blob("roto.json", b"{")

    for source in ("meeting_transcripts", "historical_budgets"):  # También el propio histórico: se cita a sí mismo.
        with pytest.raises(IngestionError) as error:
            ingest(corpus, tmp_path, source, loader=OneBroken(corpus))
        assert error.value.code == "references_unavailable"


def test_inherited_labels_come_only_from_the_closed_vocabulary() -> None:
    record = SimpleNamespace(budget_id="BUDGET-2026-0001", version=1, sector="Clínica de Ana Ruiz", project_type="web")
    assert budget_labels([record]) == {"BUDGET-2026-0001": {"project_type": "web"}}


def test_a_source_without_pii_links_too_and_says_when_it_cannot(corpus, tmp_path) -> None:
    catalog = real_catalog().model_copy(deep=True)
    proposals = catalog.find("proposals_docx")
    proposals.sensitivity.contains_pii, proposals.sensitivity.pii_types = False, []
    assert ingest(corpus, tmp_path, "proposals_docx", catalog=catalog).report["budget_links"]["linked"] > 0
    catalog.sources = [s for s in catalog.sources if s.name != "historical_budgets"]
    result = ingest(corpus, tmp_path, "proposals_docx", catalog=catalog)
    assert result.report["budget_links_unavailable"] is True and result.documents


def test_a_catalog_without_the_history_stops_the_ingestion(corpus, tmp_path) -> None:
    catalog = real_catalog().model_copy(deep=True)
    catalog.sources = [s for s in catalog.sources if s.name != "historical_budgets"]
    with pytest.raises(IngestionError) as error:
        ingest(corpus, tmp_path, "meeting_transcripts", catalog=catalog)
    assert error.value.code == "references_unavailable"


def test_references_cannot_be_injected_into_the_canonical_corpus(corpus, tmp_path) -> None:
    class Persistent(InMemoryMappingStore):
        persistent = True

    store = Persistent()
    with pytest.raises(IngestionError) as error:
        ingest(corpus, tmp_path, "meeting_transcripts", mapping_store=store, pseudonymizer=Pseudonymizer(store, analyzer=lambda _t: []),
               references=CorpusReferences())
    assert error.value.code == "references_injected"


def test_a_speaker_covered_by_halves_is_masked_by_role(corpus, tmp_path) -> None:
    class OneMeeting:
        def load(self, source):
            turns = "".join(f"[00:00:0{n}] Ana Acme Norte (cliente): Hola.\n" for n in range(1, 5))
            yield Blob("a.txt", f"# TR-2026-0001 · salud · 2026-01-10\n\n{turns}".encode())

    references = CorpusReferences(ClientDirectory([("Acme Norte", "company")]))
    document, *_ = ingest(corpus, tmp_path, "meeting_transcripts", loader=OneMeeting(), references=references).documents
    assert document.metadata.extra["speaker"] == "cliente" and document.content == "cliente (cliente): Hola."


def test_given_references_are_used_instead_of_reading_the_history(corpus, tmp_path) -> None:
    class NoHistory:
        def load(self, source):
            assert source.name != "historical_budgets"
            yield Blob("a.txt", "# TR-2026-0001 · salud · 2026-01-10\nHablamos de Acme Norte.\n".encode())

    references = CorpusReferences(ClientDirectory([("Acme Norte", "company")]))
    result = ingest(corpus, tmp_path, "meeting_transcripts", loader=NoHistory(), references=references)
    assert [d.content for d in result.documents] == ["Hablamos de <CLIENTE>."]
