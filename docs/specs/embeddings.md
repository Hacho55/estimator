# Embeddings

Llamada: `llm_client.embed_many` (único acceso al modelo). Orquestación y caché: `app/rag/embedding/`, que recibe la
llamada inyectada. Similitud: `app/domain/similarity.py`. Contratos: `app/schemas/embedding.py`. La caché vive en
`data/ingestion/embeddings/` (fuera de git) y es dato derivado: entra en el olvido.

| Cuando… | Entonces… | Test |
|---|---|---|
| los vectores tienen norma 1 | coseno, producto escalar y euclídea ordenan igual | `tests/test_embeddings.py::test_the_three_metrics_agree_on_unit_vectors` |
| se comparan dimensiones distintas | error, nunca un número | `tests/test_embeddings.py::test_different_dimensions_are_an_error_never_a_number` |
| un vector es nulo o no finito | error | `tests/test_embeddings.py::test_null_or_not_finite_vectors_are_an_error` |
| se recorta un vector (Matryoshka) | se renormaliza | `tests/test_embeddings.py::test_truncating_renormalizes` |
| la caché semántica guarda un vector de otra dimensión | lo salta y lo registra | `tests/test_embeddings.py::test_the_semantic_cache_skips_and_logs_what_it_cannot_compare` |
| el proxy responde desordenado | los vectores vuelven en el orden de entrada | `tests/test_embeddings.py::test_vectors_come_back_in_input_order_even_if_the_proxy_shuffles_them` |
| hay muchos textos | lotes por número y por tokens; el coste se suma | `tests/test_embeddings.py::test_batches_by_count_and_by_tokens` |
| faltan vectores, se repiten, cambian de dimensión o no están normalizados | `invalid_embeddings`, nunca un vector desplazado | `tests/test_embeddings.py::test_a_wrong_answer_is_an_error_and_never_a_shifted_vector` |
| la dimensión no es la configurada | se rechaza; con `dimensions` se pide otra | `tests/test_embeddings.py::test_another_dimension_than_configured_is_rejected` |
| un texto está vacío o no cabe | falla antes de pagar ningún lote | `tests/test_embeddings.py::test_texts_that_do_not_fit_fail_before_paying` |
| el proxy no informa el coste | es `None`: no se inventa | `tests/test_embeddings.py::test_an_unknown_cost_is_not_invented` |
| el proveedor falla | el error no repite el texto y solo reintenta el SDK | `tests/test_embeddings.py::test_provider_errors_do_not_repeat_the_text_and_are_not_retried_here` |
| hay textos repetidos o ya calculados | se embeben una vez; la segunda pasada es gratis | `tests/test_embeddings.py::test_repeated_texts_are_embedded_once_and_the_second_run_is_free` |
| cambia el modelo o la dimensión | la caché no reutiliza el vector | `tests/test_embeddings.py::test_another_model_or_dimension_never_reuses_a_vector` |
| llegan vectores de otra identidad | ni se devuelven ni se guardan | `tests/test_embeddings.py::test_vectors_of_another_identity_are_neither_returned_nor_stored` |
| se guarda en la caché | no contiene texto y se puede podar lo que nadie usa | `tests/test_embeddings.py::test_the_cache_stores_no_text_and_prunes_what_nobody_uses` |
| se olvida un original | se borran sus vectores, aunque otro los comparta, sin restos en el fichero | `tests/test_embeddings.py::test_forgetting_an_original_deletes_its_vectors_even_if_shared` |
| se ejecuta el derecho al olvido | alcanza a los vectores, también con `--no-documents`; el dry-run los cuenta | `tests/test_embeddings.py::test_the_right_to_be_forgotten_reaches_the_vectors` |
| un vector está vacío o no es finito | error en las tres métricas | `tests/test_embeddings.py::test_empty_or_not_finite_vectors_are_an_error_in_every_metric` |
| un lote llega mal | no se paga el siguiente | `tests/test_embeddings.py::test_a_bad_batch_stops_before_paying_the_next` |
| el proxy sirve lotes con modelos distintos | se rechaza | `tests/test_embeddings.py::test_batches_served_by_different_models_are_rejected` |
| dos originales comparten vector y uno desaparece | su olvido lo alcanza igual | `tests/test_embeddings.py::test_a_vector_remembers_its_owners_after_they_are_gone` |
| hay un olvido mientras se calculan los vectores | los tardíos no se guardan (`StaleCorpus`) | `tests/test_embeddings.py::test_a_forget_during_the_call_discards_the_late_vectors` |
| la llamada falla, o se hace una vista previa | no queda nada que olvidar y no se crea nada | `tests/test_embeddings.py::test_a_failed_call_leaves_nothing_to_forget_and_a_preview_creates_nothing` |
| un vector no mide lo que dice su identidad | no valida | `tests/test_embeddings.py::test_vectors_must_measure_what_their_identity_says` |
| se evalúa un modelo con las parejas | el margen es la cercana de su grupo menos la difícil o ajena; si no es positivo, se señala | `tests/test_embedding_sanity.py::test_margins_compare_each_group_with_its_own_near_pair` |
| las parejas son incoherentes | no validan | `tests/test_embedding_sanity.py::test_an_incoherent_pair_set_is_rejected` |
| se usan las parejas versionadas | hay español, inglés, cruce de idiomas y negativos difíciles del dominio | `tests/test_embedding_sanity.py::test_the_versioned_pairs_cover_both_languages_and_the_domain_with_hard_negatives` |
| se usa `compare.py` con dos textos | imprime la similitud | `tests/test_embedding_sanity.py::test_the_cli_compares_two_texts` |
| se regenera el informe | conserva el comentario a mano | `tests/test_embedding_sanity.py::test_the_report_keeps_the_handwritten_comment` |
| faltan argumentos o el modelo no se conoce | sale con error de uso | `tests/test_embedding_sanity.py::test_the_cli_rejects_incomplete_or_unknown_arguments` |
| no se pasan modelos a `--pairs` | se comprueba el configurado en el servicio | `tests/test_embedding_sanity.py::test_without_models_the_configured_one_is_checked` |
| una pareja ajena supera a la cercana | cuenta como fallo | `tests/test_embedding_sanity.py::test_far_negatives_also_count` |
| los componentes desbordan al comparar | error, nunca un NaN | `tests/test_embeddings.py::test_an_overflow_is_an_error_and_never_a_nan` |
| hay un olvido entre leer los documentos y embeberlos | no se envía nada (`StaleCorpus`): la revisión es la de antes de leer | `tests/test_embeddings.py::test_a_forget_between_reading_and_embedding_sends_nothing` |
| dos originales usan el mismo documento y texto | los dos son dueños; un vector sin dueño se rechaza | `tests/test_embeddings.py::test_two_originals_with_the_same_document_are_both_owners` |
| la caché es de la versión 1 | conserva lo que tiene dueño y borra el resto | `tests/test_embeddings.py::test_a_cache_from_the_first_version_keeps_its_owners_and_drops_the_rest` |
| un vector guardado está dañado, o la vista previa no puede leer | se recalcula; la vista previa falla en vez de decir cero | `tests/test_embeddings.py::test_a_damaged_vector_is_a_miss_and_a_locked_preview_is_not_a_zero` |
| alguien lee los documentos entre el borrado de vectores y el de documentos | sus vectores no se guardan: la revisión cambia antes y después | `tests/test_embeddings.py::test_what_was_read_in_the_middle_of_a_forget_is_not_stored` |
| se crea o abre la caché | solo la lee su dueño; un enlace lleva a la misma | `tests/test_embeddings.py::test_the_cache_is_private_and_a_link_does_not_hide_it` |
