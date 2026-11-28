# Catálogo de fuentes y decisión de arquitectura

El catálogo (`data/catalog/catalog.yaml`) es código: lo valida `DataCatalog`. El informe
`docs/data-audit.md` se genera de él. Plan de la sesión 6, §2 y §7.

| Cuando… | Entonces… | Test |
|---|---|---|
| se carga el catálogo real | valida contra `DataCatalog` | `tests/test_catalog.py::test_real_catalog_validates` |
| una fuente en revisión no declara motivo | el catálogo no valida | `tests/test_catalog.py::test_review_without_reason_fails` |
| una fuente excluida no declara motivo | el catálogo no valida | `tests/test_catalog.py::test_exclude_without_reason_fails` |
| una fuente de evaluación se marca como incluida | el catálogo no valida | `tests/test_catalog.py::test_eval_source_cannot_be_included` |
| dos fuentes comparten nombre | el catálogo no valida | `tests/test_catalog.py::test_duplicate_names_fail` |
| un nombre no es snake_case | el catálogo no valida | `tests/test_catalog.py::test_non_snake_case_name_fails` |
| se piden las fuentes incluidas de la capa RAG | salen presupuestos, transcripciones y propuestas | `tests/test_catalog.py::test_included_rag_sources_are_the_expected_ones` |
| se revisan las fuentes de evaluación | ninguna está incluida | `tests/test_catalog.py::test_eval_sources_are_never_included` |
| cambia el catálogo | `docs/data-audit.md` coincide con el informe generado | `tests/test_catalog.py::test_audit_report_matches_committed_file` |
| un directorio del corpus aún no existe | el inspector lo declara «no existe todavía» sin fallar | `tests/test_catalog.py::test_inspector_handles_missing_directory` |
| el directorio existe o la fuente es un módulo o runtime | el inspector da hechos y no inspecciona lo que no puede | `tests/test_catalog.py::test_inspector_counts_files_and_records` |
| se evalúa el perfil medido del estimador | CAG no es viable: fallan coste, latencia y selección | `tests/test_architecture.py::test_measured_preset_is_not_viable` |
| RAG gana y hay un núcleo estático estable | la recomendación es HYBRID | `tests/test_architecture.py::test_measured_preset_recommends_hybrid` |
| RAG gana sin núcleo estático | la recomendación es RAG | `tests/test_architecture.py::test_without_static_core_the_answer_is_rag` |
| el corpus es pequeño, estable y barato | la recomendación es CAG | `tests/test_architecture.py::test_small_stable_corpus_is_cag` |
