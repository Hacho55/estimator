# Troceado

Código en `app/rag/chunking/` (puro; las estrategias con modelo lo reciben inyectado de
`app/services/chunking_model.py`); contratos en `app/schemas/chunking.py`; estadísticos en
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
| se segmenta por temas | el corte cae donde cambia el tema, sea cual sea la escala del modelo | `tests/test_model_chunking.py::test_the_cut_falls_where_the_topic_changes_whatever_the_scale` |
| un segmento es corto o largo | el corto no se separa; el largo siempre se parte | `tests/test_model_chunking.py::test_short_segments_are_not_cut_and_long_ones_always_are` |
| hay una respuesta corta en medio de un tema | las ventanas no la toman por un cambio | `tests/test_model_chunking.py::test_windows_ignore_a_short_reply_in_the_middle_of_a_topic` |
| se usa `topic` o `topic_tiling` | un chunk por tema, con cabecera y sus turnos, sin huecos | `tests/test_model_chunking.py::test_topics_become_chunks_with_header_and_their_turns` |
| se usa la semántica | corta entre frases y no pierde nada | `tests/test_model_chunking.py::test_semantic_cuts_between_sentences_and_loses_nothing` |
| se usa la proposicional | se embebe la afirmación y se devuelve la unidad | `tests/test_model_chunking.py::test_propositions_are_embedded_and_the_unit_is_returned` |
| se usa la contextual | el contexto va delante y no se devuelve | `tests/test_model_chunking.py::test_context_goes_before_the_unit_and_is_not_returned` |
| falla una llamada | la unidad se conserva, se cuenta como degradada y el coste queda desconocido | `tests/test_model_chunking.py::test_a_failed_call_keeps_the_unit_and_is_counted` |
| se lanza una estrategia de pago | hay tope de unidades y de dinero | `tests/test_model_chunking.py::test_spending_has_a_cap_in_units_and_in_money` |
| se construye una estrategia de pago sin su modelo, o se usa `chunk` | error claro; comparte cabecera, ids y contrato con las demás | `tests/test_model_chunking.py::test_paid_strategies_share_header_ids_and_contract` |
| se elige el modelo de troceado | es `CHUNKING_MODEL`, barato; nunca el principal por omisión | `tests/test_model_chunking.py::test_the_chunking_model_is_the_cheap_one_and_never_the_main_by_default` |
| el modelo responde mal | respuesta vacía y su coste cuenta | `tests/test_model_chunking.py::test_a_bad_or_failed_answer_is_empty_and_its_cost_still_counts` |
| el fragmento trae etiquetas o instrucciones | viaja como dato y no puede cerrar su bloque | `tests/test_model_chunking.py::test_the_text_travels_as_data_and_cannot_close_its_tag` |
| se llama al modelo para trabajo offline (embeddings, troceado) | no queda ninguna traza, aunque el SDK esté parcheado | `tests/test_model_chunking.py::test_offline_calls_leave_no_trace_even_with_the_patched_sdk` |
| se pide una estrategia de pago sobre las clases | `LocalOnly` (D-7.14) | `tests/test_model_chunking.py::test_no_paid_strategy_runs_on_the_classes` |
| se lee la muestra del curso | conserva los componentes, sin cliente y sin cifras salvo que se pidan | `tests/test_model_chunking.py::test_the_course_sample_keeps_components_and_takes_figures_only_if_asked` |
| un coste no se informa | no oculta lo ya conocido y el tope actúa | `tests/test_model_chunking.py::test_an_unreported_cost_does_not_hide_the_known_one` |
| fallan los embeddings al segmentar | se segmenta con palabras y se cuenta como degradado | `tests/test_model_chunking.py::test_embedding_failures_fall_back_to_words_and_are_counted` |
| un documento con datos personales no está seudonimizado, o es de terceros | ni el troceador ni el embedder lo envían (`NotExportable`) | `tests/test_model_chunking.py::test_nothing_that_cannot_leave_reaches_a_model` |
| cambia el modelo o el prompt | cambia la clave de la estrategia | `tests/test_model_chunking.py::test_the_key_names_the_model_and_the_prompt` |
| un documento es largo | no se manda entero y el chunk depende de lo que vio el modelo | `tests/test_model_chunking.py::test_a_long_document_is_not_sent_whole_and_the_chunk_depends_on_what_the_model_saw` |
| se trocea sin cabecera | el modelo tampoco la ve | `tests/test_model_chunking.py::test_without_header_the_model_does_not_see_it_either` |
| una unidad no cabe | se parte con su contexto y no revienta | `tests/test_model_chunking.py::test_units_that_do_not_fit_are_split_with_their_context` |
| una página o un turno no puede salir, o es más confidencial | el original entero hereda la protección más exigente | `tests/test_chunking.py::test_a_group_is_as_protected_as_its_most_protected_part` |
| los turnos de una reunión no coinciden en una etiqueta | la cabecera no la lleva: ningún chunk depende del primer turno | `tests/test_chunking.py::test_a_meeting_only_inherits_what_every_turn_says` |
| un bloque no cabe en una pregunta | se pregunta por trozos y su cola también se indexa | `tests/test_model_chunking.py::test_a_long_unit_is_asked_whole_and_its_tail_is_indexed` |
| el contexto generado no deja sitio al texto | se descarta y cuenta como degradado | `tests/test_model_chunking.py::test_a_context_that_leaves_no_room_is_dropped_and_counted` |
| el vecino de un lado no cabe | se sigue por el otro | `tests/test_model_chunking.py::test_a_neighbour_that_does_not_fit_does_not_hide_the_other_side` |
| se alcanza el tope de dinero con llamadas en vuelo | no se lanzan más | `tests/test_model_chunking.py::test_the_money_cap_stops_new_calls_while_others_are_in_flight` |
