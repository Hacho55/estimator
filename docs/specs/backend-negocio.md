# Backend de negocio: presupuestos históricos

El backend (puerto 8100, BBDD propia) es el dueño de los presupuestos históricos crudos. Los guarda
sin limpiar y los sirve a la ingesta; su tabla `projects` se deriva de las versiones `signed` y `actual`.

| Cuando… | Entonces… | Test |
|---|---|---|
| se cargan dos veces los mismos JSON | upsert sin duplicados y el texto crudo, defectos incluidos, queda tal cual | `tests/test_business_backend_budgets.py::test_loading_is_idempotent_and_keeps_raw_defects` |
| un JSON está roto o no tiene `budget_id` | se salta y se cuenta | `tests/test_business_backend_budgets.py::test_loading_skips_unreadable_documents` |
| se pide la exportación sin token de servicio | 401 | `tests/test_business_backend_budgets.py::test_export_requires_the_service_token` |
| se pide la exportación con token | documentos crudos paginados con `total` y `next_offset`, filtrables por `since` | `tests/test_business_backend_budgets.py::test_export_paginates_and_returns_raw_documents` |
| `BUSINESS_ALLOW_IMPORT` no está activo | la importación responde 403 | `tests/test_business_backend_budgets.py::test_import_is_disabled_by_default` |
| la ruta de importación queda fuera de `data/corpus` | 400 | `tests/test_business_backend_budgets.py::test_import_rejects_paths_outside_the_corpus` |
| se derivan proyectos | gana `actual` sobre `signed`; cancelados, en curso e ilegibles no entran | `tests/test_business_backend_budgets.py::test_sync_prefers_actual_and_skips_cancelled_in_progress_and_unreadable` |
| se derivan proyectos | los de demostración se conservan y no se duplican al repetir | `tests/test_business_backend_budgets.py::test_sync_keeps_the_demo_projects_and_does_not_duplicate` |
| `BUSINESS_BUDGETS_DIR` existe al arrancar | se cargan los documentos y se derivan los proyectos | `tests/test_business_backend_budgets.py::test_startup_loads_and_syncs_when_the_dir_is_set` |
| el cliente dispara una ingesta o consulta un job | llama a `/ingestion/runs` y `/ingestion/jobs/{id}` del estimador | `tests/test_business_backend_budgets.py::test_client_triggers_a_run_and_reads_the_job` |
| el estimador responde 404, 400 u otro error | `UnknownSource`/`JobNotFound`, `NotIncluded`, `IngestionServiceError` | `tests/test_business_backend_budgets.py::test_client_maps_errors` |
| el estimador importa algo | nunca importa `business_backend` | `tests/test_business_backend.py::test_the_estimator_never_imports_the_business_backend` |
| se carga la misma `(budget_id, version)` con otra autoridad | se rechaza y se cuenta en `conflicts`; la clave es `(budget_id, version)` porque la versión es global por presupuesto | `tests/test_business_backend_hardening.py::test_same_budget_version_with_another_authority_is_rejected` |
| otra versión del mismo presupuesto trae otra autoridad | conviven | `tests/test_business_backend_hardening.py::test_a_second_version_with_another_authority_coexists` |
| la estimación de un proyecto es ≤ 0 o falta | `deviation_pct` es `null` | `tests/test_business_backend_hardening.py::test_public_metrics_has_no_deviation_without_a_usable_estimate` |
| al derivar proyectos las horas estimadas utilizables son ≤ 0 | la fila se salta y se cuenta | `tests/test_business_backend_hardening.py::test_sync_skips_rows_without_usable_estimated_hours` |
| la carpeta de importación contiene enlaces simbólicos o archivos fuera de la raíz permitida | no se leen | `tests/test_business_backend_hardening.py::test_symlinks_and_files_outside_the_root_are_not_read` |
| la fuente de importación es un enlace simbólico | no se lee | `tests/test_business_backend_hardening.py::test_a_symlinked_single_file_source_is_not_read` |
| se pagina la exportación | el orden es `(budget_id, version)`, estable aunque se recargue un documento | `tests/test_business_backend_hardening.py::test_export_order_is_budget_id_then_version_not_load_time` |
| `since` no es una fecha ISO con zona horaria | 400 | `tests/test_business_backend_hardening.py::test_since_must_be_an_aware_iso_datetime` |
| `since` y `loaded_at` usan zonas distintas | se comparan como instantes UTC | `tests/test_business_backend_hardening.py::test_since_compares_normalized_utc_instants` |
| el estimador rechaza el token de servicio (401/503) | el cliente falla con un mensaje que apunta a `ESTIMATOR_INGESTION_TOKEN` | `tests/test_business_backend_budgets.py::test_client_reports_a_rejected_service_token` |
| los proyectos derivados de presupuestos dejan de cumplir las condiciones | no se retiran (filas obsoletas): aceptado para la demo | `tests/test_business_backend_budgets.py::test_sync_keeps_the_demo_projects_and_does_not_duplicate` |
