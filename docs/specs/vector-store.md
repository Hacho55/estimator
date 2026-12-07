# Almacén vectorial

Plan: [`plan-session-8.md`](../plan-session-8.md). ADR 0010. Ingesta: `app/services/vector_index.py` (recibe el almacén como
`Protocol`), repositorio en `app/persistence/vector_store.py`, corpus en `app/ingestion/corpus.py` y ruta en
`app/routers/vector_search.py` (`POST /embeddings/ingest`, sin versión). Búsqueda: `POST /search` (`app/services/vector_search.py`). El olvido se añade en F4.

| Cuando… | Entonces… | Test |
|---|---|---|
| se ingiere un documento del corpus | 200 con `document_id`, `chunks_created` (proyecto + fases), `embedding_dimension` 1536 y `ingestion_time_ms`, en un solo lote de embedding | `tests/test_vector_ingest.py::test_ingest_returns_the_four_keys_and_both_chunk_types` |
| el `source_path` ya está | 409 literal con su `document_id`, sin llamar al modelo | `tests/test_vector_ingest.py::test_a_repeated_source_path_is_a_literal_409_without_calling_the_model` |
| llegan dos ingestas iguales a la vez | una responde y la otra recibe el 409 con el mismo `document_id` | `tests/test_vector_ingest_postgres.py::test_two_equal_ingests_at_once_return_the_same_document_id` |
| otra ingesta gana el `source_path` en el insert | se deshace el intento y se devuelve el id ganador | `tests/test_vector_ingest.py::test_losing_the_insert_race_reports_the_winner_id` |
| el `UNIQUE` salta dentro de la transacción | el insert devuelve `None` y la transacción sigue usable | `tests/test_vector_ingest_postgres.py::test_insert_document_returns_none_on_a_repeated_source_path_and_the_transaction_stays_usable` |
| el embedder falla | rollback: no queda `document` ni `chunks` | `tests/test_vector_ingest.py::test_a_failing_embedder_leaves_nothing_behind` |
| el embedder falla contra Postgres | no queda ninguna fila en `documents` | `tests/test_vector_ingest_postgres.py::test_a_failing_embedder_leaves_no_document` |
| `content` no está en el corpus, no coincide, o su id no es el `source_path` | 422 `not_in_corpus`, sin llamar al modelo | `tests/test_vector_ingest.py::test_content_outside_the_corpus_or_different_is_422_without_the_model` |
| ya hay chunks con otra huella | 409 `index_identity_mismatch` y no se guarda nada | `tests/test_vector_ingest.py::test_another_stored_fingerprint_is_409_index_identity_mismatch` |
| llegan dos primeras ingestas con huellas distintas | solo una entra y en la tabla queda una sola huella | `tests/test_vector_ingest_postgres.py::test_two_first_ingests_with_different_fingerprints_let_only_one_in` |
| se guardan los chunks | llevan la huella en `metadata->'index'` y vectores de 1536 | `tests/test_vector_ingest_postgres.py::test_stored_chunks_carry_the_fingerprint_and_1536_dimensions` |
| falta el token de servicio | 401, sin leer el corpus ni llamar al modelo | `tests/test_vector_ingest.py::test_without_a_service_token_it_is_401_and_the_corpus_is_not_read` |
| no hay token de servicio configurado | 503, sin leer el corpus ni llamar al modelo | `tests/test_vector_ingest.py::test_without_a_configured_token_it_is_503_and_the_corpus_is_not_read` |
| `document_type` no es `historical_budget` | 422 de validación | `tests/test_vector_ingest.py::test_another_document_type_is_a_validation_error` |
| se consulta el contrato | ruta `POST /embeddings/ingest` sin versión, `operation_id` `ingest_embeddings` | `tests/test_vector_ingest.py::test_the_route_is_unversioned_with_its_operation_id` |

