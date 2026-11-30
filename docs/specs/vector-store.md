# Almacén vectorial

Plan: [`plan-session-8.md`](../plan-session-8.md). ADR 0010. Ingesta: `app/services/vector_index.py` (recibe el almacén como
`Protocol`), repositorio en `app/persistence/vector_store.py`, corpus en `app/ingestion/corpus.py` y ruta en
`app/routers/vector_search.py` (`POST /embeddings/ingest`, sin versión). La búsqueda y el olvido se añaden en F3 y F4.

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
