# Estimación con histórico

ADR 0014. Ruta `POST /estimate/from-transcript` (`app/routers/rag_estimation.py`), orquestación en `app/services/rag_estimator.py`,
ficha en `app/services/query_reformulator.py`, búsqueda en `VectorSearcher.find_budgets`, contratos en `app/schemas/rag.py` y prompts en
`app/prompts/rag/v1/`. Tests: `tests/test_rag_estimation.py` y, con base de datos, `tests/test_vector_search_postgres.py`.

| Cuando… | Entonces… | Test |
|---|---|---|
| llega una transcripción con precedentes | 200 con la ficha, los presupuestos usados y una estimación con fuentes; costes y totales por código | `tests/test_rag_estimation.py::test_a_transcript_becomes_an_estimate_with_sources_and_computed_totals` |
| la transcripción o un presupuesto traen datos personales | se tachan antes de cada llamada al modelo | `tests/test_rag_estimation.py::test_personal_data_never_reaches_the_model` |
| se monta el contexto | cada fuente va delimitada, con sus horas por fase, y su texto no puede cerrar el bloque | `tests/test_rag_estimation.py::test_the_context_carries_the_phase_hours_and_a_source_cannot_close_its_block` |
| nada queda dentro del umbral | `confidence: insufficient`, sin tareas ni totales y sin llamar al generador | `tests/test_rag_estimation.py::test_nothing_within_the_threshold_is_insufficient_without_calling_the_generator` |
| el modelo cita una fuente que no se le dio | una corrección con el motivo | `tests/test_rag_estimation.py::test_an_invented_source_gets_one_correction` |
| la cita inventada sigue tras la corrección | se quita, la confianza baja a `low` y hay aviso | `tests/test_rag_estimation.py::test_an_invented_source_that_survives_is_removed_and_lowers_the_confidence` |
| ninguna tarea cita una fuente | una corrección; si persiste, `insufficient` sin cifras | `tests/test_rag_estimation.py::test_an_estimate_whose_tasks_cite_nothing_is_corrected_once_and_then_has_no_figures` |
| la respuesta llega cortada | 502 `llm_output_truncated`, aunque el JSON valga | `tests/test_rag_estimation.py::test_a_cut_answer_is_an_error_even_if_its_json_is_valid` |
| la reunión no dice qué construir | `insufficient` sin buscar | `tests/test_rag_estimation.py::test_a_meeting_that_does_not_say_what_to_build_is_insufficient_without_searching` |
| con `AUTH_MODE=jwt` falta el token | 401 antes de cualquier llamada de pago | `tests/test_rag_estimation.py::test_with_jwt_a_request_without_a_token_is_401_before_anything_is_paid` |
| el modelo dice que las fuentes no bastan | se respeta: `insufficient` con su explicación | `tests/test_rag_estimation.py::test_the_model_can_declare_the_context_insufficient` |
| el borrador sigue sin valer tras la corrección (JSON roto, sin tareas, rol u horas imposibles) | 502 `invalid_llm_output` | `tests/test_rag_estimation.py::test_an_invalid_draft_after_the_correction_is_502` |
| la ficha llega con las tildes rotas | se repite una vez y su coste cuenta | `tests/test_rag_estimation.py::test_a_brief_with_broken_accents_is_repeated_once_and_its_cost_counts` |
| lo roto es una etiqueta, como el sector | se repite; no se busca sin su filtro | `tests/test_rag_estimation.py::test_a_broken_label_is_repeated_instead_of_searching_without_its_filter` |
| el borrador llega con las tildes rotas | recibe la corrección | `tests/test_rag_estimation.py::test_a_draft_with_broken_accents_gets_the_correction` |
| la ficha sigue sin ser válida | 502 sin buscar ni repetir la transcripción en el error | `tests/test_rag_estimation.py::test_an_invalid_brief_is_502_and_nothing_is_searched` |
| Presidio no está disponible | 503 `pii_unavailable`; no se envía nada | `tests/test_rag_estimation.py::test_without_the_name_detector_nothing_is_sent` |
| el proxy no informa de un coste | `cost_usd` es `null`, no 0 | `tests/test_rag_estimation.py::test_an_unknown_cost_is_null_not_zero` |
| la transcripción tiene menos de 100 caracteres | 422 sin llamar al modelo | `tests/test_rag_estimation.py::test_a_short_transcript_is_422` |
| el sector de la ficha no está en el vocabulario | vale como desconocido: no filtra | `tests/test_rag_estimation.py::test_a_label_outside_the_vocabulary_is_unknown_not_an_error` |
| el contexto no cabe | se quitan presupuestos enteros, los menos parecidos; el primero entra siempre | `tests/test_rag_estimation.py::test_the_token_budget_drops_whole_sources_but_keeps_the_first` |
| el índice es de otro modelo | 409 `index_identity_mismatch` sin generar | `tests/test_rag_estimation.py::test_the_fingerprint_is_checked_before_searching` |
| se buscan presupuestos | cada documento sale una vez, con las horas de sus fases y dentro del umbral | `tests/test_vector_search_postgres.py::test_budgets_come_once_each_with_their_phase_hours_and_within_the_threshold` |
| la ficha trae sector | se filtra antes del límite k; lo no exportable no sale | `tests/test_vector_search_postgres.py::test_the_sector_filter_applies_before_the_limit_and_non_exportable_never_appears` |
