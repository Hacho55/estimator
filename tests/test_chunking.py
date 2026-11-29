"""Troceado sin red (sesión 7, F1): documento a trocear, cortes, estrategias, registro y estadísticos."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from app.rag import tokens
from app.rag.analysis.stats import chunking_stats, percentile
from app.rag.chunking import base, registry, splitting
from app.rag.chunking.source import RenderOptions, UnknownDocumentKind, build_sources
from app.rag.chunking.strategies import BlockWindowChunker, FixedChunker, RecursiveChunker, SentenceWindowChunker
from app.schemas.chunking import ChunkingResult, ChunkMetadata
from app.schemas.ingestion import Document, DocumentMetadata
from scripts import compare_chunkers

LONG = " ".join(f"La frase número {i} describe el módulo de facturación electrónica con ñ y acentos." for i in range(200))


def document(doc_id: str, content: str, parser: str, source_id: str = "ref-000000000001", **meta) -> Document:
    fields = dict(
        source_name="s", source_location="s", layer="rag", access_level="confidential", contains_pii=True, catalog_version="1",
        source_id=source_id, ingested_at=datetime(2026, 1, 1, tzinfo=UTC), parser_name=parser, parser_version="1", pseudonymized=True,
    )
    return Document(id=doc_id, content=content, metadata=DocumentMetadata(**{**fields, **meta}))


BUDGET = "\n".join([
    "App de citas.", "Sector: salud. Tipo de proyecto: movil.", "Cliente: Cadena de clínicas.", "Desarrollo de una app.",
    "Tecnologías: Kotlin, Firebase.", "Fase Diseño: Prototipo (ux_ui).", "Fase Backend: API (backend), Push (backend).",
    "Riesgos: Retrasos.", "Suposiciones: Un idioma.",
])


def budget(doc_id: str = "s:1:signed", content: str = BUDGET, authority: str = "signed", **meta) -> Document:
    extra = {"hours_by_phase": {"Diseño": 32.0, "Backend": 68.0}, "total_hours": 100.0, "technologies": ["Kotlin", "Firebase"]}
    return document(doc_id, content, "budget_json", authority=authority, sector="salud", project_type="movil", title="App de citas",
                    valid_from=date(2024, 5, 1), extra=extra, **meta)


def turn(number: int, text: str, role: str = "cliente", speaker: str = "Ana Ficticia Ruiz") -> Document:
    return document(f"s:m:turn-{number:04d}", f"{speaker} ({role}): {text}", "transcript_txt", sector="salud", valid_from=date(2024, 1, 2),
                    extra={"turn": number, "speaker": speaker, "role": role, "timestamp": "00:00:01"})


def sections() -> list[Document]:
    return [
        document("s:p:sec-0001", "Desarrollo de una app.", "docx", title="Propuesta: App", section_title="Alcance", sector="salud",
                 project_type="movil", extra={"budget_ref": "ref-aaaaaaaaaaaa"}),
        document("s:p:sec-0002", "API (56 h)\nPush (12,5 h)", "docx", title="Propuesta: App", section_title="Entregables", sector="salud",
                 extra={"budget_ref": "ref-aaaaaaaaaaaa"}),
    ]


def corpus() -> list[Document]:
    return [budget(), *[d.model_copy(deep=True, update={"metadata": d.metadata.model_copy(update={"source_id": "ref-000000000002"})})
                        for d in (turn(2, "Queremos un portal."), turn(1, "Hola.", "comercial"))],
            *[d.model_copy(update={"metadata": d.metadata.model_copy(update={"source_id": "ref-000000000003"})}) for d in sections()]]


def long_meeting(n: int = 40) -> list[Document]:
    return [turn(i, f"Intervención {i}. " + "Hablamos del módulo de pagos y de sus plazos. " * 4) for i in range(1, n + 1)]


# ----------------------------------------------------------------------------- documento a trocear


def test_a_budget_is_header_plus_blocks_and_nothing_is_lost() -> None:
    (source,) = build_sources([budget()])
    assert source.kind == "budget" and f"{source.header}\n{source.body}" == BUDGET
    assert [(b.label, b.component, b.hours) for b in source.blocks] == [
        ("Resumen", False, None), ("Diseño", True, 32.0), ("Backend", True, 68.0), ("Riesgos", False, None), ("Suposiciones", False, None),
    ]


def test_only_the_highest_authority_of_a_budget_is_chunked() -> None:
    (source,) = build_sources([budget("s:1:proposal", authority="proposal"), budget("s:1:actual", authority="actual"), budget()])
    assert source.metadata.authority == "actual" and source.document_ids == ["s:1:actual"]
    versions = [budget(f"s:1:signed:v{n}") for n in (2, 10)]
    for d, n in zip(versions, (2, 10), strict=True):
        d.metadata.extra["version"] = n
    for order in (versions, versions[::-1]):
        assert build_sources(order)[0].document_ids == ["s:1:signed:v10"]  # Por número, no por texto.


def test_a_title_of_several_lines_stays_in_the_header() -> None:
    (source,) = build_sources([budget(content=BUDGET.replace("App de citas.", "App de citas\nFase: piloto."))])
    assert source.header == "App de citas\nFase: piloto.\nSector: salud. Tipo de proyecto: movil."
    assert source.blocks[0].label == "Resumen"


def test_a_section_with_only_figures_does_not_bring_them_back() -> None:
    (source,) = build_sources([document("s:p:sec-0001", "(56 h)", "docx", section_title="Horas")])
    assert source.body == "Horas."


def test_every_chunk_depends_on_the_document_that_gives_its_title() -> None:
    chunks = registry.build("structural").chunk(build_sources(sections())).chunks
    assert chunks[1].metadata.document_ids == ["s:p:sec-0002", "s:p:sec-0001"]
    pages = [document(f"s:p:page-{n:04d}", f"Página {n}.", "pdf", page_number=n, sector="salud") for n in (1, 2)]
    assert registry.build("structural").chunk(build_sources(pages)).chunks[1].metadata.document_ids[-1] == "s:p:page-0001"


def test_a_mixed_batch_is_routed_by_kind() -> None:
    results = {r.strategy.split("-v")[0]: {c.metadata.kind for c in r.chunks} for r in registry.chunk_by_kind(build_sources(corpus()))}
    assert results == {"whole": {"budget"}, "structural": {"budget", "sections"}, "block_window": {"meeting"}}


def test_a_meeting_is_its_turns_in_order_by_role_and_without_names() -> None:
    (source,) = build_sources([turn(10, "Último."), turn(2, "Segundo."), turn(1, "Primero.", "comercial")])
    assert source.body == "comercial: Primero.\ncliente: Segundo.\ncliente: Último."
    odd = turn(1, "Hola.", "cliente")
    odd.content = odd.content.replace("(cliente)", "(Eva Ficticia Gil)")  # El detector tomó el papel por un nombre.
    assert build_sources([odd])[0].body == "cliente: Hola."
    assert "Ana" not in source.header and "2024" not in source.header and "Sector: salud." in source.header


def test_figures_stay_out_of_the_text_unless_asked() -> None:
    plain = build_sources(corpus())
    asked = build_sources(corpus(), RenderOptions(figures=True))
    text = "\n".join(f"{s.header}\n{s.body}" for s in plain)
    assert "56" not in text and "12,5" not in text and "2024" not in text and "Horas" not in text
    text = "\n".join(f"{s.header}\n{s.body}" for s in asked)
    assert "(56 h)" in text and "Año: 2024." in text and "Horas: 68." in text


def test_the_kind_comes_from_the_pipeline_and_an_unknown_one_fails() -> None:
    assert sorted(s.kind for s in build_sources(corpus())) == ["budget", "meeting", "sections"]
    for broken in ([document("x", "texto", "spoof")], [budget(), document("x", "texto", "docx")]):
        with pytest.raises(UnknownDocumentKind):
            build_sources(broken)


# ----------------------------------------------------------------------------- cortes


@pytest.mark.parametrize("size", [1, 7, 64, 512])
def test_cuts_without_overlap_lose_nothing_and_respect_the_size(size) -> None:
    text = f"{LONG}\n\nPárrafo con emoji 👩‍💻 y más texto.\n" + "sinespacios" * 60
    for spans in (splitting.fixed_spans(text, size), splitting.recursive_spans(text, size)):
        assert "".join(text[a:b] for a, b in spans) == text
        # Un carácter de varios tokens no se parte: puede pasarse por él.
        assert all(tokens.count_tokens(text[a:b]) <= size + 12 for a, b in spans)
        assert "�" not in "".join(text[a:b] for a, b in spans)


def test_fixed_windows_overlap_and_stop_at_the_end() -> None:
    spans = splitting.fixed_spans(LONG, 100, 80)
    assert all(a2 < b1 for (_, b1), (a2, _) in zip(spans, spans[1:], strict=False))
    assert spans[-1][1] == len(LONG) and sum(end == len(LONG) for _, end in spans) == 1  # Sin cola repetida.
    emoji = "👩‍💻🧑🏽‍🚀" * 5
    for size, step in ((1, 1), (4, 1), (5, 2)):
        spans = splitting.fixed_spans(emoji, size, step)
        assert spans[-1][1] == len(emoji) and all(a1 < a2 for (a1, _), (a2, _) in zip(spans, spans[1:], strict=False))
    with pytest.raises(ValueError):
        splitting.fixed_spans(LONG, 10, 0)


def test_recursive_prefers_strong_separators_and_overlaps_whole_fragments() -> None:
    text = "Uno dos tres.\n\nCuatro cinco seis.\n\nSiete ocho nueve."
    pieces = [text[a:b] for a, b in splitting.recursive_spans(text, 8)]
    assert pieces == ["Uno dos tres.\n\n", "Cuatro cinco seis.\n\n", "Siete ocho nueve."]
    spans = splitting.recursive_spans(LONG, 120, 40)
    assert all(a2 < b1 for (_, b1), (a2, _) in zip(spans, spans[1:], strict=False))
    assert all(a1 < a2 for (a1, _), (a2, _) in zip(spans, spans[1:], strict=False))  # Siempre avanza.
    with pytest.raises(ValueError):
        splitting.recursive_spans(LONG, 10, 10)


def test_sentences_keep_decimals_and_abbreviated_stack_names_together() -> None:
    assert splitting.sentences("Usa Node.js 20.1 y v2.5. ¿Qué más? Nada.") == ["Usa Node.js 20.1 y v2.5.", "¿Qué más?", "Nada."]


# ----------------------------------------------------------------------------- estrategias


@pytest.mark.parametrize("name", sorted(registry.free_strategies()))
def test_every_strategy_is_deterministic_traceable_and_shares_the_header(name) -> None:
    documents = corpus()
    first, again = (registry.build(name).chunk(build_sources(docs)) for docs in (documents, list(reversed(documents))))
    assert first == again and first.documents == 3 and first.chunks
    ids = {d.id for d in documents}
    for chunk in first.chunks:
        source = next(s for s in build_sources(documents) if s.source_id == chunk.metadata.source_id)
        assert chunk.text.startswith(f"{source.header}\n\n") and chunk.payload.startswith(source.header)
        assert chunk.chunk_id.startswith(f"s:{source.source_id}::{first.strategy}::")
        assert chunk.text == f"{source.header}\n\n{chunk.body}"
        assert set(chunk.metadata.document_ids) <= ids
        assert chunk.token_count == tokens.count_tokens(chunk.text) and chunk.body_tokens < chunk.token_count
        assert chunk.metadata.kind == source.kind and chunk.metadata.access_level == "confidential"
    assert {i for c in first.chunks for i in c.metadata.document_ids} == ids  # Ningún documento se queda sin chunk.


def test_structural_gives_one_chunk_per_unit_with_its_own_hours() -> None:
    result = registry.build("structural").chunk(build_sources([budget()]))
    meta = {c.metadata.component: c.metadata for c in result.chunks}
    assert list(meta) == ["Resumen", "Diseño", "Backend", "Riesgos", "Suposiciones"]
    assert (meta["Backend"].level, meta["Backend"].hours, meta["Riesgos"].level) == ("component", 68.0, "part")
    assert meta["Backend"].technologies == ["Kotlin", "Firebase"] and meta["Backend"].valid_from == date(2024, 5, 1)
    (whole,) = registry.build("whole").chunk(build_sources([budget()])).chunks
    assert whole.metadata.hours == 100.0 and whole.text.replace("\n\n", "\n") == BUDGET


def test_an_abnormally_long_unit_is_split_repeating_the_header_and_marked() -> None:
    long = budget(content=BUDGET.replace("API (backend), Push (backend).", LONG))
    result = registry.build("structural").chunk(build_sources([long]))
    pieces = [c for c in result.chunks if c.metadata.component == "Backend"]
    assert len(pieces) > 1 and result.oversized == 1 and all(c.metadata.split for c in pieces)
    assert all(c.text.startswith("App de citas.") and c.token_count <= base.OVERSIZED_TOKENS + 5 for c in pieces)
    assert not any(c.metadata.split for c in result.chunks if c.metadata.component != "Backend")


def test_what_does_not_fit_the_model_fails_before_calling_it() -> None:
    huge = budget(content=BUDGET.replace("Desarrollo de una app.", LONG * 6))
    with pytest.raises(base.ChunkTooLarge):
        registry.build("whole").chunk(build_sources([huge]))
    with pytest.raises(base.ChunkTooLarge):
        FixedChunker(size=8).chunk(build_sources([budget()]))  # La cabecera no deja sitio.


@pytest.mark.parametrize(("limit", "fits"), [(0, True), (-1, False)])
def test_the_model_limit_is_inclusive(monkeypatch, limit, fits) -> None:
    exact = registry.build("whole").chunk(build_sources([budget()])).chunks[0].token_count
    monkeypatch.setattr(base, "MAX_INPUT_TOKENS", exact + limit)
    if fits:
        assert registry.build("whole").chunk(build_sources([budget()])).chunks
    else:
        with pytest.raises(base.ChunkTooLarge):
            registry.build("whole").chunk(build_sources([budget()]))


def test_hierarchical_children_point_to_a_parent_in_the_same_result() -> None:
    result = registry.build("hierarchical").chunk(build_sources([budget()]))
    parent, *children = result.chunks
    assert parent.metadata.level == "parent" and children
    assert all(c.metadata.level == "child" and c.metadata.parent_chunk_id == parent.chunk_id for c in children)


def test_a_sentence_is_embedded_and_its_window_is_returned() -> None:
    content = BUDGET.replace("Desarrollo de una app.", "Frase una. Frase dos. Frase tres. Frase cuatro.")
    result = SentenceWindowChunker(window=1).chunk(build_sources([budget(content=content)]))
    chunk = next(c for c in result.chunks if c.text.endswith("\n\nFrase dos."))
    assert chunk.payload.endswith("Frase una. Frase dos. Frase tres.") and chunk.body_tokens < base.ORPHAN_TOKENS


def test_meetings_go_in_windows_of_turns_that_know_their_documents() -> None:
    result = BlockWindowChunker(size=200, overlap=1).chunk(build_sources(long_meeting()))
    assert len(result.chunks) > 1 and all(c.token_count <= 210 for c in result.chunks)
    ids = [c.metadata.document_ids for c in result.chunks]
    assert all(a[-1] == b[0] for a, b in zip(ids, ids[1:], strict=False))  # Un turno de solape.
    assert all(len(i) == c.text.count("Intervención") for i, c in zip(ids, result.chunks, strict=True))
    (only,) = BlockWindowChunker().chunk(build_sources([turn(1, "Hola."), turn(2, "Adiós.")])).chunks
    assert len(only.metadata.document_ids) == 2
    long_turn = BlockWindowChunker(size=200).chunk(build_sources([turn(1, LONG), turn(2, "Corto.")]))
    assert long_turn.oversized == 1 and any(c.metadata.split for c in long_turn.chunks) and not long_turn.chunks[-1].metadata.split


def test_a_group_is_as_protected_as_its_most_protected_part() -> None:
    safe, raw = sections()
    raw.metadata.pseudonymized, raw.metadata.access_level = False, "confidential"
    raw.metadata.contains_pii = True
    for order in ([safe, raw], [raw, safe]):
        (source,) = build_sources(order)
        (chunk, *_) = registry.build("structural").chunk([source]).chunks
        assert not source.exportable and chunk.metadata.access_level == "confidential" and not chunk.metadata.exportable
    public = sections()
    for d, contains in zip(public, (True, False), strict=True):
        d.metadata.contains_pii = d.metadata.pseudonymized = contains  # Uno tratado y otro que no lo necesita.
    assert build_sources(public)[0].exportable


def test_a_meeting_only_inherits_what_every_turn_says() -> None:
    """Cabecera y filtros no dependen del primer turno, así que ``document_ids`` es lo que cubre el trozo."""
    one, two = turn(1, "Hola."), turn(2, "Adiós.")
    assert build_sources([one, two])[0].metadata.sector == "salud"
    two.metadata.sector = "banca"
    (source,) = build_sources([one, two])
    two.metadata.authority = "draft" if one.metadata.authority != "draft" else "signed"
    (mixed,) = build_sources([one, two])
    assert BlockWindowChunker().chunk([mixed]).chunks[0].metadata.authority == "n/a"
    assert source.metadata.sector is None and "salud" not in source.header and "turn" not in source.metadata.extra


def test_a_piece_knows_exactly_which_documents_it_covers() -> None:
    """Con textos repetidos, buscar el trozo en el cuerpo lo atribuiría a otro documento: el olvido se quedaría corto."""
    same = [turn(i, "Exactamente lo mismo en cada turno de la reunión, palabra por palabra.") for i in range(1, 31)]
    for chunker in (FixedChunker(size=80, step=80), RecursiveChunker(size=80, overlap=0)):
        result = chunker.chunk(build_sources(same))
        seen = [i for c in result.chunks for i in c.metadata.document_ids]
        assert set(seen) == {d.id for d in same} and seen == sorted(seen)


def test_the_key_separates_configurations_and_the_fingerprint_follows_the_text() -> None:
    chunkers = [
        registry.build("fixed"), FixedChunker(size=256), FixedChunker(size=256, step=256),
        registry.build("fixed", RenderOptions(header=False)), registry.build("fixed", RenderOptions(figures=True)),
    ]
    with pytest.raises(ValueError, match="render"):
        registry.build("whole", RenderOptions(figures=True)).chunk(build_sources([budget()]))
    assert len({c.key for c in chunkers}) == len(chunkers)
    one, two = (registry.build("whole").chunk(build_sources([budget(content=t)])).chunks[0] for t in (BUDGET, BUDGET.replace("idioma", "país")))
    assert one.fingerprint != two.fingerprint and one.chunk_id == two.chunk_id
    other = registry.build("recursive").chunk(build_sources([budget()])).chunks[0]
    assert other.text == one.text and other.fingerprint != one.fingerprint


def test_without_header_the_text_is_only_the_body() -> None:
    options = RenderOptions(header=False)
    result = registry.build("structural", options).chunk(build_sources([budget()], options))
    assert [c.text for c in result.chunks][1] == "Fase Diseño: Prototipo (ux_ui)." and all(c.token_count == c.body_tokens for c in result.chunks)


# ----------------------------------------------------------------------------- contrato, registro y estadísticos


def test_results_reject_repeated_ids_and_orphan_parents() -> None:
    (chunk,) = registry.build("whole").chunk(build_sources([budget()])).chunks
    with pytest.raises(ValidationError, match="repetidos"):
        ChunkingResult(strategy="x", documents=1, chunks=[chunk, chunk])
    lost = chunk.model_copy(update={"metadata": chunk.metadata.model_copy(update={"parent_chunk_id": "nadie"})})
    with pytest.raises(ValidationError, match="parent_chunk_id"):
        ChunkingResult(strategy="x", documents=1, chunks=[lost])
    with pytest.raises(ValidationError):
        ChunkMetadata(**{**chunk.metadata.model_dump(), "client": "Acme"})


def test_the_registry_covers_every_kind_and_never_offers_paid_strategies_by_default(monkeypatch) -> None:
    assert set(registry.STRATEGY_BY_KIND) == {"budget", "meeting", "sections", "pages"}
    assert {name for names in registry.STRATEGY_BY_KIND.values() for name in names} <= set(registry.STRATEGIES)
    assert all(not registry.STRATEGIES[name].paid for name in registry.free_strategies())
    class Paid(registry.WholeChunker):
        name, paid = "de_pago", True

    monkeypatch.setitem(registry.STRATEGIES, Paid.name, Paid)
    assert Paid.name not in registry.free_strategies() and registry.build(Paid.name).paid
    with pytest.raises(registry.UnknownStrategy, match="whole"):
        registry.build("mágica")


def test_stats_count_orphans_by_the_body_and_distinct_texts() -> None:
    docs = [d for n in (1, 2) for d in [budget(f"s:{n}:signed", source_id=f"ref-00000000000{n}")]]
    stats = chunking_stats(registry.build("structural").chunk(build_sources(docs)))
    assert (stats.documents, stats.chunks, stats.distinct_texts, stats.distinct_bodies) == (2, 10, 5, 5)
    assert stats.orphans == 8 and stats.minimum >= base.ORPHAN_TOKENS  # La cabecera no los rescata.
    assert (percentile([], 50), percentile([1, 2, 3, 4], 50), percentile([5], 95)) == (0.0, 2.5, 5)


def test_the_cli_prints_a_table_without_network_and_rejects_unknown_names(tmp_path, capsys) -> None:
    (tmp_path / "s.jsonl").write_text("\n".join(d.model_dump_json() for d in corpus()) + "\n", encoding="utf-8")
    assert compare_chunkers.main(["--source", "s", "--documents", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert all(f"| {name}-v{registry.STRATEGIES[name].version}" in out for name in registry.free_strategies())
    assert compare_chunkers.main(["--source", "s", "--documents", str(tmp_path), "--strategies", "nada"]) == 1
    (tmp_path / "largo.jsonl").write_text(budget(content=BUDGET + LONG * 6).model_dump_json() + "\n", encoding="utf-8")
    assert compare_chunkers.main(["--source", "largo", "--documents", str(tmp_path), "--strategies", "whole"]) == 1  # Ninguna fila no es un éxito.
    assert compare_chunkers.main(["--source", "otra", "--documents", str(tmp_path)]) == 1


def test_embedding_tokens_are_not_the_generator_tokens() -> None:
    from app.tokens import count_tokens as generator_tokens

    text = " ".join(["Seudonimización", "ñandú", "expedientes", "ciberresiliencia"] * 5)
    assert tokens.count_tokens(text) != generator_tokens(text)
    assert tokens.count_tokens("") == 0 and tokens.count_tokens("<|endoftext|>") > 1
