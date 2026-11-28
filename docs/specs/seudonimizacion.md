# Seudonimización, generalización y derecho al olvido

Código en `app/ingestion/pii/` (ADR 0007, punto 5). El texto libre del corpus se seudonimiza con el
analizador de Presidio de `guardrails` más regex y reconocedores de dominio (`CLI-NNNN`,
`BUDGET-AAAA-NNNN`). La tabla de correspondencias guarda HMAC, no originales. Rotar
`PSEUDONYM_HASH_SALT` es el "olvidar todo" de emergencia y rompe la consistencia.

| Cuando… | Entonces… | Test |
|---|---|---|
| el mismo valor aparece en dos llamadas o fuentes | recibe el mismo seudónimo y la tabla acumula las fuentes | `tests/test_pii_pseudonymizer.py::test_same_value_same_pseudonym_across_calls_and_sources` |
| se calcula el HMAC de un valor | se normaliza caso y espacios, se conservan acentos y se separa por tipo | `tests/test_pii_pseudonymizer.py::test_value_hmac_normalizes_case_and_spaces_but_keeps_accents` |
| dos valores distintos | reciben seudónimos distintos | `tests/test_pii_pseudonymizer.py::test_different_values_get_different_pseudonyms` |
| se procesa dos veces en tablas nuevas y orden inverso | los seudónimos son idénticos | `tests/test_pii_pseudonymizer.py::test_deterministic_across_fresh_stores_and_independent_of_order` |
| se seudonimizan 2000 nombres | no hay dos iguales | `tests/test_pii_pseudonymizer.py::test_no_collisions_over_2000_names` |
| un seudónimo candidato ya lo usa otro HMAC | se rederiva con un contador | `tests/test_pii_pseudonymizer.py::test_collision_guard_rederives_with_counter` |
| los spans se solapan | gana el más largo y se sustituye de derecha a izquierda | `tests/test_pii_pseudonymizer.py::test_replacement_right_to_left_with_overlaps` |
| el texto trae códigos de cliente, presupuesto, DNI, teléfono o IBAN | se sustituyen; el IBAN pasa a `<IBAN>` y no se guarda | `tests/test_pii_pseudonymizer.py::test_domain_codes_and_regex_net_without_analyzer_help` |
| el texto trae años, importes o cifras sueltas | no se toman por teléfonos | `tests/test_pii_pseudonymizer.py::test_years_and_amounts_are_not_phones` |
| Presidio etiqueta una tecnología como persona | se conserva | `tests/test_pii_pseudonymizer.py::test_technology_names_are_kept` |
| se seudonimiza | ni la tabla ni los logs contienen originales | `tests/test_pii_pseudonymizer.py::test_no_original_value_in_store_rows_or_logs` |
| se genera un id citable | es estable, con sal y sin `BUDGET-` ni numeración | `tests/test_pii_pseudonymizer.py::test_opaque_id_is_stable_salted_and_hides_numbering` |
| se rota la sal | el mismo original recibe otro seudónimo | `tests/test_pii_pseudonymizer.py::test_salt_rotation_breaks_consistency` |
| se generan DNI y emails ficticios | usan el rango `99…` y el dominio `example.test` | `tests/test_pii_pseudonymizer.py::test_fake_values_are_clearly_fake` |
| el perfil trae cifras y ubicaciones | pasan a órdenes de magnitud y "España" | `tests/test_pii_pseudonymizer.py::test_generalize_numbers_and_places` |
| el perfil trae años, plazos o cifras pequeñas | no se tocan | `tests/test_pii_pseudonymizer.py::test_generalize_keeps_time_units_small_counts_and_years` |
| el perfil trae miles o comunidades | se generaliza el orden y el lugar | `tests/test_pii_pseudonymizer.py::test_generalize_thousands_and_region_prefix` |
| el informe marca `k_anonymity_risk` | se quitan además años y paréntesis | `tests/test_pii_pseudonymizer.py::test_generalize_honours_k_anonymity_risk` |
| el motor es Presidio real | detecta personas y respeta tecnologías (marcado `presidio`) | `tests/test_pii_pseudonymizer.py::test_presidio_real_detects_people_and_keeps_tech` |
| se olvida a un sujeto | se borran sus correspondencias y los documentos afectados, y queda auditoría sin nombre | `tests/test_forget.py::test_forget_end_to_end_in_memory` |
| el sujeto reaparece tras olvidarse | recibe un seudónimo nuevo | `tests/test_forget.py::test_reappearance_gets_a_different_pseudonym` |
| un proceso nuevo con la misma sal ve al sujeto olvidado | deriva el mismo seudónimo (límite documentado) | `tests/test_forget.py::test_without_retiring_a_fresh_process_would_rederive_the_same_pseudonym` |
| se ejecuta con `--dry-run` | no cambia nada ni audita | `tests/test_forget.py::test_dry_run_changes_nothing` |
| el sujeto no existe | no pasa nada | `tests/test_forget.py::test_unknown_subject_is_a_noop` |
| se olvida por email | se encuentra con otra capitalización | `tests/test_forget.py::test_forget_by_email_variant` |
| se usa el CLI | imprime el informe sin nombres | `tests/test_forget.py::test_cli_in_memory_prints_report_without_names` |
| Postgres tras `alembic upgrade head` | el olvido de punta a punta funciona igual | `tests/test_forget.py::test_forget_end_to_end_postgres` |
| la fuente tiene PII | también se seudonimizan el título, la sección y cada cadena de `metadata.extra` (listas y diccionarios anidados); formato, hora, rol, tecnologías, versión y cifras no se tocan | `tests/test_ingestion_hardening.py::test_metadata_extra_title_and_section_are_pseudonymized_recursively` |
| se olvida a un sujeto sin carpeta de documentos | un olvido real se rechaza (`documents_dir_missing`) salvo `--no-documents`; el dry-run sí se permite | `tests/test_forget.py::test_real_forget_without_the_documents_directory_is_refused` |
| se usa el CLI de olvido sin carpeta de documentos | sale con código 2; con `--no-documents` funciona | `tests/test_forget.py::test_cli_refuses_without_documents_and_accepts_no_documents` |
| el seudónimo aparece en el título o en `extra` de un documento de una fuente afectada | el documento se elimina; uno de otra fuente no | `tests/test_forget.py::test_pseudonym_is_found_anywhere_in_the_serialized_document` |
| ingesta y olvido reescriben el mismo JSONL | se serializan con un bloqueo `flock` sobre un hermano `.lock`; el olvido lee, decide y reescribe bajo un solo bloqueo | `tests/test_forget.py::test_forget_and_ingestion_writer_are_serialized_by_a_file_lock` |
| dos valores distintos reciben el mismo candidato de seudónimo (en memoria) | el segundo toma el candidato del intento siguiente | `tests/test_persistence.py::test_in_memory_pseudonym_collision_takes_the_next_candidate` |
| se borran las correspondencias y se audita el olvido (en memoria) | en un solo paso: `MappingStore.forget` | `tests/test_persistence.py::test_in_memory_forget_deletes_and_audits_together` |
