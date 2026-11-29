# Ingesta: pipeline offline y API

`POST /api/v2/ingestion/runs` (202) y `GET /api/v2/ingestion/jobs/{id}`; CLI `python -m app.ingestion.run <fuente> [--in-memory]`.
Cargar, parsear, limpiar (presupuestos), normalizar, seudonimizar y escribir `data/ingestion/documents/<fuente>.jsonl`
(ADR 0006 y 0007). Los tests usan el corpus `--small`, repositorios en memoria y un analizador simulado.

| Cuando… | Entonces… | Test |
|---|---|---|
| la fuente no existe o no es `include` (en el orquestador) | `IngestionRejected` con decisión y motivo; si había job, queda `failed` | `tests/test_ingestion_pipeline.py::test_unknown_and_excluded_sources_are_rejected` |
| se pasa un job a una fuente rechazada | el job queda `failed` con `source_not_included` | `tests/test_ingestion_pipeline.py::test_rejected_source_with_a_job_marks_it_failed` |
| se ingieren los presupuestos | Documents válidos, sin nombres, emails, teléfonos, `BUDGET-` ni códigos de cliente sembrados; job `completed` | `tests/test_ingestion_pipeline.py::test_budgets_end_to_end_documents_are_clean_and_private` |
| se construye el `content` de un presupuesto | sin horas ni importes; las cifras están en `metadata.extra` | `tests/test_ingestion_pipeline.py::test_budget_content_has_no_hours_and_figures_live_in_extra` |
| se reingesta | ids deterministas y el JSONL no duplica | `tests/test_ingestion_pipeline.py::test_ids_are_deterministic_and_reingest_does_not_duplicate` |
| hay versiones con la misma autoridad | colapsan en un Document (hueco 7) | `tests/test_ingestion_pipeline.py::test_versions_of_the_same_authority_collapse` |
| hay registros defectuosos | la cuarentena se guarda en `<run_id>.jsonl` sin PII cruda (hueco 5) | `tests/test_ingestion_pipeline.py::test_quarantine_file_exists_and_has_no_raw_pii` |
| termina un job | el informe lleva recuentos y tipos de PII, sin PII cruda | `tests/test_ingestion_pipeline.py::test_report_has_counts_and_no_raw_pii` |
| se ingieren transcripciones | un Document por turno con hablante, rol y hora; hablantes seudonimizados | `tests/test_ingestion_pipeline.py::test_transcripts_yield_one_document_per_turn_with_speaker_metadata` |
| el parser distingue formato etiquetado (≥ 3 líneas) o heredado | turnos o párrafos; lee la cabecera `# TR-…` | `tests/test_ingestion_pipeline.py::test_tagged_and_legacy_detection_and_header` |
| un parser propone `source_name`, `layer`, etc. | el catálogo los pisa | `tests/test_ingestion_pipeline.py::test_catalog_metadata_is_applied_after_the_parser` |
| se registran dos parsers para un formato | error | `tests/test_ingestion_pipeline.py::test_registry_rejects_two_parsers_for_one_format` |
| un PDF no tiene texto | se rechaza con `scanned_pdf_rejected` en el informe | `tests/test_ingestion_pipeline.py::test_scanned_pdf_is_rejected_into_the_report` |
| se ingiere un DOCX | un Document por sección Heading 1 | `tests/test_ingestion_pipeline.py::test_docx_gives_one_document_per_heading_one_section` |
| se leen tarifas XLSX | datos de referencia con `valid_from`; las caducadas, excluidas con motivo; sin Documents | `tests/test_ingestion_pipeline.py::test_rate_cards_become_reference_data_not_documents` |
| falta la carpeta de la fuente | job `failed` con `location_missing` | `tests/test_ingestion_pipeline.py::test_missing_location_fails_the_job_with_a_code` |
| la ubicación sale de la raíz | `location_outside_root` | `tests/test_ingestion_pipeline.py::test_location_cannot_escape_the_root` |
| Presidio falla | job `failed` con `pii_failure` y no se escribe nada | `tests/test_ingestion_pipeline.py::test_pii_failure_fails_the_job_and_writes_nothing` |
| el detector no reconoce al hablante | se enmascara por rol, nunca se deja el nombre | `tests/test_ingestion_pipeline.py::test_speaker_the_detector_misses_is_masked_by_role` |
| el loader HTTP pagina la exportación | usa el token de servicio y recorre todas las páginas | `tests/test_ingestion_pipeline.py::test_http_loader_pages_through_the_export_with_the_service_token` |
| el backend no responde bien | `backend_unavailable` | `tests/test_ingestion_pipeline.py::test_http_loader_reports_an_unreachable_backend` |
| el orquestador | no importa HTTP | `tests/test_ingestion_pipeline.py::test_orchestrator_has_no_http_in_it` |
| transcripciones completas con Presidio real | ninguna persona sembrada sobrevive y las tecnologías sí (marcado `presidio`) | `tests/test_ingestion_pipeline.py::test_full_transcripts_with_real_presidio_leave_no_seeded_person` |
| POST con fuente `include` | 202 y el job llega a `completed` | `tests/test_ingestion_api.py::test_post_returns_202_and_the_job_completes` |
| la ejecución falla | el job queda `failed` con su código | `tests/test_ingestion_api.py::test_a_failing_run_leaves_a_failed_job` |
| fuente desconocida | 404 `unknown_source` | `tests/test_ingestion_api.py::test_unknown_source_is_404` |
| fuente `review` o `exclude` | 400 `source_not_included` con decisión y motivo (puerta 2) | `tests/test_ingestion_api.py::test_review_and_exclude_sources_are_400_with_the_reason` |
| GET de un job inexistente | 404 | `tests/test_ingestion_api.py::test_unknown_job_is_404` |
| los `operation_id` | `start_ingestion_run` y `get_ingestion_job` | `tests/test_ingestion_api.py::test_operation_ids_are_the_agreed_ones` |
| el backend de negocio dispara la ingesta | su cliente funciona contra esta API | `tests/test_ingestion_api.py::test_business_backend_client_works_against_this_api` |
| flujo de la API con Postgres | job `completed` con repositorios SQL (marcado `postgres`) | `tests/test_ingestion_api.py::test_api_flow_with_sql_repositories` |
| la API de ingesta se llama sin `Authorization: Bearer` o con un token distinto | 401 `{error:"unauthorized"}` (comparación en tiempo constante) | `tests/test_ingestion_api.py::test_missing_or_wrong_token_is_401` |
| `INGESTION_SERVICE_TOKEN` no está o tiene menos de 32 caracteres | 503 `{error:"ingestion_disabled"}` en todas las rutas | `tests/test_ingestion_api.py::test_unset_or_short_token_disables_the_api` |
| el cliente del backend de negocio llama a la API | envía `ESTIMATOR_INGESTION_TOKEN` como Bearer | `tests/test_business_backend_budgets.py::test_client_triggers_a_run_and_reads_the_job` |
| la tarea de fondo falla antes de `run_ingestion` (catálogo, loader, BBDD) | el job queda `failed` con `worker_error` (sesión nueva y rollback); no pisa un fallo ya anotado por el pipeline | `tests/test_ingestion_api.py::test_worker_failure_during_setup_marks_the_job_worker_error` |
| un fallo del pipeline ya dejó el job `failed` | `worker_error` no sobrescribe su código | `tests/test_ingestion_api.py::test_worker_error_does_not_overwrite_a_job_already_failed_by_the_pipeline` |
| dos ficheros de la misma carpeta con el mismo nombre en subcarpetas distintas (PDF, DOCX, TXT) | la identidad usa la ruta relativa normalizada, no solo el nombre | `tests/test_ingestion_hardening.py::test_files_with_the_same_stem_in_different_folders_get_different_ids` |
| dos transcripciones declaran el mismo id en la cabecera | la segunda se rechaza con `duplicate_source_id` y el informe cuenta `duplicate_source_ids`; las rutas del informe son ids opacos | `tests/test_ingestion_hardening.py::test_duplicate_explicit_transcript_ids_are_reported_and_the_second_is_not_ingested` |
| una ejecución válida no deja ningún documento | se publica una instantánea vacía y desaparece la anterior | `tests/test_ingestion_hardening.py::test_authoritative_empty_run_replaces_the_previous_snapshot` |
| había entradas y ninguna se pudo interpretar | el job falla con `nothing_parsed` y no se publica nada | `tests/test_ingestion_hardening.py::test_nothing_parsed_fails_the_job_and_keeps_the_old_snapshot` |
| las tarifas XLSX traen filas con tarifa ausente, cero, negativa o no finita | la fila se descarta; sin ninguna fila válida se rechaza la tarjeta (`no_usable_rates`) | `tests/test_ingestion_hardening.py::test_rate_card_rows_need_finite_positive_rates` |
| hay una tarjeta de tarifas más reciente pero inválida | la vigente se elige solo entre las validadas | `tests/test_ingestion_hardening.py::test_current_rate_card_is_picked_only_among_validated_cards` |
| el `next_offset` de la exportación HTTP no avanza o no es un entero | `LoaderError` `pagination_stalled` | `tests/test_ingestion_hardening.py::test_http_loader_requires_forward_progress` |
| un elemento de la exportación HTTP no trae `document` | `LoaderError` `backend_bad_shape` | `tests/test_ingestion_hardening.py::test_http_loader_rejects_a_malformed_item` |
| una recomendación de arquitectura sale CAG | solo si `viability.viable`, también en el atajo de corpus estable y poco usado | `tests/test_architecture.py::test_stable_low_usage_corpus_still_needs_a_viable_cag` |
| el orquestador escribe los JSONL por defecto | en `INGESTION_DOCUMENTS_DIR`, la misma carpeta que revisa el olvido | `tests/test_forget.py::test_default_documents_directory_comes_from_the_setting_and_the_orchestrator_writes_there` |
| las unidades de un documento citan un único presupuesto conocido | heredan sector, tipo y `extra.budget_ref` sin pisar lo del parser; varias citas o una desconocida no enlazan | `tests/test_corpus_references.py::test_units_inherit_labels_and_reference_from_the_only_budget_they_cite` |
| se ingieren propuestas | las que citan un presupuesto publicado enlazan con él y toman su sector y tipo; el informe lo cuenta (`budget_links`) | `tests/test_corpus_references.py::test_proposals_link_to_their_budget_and_get_its_labels` |
| se ingieren reuniones | no aprenden a qué presupuesto pertenecen (es la respuesta del golden) | `tests/test_corpus_references.py::test_meetings_do_not_learn_which_budget_they_belong_to` |
| se agrupan los turnos de una reunión | se reconstruye entera y en orden | `tests/test_corpus_references.py::test_a_meeting_can_be_rebuilt_from_its_turns` |
| una fuente con PII se ingiere y el histórico del catálogo no se puede leer | job `failed` con `references_unavailable` y no se publica nada | `tests/test_corpus_references.py::test_without_the_history_nothing_with_pii_is_published` |
| el llamador pasa `references` con tabla no persistente | se usan esas y no se lee el histórico | `tests/test_corpus_references.py::test_given_references_are_used_instead_of_reading_the_history` |
| un parser propone `budget_ref` | se tira: solo lo genera el enlazador | `tests/test_corpus_references.py::test_a_reference_proposed_by_a_parser_is_dropped` |
| la fuente no tiene autoridad declarada (reuniones) | no enlaza | `tests/test_corpus_references.py::test_only_sources_with_a_declared_authority_link` |
| un fichero del histórico es ilegible | `references_unavailable`, también al ingerir el propio histórico: puede ser el único que nombra a un cliente | `tests/test_corpus_references.py::test_an_unreadable_history_file_stops_the_ingestion` |
| se pasan `references` con tabla persistente | `references_injected` | `tests/test_corpus_references.py::test_references_cannot_be_injected_into_the_canonical_corpus` |
| el catálogo no incluye el histórico | `references_unavailable` para cualquier fuente con PII | `tests/test_corpus_references.py::test_a_catalog_without_the_history_stops_the_ingestion` |
| una fuente sin datos personales enlaza con el histórico | enlaza igual; si el histórico falta, se publica sin enlazar y el informe lo dice (`budget_links_unavailable`) | `tests/test_corpus_references.py::test_a_source_without_pii_links_too_and_says_when_it_cannot` |
| un documento hereda sector y tipo del presupuesto que cita | solo valores del vocabulario cerrado | `tests/test_corpus_references.py::test_inherited_labels_come_only_from_the_closed_vocabulary` |