| se reenvía un `source_path` ya ingerido con el `content` de otro documento; con el canónico | 422 `not_in_corpus`; 409 literal | `tests/test_vector_ingest.py::test_an_ingested_path_with_another_content_is_422_and_the_canonical_one_is_409` |
| hay un duplicado y no hay clave del modelo; o un documento nuevo sin clave | 409 sin necesitar la clave; 503 `embedding_unavailable` solo al embeber | `tests/test_vector_ingest.py::test_a_duplicate_does_not_need_the_model_key_but_a_new_document_does` |
| algún chunk guardado no lleva huella | 409 `index_identity_mismatch`, sin llamar al modelo | `tests/test_vector_ingest.py::test_a_chunk_without_a_fingerprint_is_an_invalid_index` |
| la tabla tiene un chunk sin huella | `index_fingerprints` lo devuelve como `None` (estado inválido) | `tests/test_vector_ingest_postgres.py::test_an_index_without_a_fingerprint_is_reported_as_invalid` |
| `source_path` no cumple `^historical_budgets:[A-Za-z0-9._:-]+$` (NUL, rutas, >512) | 422 de validación antes de tocar el corpus o Postgres | `tests/test_vector_ingest.py::test_a_source_path_outside_the_pattern_is_a_validation_error` |
| se lee la especificación OpenAPI | el 409 documenta el duplicado literal y los errores `index_identity_mismatch` e `ingest_conflict` | `tests/test_vector_ingest.py::test_openapi_documents_both_409_shapes` |
| se ingiere un presupuesto | un chunk `project` y uno `budget_component` por fase y por bloque de contexto, con su `component` | `tests/test_vector_ingest.py::test_one_project_chunk_and_one_component_chunk_per_phase` |
| falla un `INSERT` por otra causa que el `source_path` repetido | el error se propaga, no se confunde con perder la carrera | `tests/test_vector_ingest_postgres.py::test_another_integrity_error_is_not_swallowed_as_a_lost_race` |
| hay una ingesta embebiendo | el bloqueo compartido del corpus está tomado (el olvido no entra) y se suelta al terminar | `tests/test_vector_ingest_postgres.py::test_the_shared_corpus_lock_is_held_while_embedding_and_released_after` |
| no hay clave del modelo ni `.env` | `DatabaseSettings` carga solo con la BBDD (Alembic y `ai_service` arrancan) | `tests/test_vector_store_schema.py::test_database_settings_load_without_the_model_key` |
| se busca | los k más cercanos por `<=>`, ordenados por distancia creciente, con las claves exactas | `tests/test_vector_search.py::test_exact_keys_and_ascending_distance` |
| se busca con vectores conocidos | el orden es el esperado y la distancia coincide con el coseno calculado a mano | `tests/test_vector_search_postgres.py::test_results_come_in_distance_order_and_match_the_hand_computed_cosine` |
| falta `k` | vale 5; un chunk sin vector no aparece | `tests/test_vector_search.py::test_k_defaults_to_five_and_a_vector_less_chunk_never_appears` |
| hay un chunk sin vector o `k` mayor que los chunks | el nulo no aparece y salen todos los demás | `tests/test_vector_search_postgres.py::test_a_null_embedding_never_appears_and_a_large_k_returns_everything` |
| `k` fuera de 1–50, consulta vacía, en blanco o de más de 2000 caracteres | 422 de validación, sin tocar el almacén ni el modelo | `tests/test_vector_search.py::test_invalid_requests_are_422` |
| Presidio no está disponible y hay vectores | 503 `pii_unavailable`; no se envía nada al proveedor | `tests/test_vector_search.py::test_a_degraded_detector_blocks_the_search_and_nothing_is_sent` |
| Presidio falla al analizar la consulta | 503 `pii_unavailable`; no se envía nada | `tests/test_vector_search.py::test_a_degraded_detector_that_fails_while_analysing_blocks_the_search` |
| Presidio no está disponible y no hay vectores | 200 vacío | `tests/test_vector_search.py::test_a_degraded_detector_does_not_matter_if_the_store_is_empty` |
| la consulta lleva un nombre de persona | el proveedor no lo recibe | `tests/test_vector_search.py::test_a_person_name_never_reaches_the_provider` |
| el almacén está vacío y la clave está vacía | 200 sin resultados y sin llamar al modelo | `tests/test_vector_search.py::test_an_empty_store_is_an_empty_200_without_the_model_even_without_a_key` |
| el almacén está vacío (Postgres) | 200 sin resultados sin llamar al modelo | `tests/test_vector_search_postgres.py::test_an_empty_store_never_reaches_the_model` |
| la huella guardada no es la configurada | 409 `index_identity_mismatch`, sin pagar el embedding | `tests/test_vector_search.py::test_another_fingerprint_is_409_without_paying_the_embedding` |
| hay chunks y no hay clave del modelo | 503 `embedding_unavailable` | `tests/test_vector_search.py::test_data_and_no_model_key_is_503` |
| la huella cambia mientras se embebe la consulta | 409 `index_identity_mismatch`, no distancias incompatibles | `tests/test_vector_search_postgres.py::test_a_fingerprint_that_changes_while_the_query_is_embedded_gives_409_not_distances` |
| `AUTH_MODE=jwt` y no hay token | 401, sin tocar el almacén ni el modelo | `tests/test_vector_search.py::test_jwt_mode_without_a_token_is_401_and_the_store_is_untouched` |
| la consulta lleva email o teléfono | se embebe tachada (`redact_pii`) y `query` devuelve lo enviado | `tests/test_vector_search.py::test_the_query_is_embedded_without_its_personal_data_but_echoed_as_sent` |
| `ESTIMATOR_BASE_URL` es `http://` remoto | `query_examples.py` aborta antes de conectar; solo `https://` o http a `localhost`, `127.0.0.1`, `::1`, `ai_service` | `tests/test_query_examples.py::test_a_remote_plain_http_base_url_is_rejected_before_connecting` |
| falla una petición del script | el diagnóstico imprime estado y códigos `error` conocidos, nunca `detail` | `tests/test_query_examples.py::test_the_diagnosis_prints_only_the_status_and_known_codes` |
| una `DATABASE_URL` no se puede parsear | `ValueError` fijo sin la URL ni su contraseña | `tests/test_vector_store_schema.py::test_a_rejected_url_does_not_leak_its_password` |
| se crean los motores SQLAlchemy | `hide_parameters` activo: los errores no llevan valores | `tests/test_vector_store_schema.py::test_database_engines_hide_sql_parameters` |
| se consulta el contrato | ruta `POST /search` sin versión, `operation_id` `search_chunks` | `tests/test_vector_search.py::test_the_route_is_unversioned_with_its_operation_id` |
| se compila la consulta de ranking | el único filtro es `embedding IS NOT NULL`; ordena por `embedding::halfvec(1536) <=> …`, la misma expresión que el índice | `tests/test_vector_search.py::test_the_ranking_query_only_excludes_null_vectors_and_orders_by_cosine_distance` |
| se migra la base (0005) | índice `chunks_embedding_halfvec_idx`: HNSW, `halfvec_cosine_ops`, `m=16`, `ef_construction=200` (ADR 0013) | `tests/test_vector_store_postgres.py::test_the_hnsw_index_is_halfvec_cosine_with_the_measured_parameters` |
| se desactiva el sequential scan | el plan de la consulta de ranking es `Index Scan using chunks_embedding_halfvec_idx` | `tests/test_vector_store_postgres.py::test_the_ranking_query_uses_the_index_when_the_sequential_scan_is_off` |
| se busca | `hnsw.ef_search` vale `HNSW_EF_SEARCH` dentro de la transacción de la búsqueda y el default fuera | `tests/test_vector_search_postgres.py::test_ef_search_is_the_setting_inside_the_search_transaction_and_only_there` |
| se cambia `HNSW_EF_SEARCH` o los parámetros del índice sin volver a medir | fallan los tests: deben ser los de la corrida registrada (`experiments/pgvector/20261206T175351Z/`) | `tests/test_pgvector_decision.py::test_the_configured_ef_search_is_the_one_the_recorded_run_recommends` |
| un olvido real borra filas del índice | `VACUUM (ANALYZE)` de `chunks` y `documents` una vez, tras soltar el bloqueo | `tests/test_vector_forget.py::test_a_real_forget_vacuums_the_vector_tables_once_after_releasing_the_lock` |
| `k` no es un entero estricto (`true`, `"5"`, `5.0`) | 422; 1 y 50 se aceptan | `tests/test_vector_search.py::test_k_is_strict_and_its_bounds_are_accepted` |
| el modelo responde con otra identidad de la misma dimensión | 409 `index_identity_mismatch` y no se calcula ninguna distancia | `tests/test_vector_search.py::test_a_batch_with_another_identity_of_the_same_dimension_is_409_and_nothing_is_ranked` |
| se borra todo mientras se embebe la consulta | 200 sin resultados, no 409 | `tests/test_vector_search.py::test_everything_deleted_while_embedding_is_an_empty_200_not_a_409` |
| se busca con `k` menor que los chunks | salen exactamente los `k` primeros (`LIMIT` real) | `tests/test_vector_search_postgres.py::test_results_come_in_distance_order_and_match_the_hand_computed_cosine` |
| se abre la instantánea de búsqueda | `SHOW transaction_isolation` da `repeatable read` | `tests/test_vector_search_postgres.py::test_the_ranking_runs_in_a_repeatable_read_snapshot` |
| se lee la especificación OpenAPI | `/search` y `/embeddings/ingest` declaran 401, 422 y 503 con `ErrorResponse` | `tests/test_vector_ingest.py::test_openapi_documents_the_error_responses_of_both_routes` |
| se olvida un sujeto | se borran los `documents` de sus originales y, en cascada, sus `chunks`; no se tocan los de otros; el informe los cuenta; repetirlo no cambia nada | `tests/test_vector_forget_postgres.py::test_forget_vector_sources_deletes_only_those_documents_and_is_idempotent` |
| se olvida de punta a punta contra Postgres con un JSONL real | desaparecen `documents`, `chunks` y el documento del JSONL, y una ingesta posterior da `not_in_corpus` | `tests/test_vector_forget_postgres.py::test_forgetting_a_subject_removes_their_vectors_and_the_real_jsonl_end_to_end` |
| se pide un olvido durante una ingesta | el bloqueo exclusivo espera al compartido de la ingesta y entra en cuanto termina | `tests/test_vector_forget_postgres.py::test_the_exclusive_lock_waits_for_an_ingest_in_flight` |
| se ejecuta un olvido real | bloqueo exclusivo primero, luego borrado SQL, purga del JSONL y, al final, correspondencias | `tests/test_vector_forget.py::test_a_real_forget_takes_the_lock_first_then_deletes_vectors_then_documents_then_mappings` |
| se ejecuta con `--dry-run` | cuenta los vectores a borrar sin bloquear ni borrar | `tests/test_vector_forget.py::test_dry_run_counts_vectors_but_neither_locks_nor_deletes` |
| se ejecuta con `--no-documents` | también borra los vectores, bajo el bloqueo | `tests/test_vector_forget.py::test_no_documents_also_deletes_vectors_under_the_lock` |
| el olvido cae entre el borrado SQL y el del JSONL | repetir el comando termina el trabajo: vectores a 0, JSONL purgado, correspondencias borradas | `tests/test_vector_forget.py::test_a_crash_between_the_sql_delete_and_the_jsonl_purge_is_finished_by_repeating` |
| el olvido falla tras borrar el SQL y antes de purgar el JSONL | la ingesta de ese original da 409 `forget_pending` hasta repetirlo, aunque otro olvido del mismo original termine | `tests/test_vector_forget_postgres.py::test_after_a_forget_that_fails_half_way_the_original_cannot_come_back_until_it_is_repeated` |
| hay un olvido pendiente del original | 409 `forget_pending`, sin llamar al modelo | `tests/test_vector_ingest.py::test_an_original_with_a_pending_forget_is_not_reindexed` |
| se repite un documento cuyo job ya no consta | el 409 literal de duplicado, no `corpus_not_registered` | `tests/test_vector_ingest.py::test_a_duplicate_is_the_literal_409_even_if_its_job_is_gone` |
| se previsualiza un olvido | no queda marca de pendiente ni se borra nada | `tests/test_vector_forget_postgres.py::test_a_preview_leaves_no_pending_mark` |
| el corpus no se generó contra esta base | 409 `corpus_not_registered`, sin llamar al modelo | `tests/test_vector_ingest.py::test_a_corpus_generated_against_another_database_is_rejected` |
| el registro no cae en un job completado del histórico de esta base (sin job, fallido, otra fuente u otra publicación) | 409 `corpus_not_registered` y no se guarda nada | `tests/test_vector_ingest_postgres.py::test_a_record_not_produced_by_this_database_is_rejected_before_the_model` |
| se guardan los chunks | cada uno conserva el vector de su texto | `tests/test_vector_ingest_postgres.py::test_each_chunk_keeps_the_vector_of_its_own_text` |
| se olvida con `--no-documents` y el JSONL conserva el documento | límite aceptado: se borran vectores y correspondencias, pero una ingesta posterior vuelve a indexar ese original | `tests/test_vector_forget_postgres.py::test_no_documents_leaves_the_corpus_so_a_later_ingest_can_reindex_the_original` |
| se libera el bloqueo exclusivo (al salir o tras una excepción) | otro engine lo obtiene; el bloqueo va en una conexión fuera del pool | `tests/test_vector_forget_postgres.py::test_the_exclusive_lock_waits_for_an_ingest_in_flight` |
| falla el barrido de cachés tras el borrado SQL | el SQL queda borrado, las correspondencias siguen y repetir termina | `tests/test_vector_forget.py::test_a_failing_cache_sweep_leaves_the_sql_deleted_and_the_mappings_to_retry` |
| el olvido barre las cachés | el primer barrido es posterior al borrado SQL | `tests/test_vector_forget.py::test_the_first_cache_sweep_happens_after_the_sql_delete` |
| falla el token de servicio | 401 `{"error": "unauthorized"}`; 503 `{"error": "ingestion_disabled"}`; ambos como `ServiceTokenErrorResponse` en OpenAPI | `tests/test_vector_ingest.py::test_the_service_token_errors_have_the_real_bodies_and_are_in_openapi` |
| el 409 es el literal de duplicado | `query_examples.py` lo cuenta como ya ingerido y sigue | `tests/test_query_examples.py::test_ingest_skips_the_literal_409_and_counts_new_and_existing` |
| el 409 es otro (`index_identity_mismatch`) o el 409 literal trae `document_id` no entero | aborta con estado y `error`/`detail`, sin el contenido del documento | `tests/test_query_examples.py::test_another_409_aborts_with_a_diagnosis_and_without_the_content` |
| el 409 no cumple el literal exacto | no se trata como duplicado | `tests/test_query_examples.py::test_a_409_with_a_different_detail_is_not_a_duplicate` |
| la ingesta devuelve 422 | `query_examples.py` aborta con salida distinta de 0 | `tests/test_query_examples.py::test_a_422_aborts` |
| falta `INGESTION_SERVICE_TOKEN` (< 32 caracteres) | `query_examples.py` aborta antes de llamar al API | `tests/test_query_examples.py::test_without_an_ingestion_token_it_aborts_before_calling` |
| un original tiene varias versiones | `query_examples.py` ingiere una por `source_id`, la de mayor autoridad | `tests/test_query_examples.py::test_it_picks_one_document_per_source_with_the_highest_authority` |
| se formatea una consulta | cabecera con ángulo y `search_time_ms`; por resultado `chunk_id`, distancia a 4 decimales, `chunk_type` y ≤ 120 caracteres en una línea | `tests/test_query_examples.py::test_the_format_has_id_distance_type_and_a_short_single_line` |
| se ejecuta el ejercicio completo sin servidor | ingiere, lanza las 10 consultas y escribe `--output` | `tests/test_query_examples.py::test_the_full_flow_runs_in_process_and_writes_the_output` |
| no hay servidor accesible | usa la app en el mismo proceso (`ASGITransport`); con `ESTIMATOR_BASE_URL` caído, error | `tests/test_query_examples.py::test_without_a_reachable_server_it_uses_the_in_process_app` |
| se ejecuta `query_examples.py` de la raíz | delega en `scripts/query_examples.py` | `tests/test_query_examples.py::test_the_root_wrapper_runs_the_script` |
