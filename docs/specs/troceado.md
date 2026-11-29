# Troceado

Código en `app/rag/chunking/` (puro, sin red); contratos en `app/schemas/chunking.py`; estadísticos en
`app/rag/analysis/stats.py`. La entrada son los `Document` de la ingesta, ya limpios y seudonimizados.
Estrategia por tipo: `STRATEGY_BY_KIND` en `registry.py`. CLI: `scripts/compare_chunkers.py`.

| Cuando… | Entonces… | Test |
|---|---|---|
| se prepara un presupuesto | es cabecera más bloques (resumen, fases, riesgos, suposiciones) y no se pierde nada | `tests/test_chunking.py::test_a_budget_is_header_plus_blocks_and_nothing_is_lost` |
| hay varias autoridades del mismo presupuesto | solo se trocea la mayor | `tests/test_chunking.py::test_only_the_highest_authority_of_a_budget_is_chunked` |
| se prepara una reunión | son sus turnos en orden, por papel y sin nombres; la cabecera no lleva fecha ni personas | `tests/test_chunking.py::test_a_meeting_is_its_turns_in_order_by_role_and_without_names` |
| no se piden cifras | ni año ni horas entran en el texto; con `figures`, sí | `tests/test_chunking.py::test_figures_stay_out_of_the_text_unless_asked` |
| el parser no tiene tratamiento, o un original mezcla parsers | `UnknownDocumentKind`; el tipo lo da el pipeline, no quien llama | `tests/test_chunking.py::test_the_kind_comes_from_the_pipeline_and_an_unknown_one_fails` |
| se corta un texto sin solape | unir los trozos da el original, respetan el tamaño y no se parten caracteres | `tests/test_chunking.py::test_cuts_without_overlap_lose_nothing_and_respect_the_size` |
| se usan ventanas fijas con solape | avanzan y paran al cubrir el final, sin cola repetida | `tests/test_chunking.py::test_fixed_windows_overlap_and_stop_at_the_end` |
| se usa la recursiva | corta por el separador más fuerte y solapa fragmentos enteros | `tests/test_chunking.py::test_recursive_prefers_strong_separators_and_overlaps_whole_fragments` |
| corre cualquier estrategia | es determinista, comparte cabecera, cuenta tokens bien y ningún documento queda sin chunk | `tests/test_chunking.py::test_every_strategy_is_deterministic_traceable_and_shares_the_header` |
| se usa la estructural | un chunk por unidad con sus horas en metadatos | `tests/test_chunking.py::test_structural_gives_one_chunk_per_unit_with_its_own_hours` |
| una unidad pasa de 800 tokens | se parte repitiendo la cabecera y queda marcada | `tests/test_chunking.py::test_an_abnormally_long_unit_is_split_repeating_the_header_and_marked` |
| un chunk no cabe en la entrada del modelo, o la cabecera en el tamaño | `ChunkTooLarge` antes de llamar a la API | `tests/test_chunking.py::test_what_does_not_fit_the_model_fails_before_calling_it` |
| se usa la jerárquica | cada hijo apunta a un padre del mismo resultado | `tests/test_chunking.py::test_hierarchical_children_point_to_a_parent_in_the_same_result` |
| se usa la ventana de frases | se embebe la frase y se devuelve la ventana | `tests/test_chunking.py::test_a_sentence_is_embedded_and_its_window_is_returned` |
| se trocea una reunión larga | ventanas de turnos con solape que saben de qué documentos salen | `tests/test_chunking.py::test_meetings_go_in_windows_of_turns_that_know_their_documents` |
| los textos se repiten | cada trozo se atribuye a sus documentos exactos (auditar, olvidar) | `tests/test_chunking.py::test_a_piece_knows_exactly_which_documents_it_covers` |
| cambia la configuración o el texto | cambia la clave o la huella: dos índices no se mezclan | `tests/test_chunking.py::test_the_key_separates_configurations_and_the_fingerprint_follows_the_text` |
| un resultado trae ids repetidos, padres que no existen o un metadato desconocido | no valida | `tests/test_chunking.py::test_results_reject_repeated_ids_and_orphan_parents` |
| se piden estrategias sin nombrarlas | solo salen las gratuitas | `tests/test_chunking.py::test_the_registry_covers_every_kind_and_never_offers_paid_strategies_by_default` |
| se calculan estadísticos | el huérfano se mide por el cuerpo y se cuentan textos distintos | `tests/test_chunking.py::test_stats_count_orphans_by_the_body_and_distinct_texts` |
| se usa el CLI | imprime la tabla sin red | `tests/test_chunking.py::test_the_cli_prints_a_table_without_network_and_rejects_unknown_names` |
| el título de un presupuesto ocupa varias líneas | la cabecera llega hasta la línea de sector y tipo | `tests/test_chunking.py::test_a_title_of_several_lines_stays_in_the_header` |
| una sección solo tiene cifras | queda su etiqueta, no la cifra | `tests/test_chunking.py::test_a_section_with_only_figures_does_not_bring_them_back` |
| la cabecera toma el título de otro documento | el chunk también depende de él | `tests/test_chunking.py::test_every_chunk_depends_on_the_document_that_gives_its_title` |
| llega un lote mixto | cada documento va con las estrategias de su tipo | `tests/test_chunking.py::test_a_mixed_batch_is_routed_by_kind` |
| un chunk mide justo el límite del modelo | se acepta; uno más, no | `tests/test_chunking.py::test_the_model_limit_is_inclusive` |
