# Evaluación de la recuperación

Métricas y comparación puras en `app/rag/analysis/` (`bm25.py`, `retrieval.py`); corpus locales en `evals/retrieval_corpora.py`;
CLI `scripts/eval_retrieval.py`; líneas base sin texto en `evals/retrieval_baselines.json`. Los corpus no se versionan.

| Cuando… | Entonces… | Test |
|---|---|---|
| se busca con BM25 | gana la palabra rara, no aparece lo que no comparte ninguna y los empates son estables | `tests/test_retrieval_eval.py::test_bm25_prefers_rare_words_and_ignores_what_shares_none` |
| se evalúa una recuperación | da aciertos, MRR y lo que vale una pregunta | `tests/test_retrieval_eval.py::test_hits_mrr_and_the_value_of_a_question` |
| hay un presupuesto de contexto | solo cuenta lo que cabe, en orden y sin saltos | `tests/test_retrieval_eval.py::test_a_context_budget_limits_what_counts_and_never_skips_ahead` |
| la consulta sale de una fuente del corpus | esa fuente no cuenta; con etiquetas se mide precisión | `tests/test_retrieval_eval.py::test_the_own_source_never_counts_and_precision_is_by_label` |
| no hay preguntas | nada divide por cero | `tests/test_retrieval_eval.py::test_without_questions_nothing_divides_by_zero` |
| se estropea el buscador a propósito | salta el aviso de retroceso | `tests/test_retrieval_eval.py::test_breaking_the_search_on_purpose_triggers_the_warning` |
| el total no cambia | se ven las preguntas que se pierden y se ganan | `tests/test_retrieval_eval.py::test_a_zero_total_can_hide_a_gain_and_a_loss` |
| cambia el corpus, las preguntas, k o los presupuestos | `Incomparable` | `tests/test_retrieval_eval.py::test_runs_that_measure_different_things_are_not_compared` |
| se guarda una línea base | no lleva texto | `tests/test_retrieval_eval.py::test_the_stored_baselines_carry_no_text` |
| una nota cita un minuto | es una pregunta sobre ese momento ± 60 s | `tests/test_retrieval_eval.py::test_notes_with_a_minute_become_questions_about_that_moment` |
| se evalúan las clases | se puede en local | `tests/test_retrieval_eval.py::test_a_class_is_evaluated_locally_by_the_minute` |
| se piden las clases con buscador vectorial | `LocalOnly`: no salen del equipo (D-7.14) | `tests/test_retrieval_eval.py::test_class_transcripts_never_reach_the_embedding_provider` |
| se leen licitaciones | última versión de las TIC; sin los CPV de división | `tests/test_retrieval_eval.py::test_tenders_are_the_last_version_of_it_ones` |
| una licitación es la consulta | son relevantes las que comparten un CPV específico y no ella ni sus duplicados | `tests/test_retrieval_eval.py::test_tender_questions_share_a_specific_code_and_skip_duplicates` |
| el feed trae DOCTYPE | se rechaza | `tests/test_retrieval_eval.py::test_a_doctype_in_the_feed_is_rejected` |
| falta el material local | error claro | `tests/test_retrieval_eval.py::test_missing_local_material_is_a_clear_error` |
| el CLI encuentra un retroceso | sale con código 2 | `tests/test_retrieval_eval.py::test_the_cli_saves_compares_and_fails_on_a_regression` |
