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
| los spans se solapan | ganan los estructurados sobre PERSON y, entre iguales, el más largo; se sustituye de derecha a izquierda | `tests/test_pii_pseudonymizer.py::test_replacement_right_to_left_with_overlaps` |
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
| se olvida con el almacén vectorial | el orden es bloqueo, SQL, JSONL y correspondencias, y es reintentable | `tests/test_vector_forget.py::test_a_crash_between_the_sql_delete_and_the_jsonl_purge_is_finished_by_repeating` |
| se usa el CLI | imprime el informe sin nombres | `tests/test_forget.py::test_cli_in_memory_prints_report_without_names` |
| Postgres tras `alembic upgrade head` | el olvido de punta a punta funciona igual | `tests/test_forget.py::test_forget_end_to_end_postgres` |
| la fuente tiene PII | también se seudonimizan el título, la sección y cada cadena de `metadata.extra` (listas y diccionarios anidados); formato, hora, versión y cifras no se tocan | `tests/test_ingestion_hardening.py::test_metadata_extra_title_and_section_are_pseudonymized_recursively` |
| se olvida a un sujeto sin carpeta de documentos | un olvido real se rechaza (`documents_dir_missing`) salvo `--no-documents`; el dry-run sí se permite | `tests/test_forget.py::test_real_forget_without_the_documents_directory_is_refused` |
| se usa el CLI de olvido sin carpeta de documentos | sale con código 2; con `--no-documents` funciona | `tests/test_forget.py::test_cli_refuses_without_documents_and_accepts_no_documents` |
| el seudónimo aparece en el título o en `extra` de un documento de una fuente afectada | el documento se elimina; uno de otra fuente no | `tests/test_forget.py::test_pseudonym_is_found_anywhere_in_the_serialized_document` |
| ingesta y olvido reescriben el mismo JSONL | se serializan con un bloqueo `flock` sobre un hermano `.lock`; el olvido lee, decide y reescribe bajo un solo bloqueo | `tests/test_forget.py::test_forget_and_ingestion_writer_are_serialized_by_a_file_lock` |
| dos valores distintos reciben el mismo candidato de seudónimo (en memoria) | el segundo toma el candidato del intento siguiente | `tests/test_persistence.py::test_in_memory_pseudonym_collision_takes_the_next_candidate` |
| se borran las correspondencias y se audita el olvido (en memoria) | en un solo paso: `MappingStore.forget` | `tests/test_persistence.py::test_in_memory_forget_deletes_and_audits_together` |
| se ingiere con tabla persistente y la sal es la del repositorio, corta o trivial | el job falla con `insecure_salt` y no se publica nada | `tests/test_ingestion_privacy.py::test_persistent_ingestion_requires_a_private_salt` |
| se ingiere en memoria | escribe en `data/ingestion/demo`; apuntar a la carpeta canónica falla (`in_memory_canonical_dir`) | `tests/test_ingestion_privacy.py::test_in_memory_runs_never_touch_the_canonical_directory` |
| las rutas revisadas no cubren alguna fuente afectada | el olvido se rechaza sin borrar nada (`documents_not_covered`); el dry-run la lista | `tests/test_ingestion_privacy.py::test_forget_refuses_a_directory_that_does_not_cover_the_sources` |
| una fuente nunca llegó a publicar | `--missing-ok <fuente>` permite olvidar | `tests/test_ingestion_privacy.py::test_missing_ok_allows_a_source_that_never_published` |
| el CLI recibe `--documents` | purga esa copia además de la carpeta canónica, no en su lugar | `tests/test_ingestion_privacy.py::test_cli_documents_option_adds_to_the_canonical_directory` |
| el olvido no encuentra ninguna correspondencia | avisa por stderr (variantes o sal equivocadas) | `tests/test_ingestion_privacy.py::test_cli_warns_when_nothing_matches` |
| un olvido coincide con una ingesta en curso | espera a que publique (`corpus_lock`) y borra también lo publicado | `tests/test_ingestion_privacy.py::test_forget_waits_for_a_running_ingestion_and_then_finds_its_documents` |
| un documento contiene U+2028 | el olvido no parte el registro JSONL | `tests/test_ingestion_privacy.py::test_unicode_line_separator_does_not_break_the_purge` |
| se olvida por otra forma del mismo teléfono | comparte HMAC (sin separadores ni +34) | `tests/test_ingestion_privacy.py::test_phone_variants_share_the_mapping` |
| se olvida por otra forma del mismo DNI | comparte HMAC (sin separadores) | `tests/test_ingestion_privacy.py::test_dni_variants_share_the_mapping` |
| la correspondencia es anterior a la forma canónica | el olvido también la encuentra | `tests/test_ingestion_privacy.py::test_mappings_stored_before_the_canonical_form_are_still_found` |
| dos detecciones se solapan en parte | se cubre la unión; el resto sin valor fiable pasa a `<TIPO>` | `tests/test_ingestion_privacy.py::test_partial_overlap_leaves_nothing_detected_in_clear` |
| un nombre completo queda fuera del email que lo solapa | conserva su correspondencia | `tests/test_ingestion_privacy.py::test_the_whole_name_left_by_an_overlap_keeps_its_mapping` |
| sobra un tramo estructurado | se tacha de forma genérica | `tests/test_ingestion_privacy.py::test_structured_leftover_is_redacted_generically` |
| hay PII en claves de `extra`, rol, tecnologías, sector o tipo | las claves se seudonimizan; una etiqueta con PII se descarta y las del vocabulario cerrado se conservan | `tests/test_ingestion_privacy.py::test_labels_and_derived_keys_never_carry_pii` |
| la sal tiene 31 o 32 caracteres | se rechaza con 31 y se acepta con 32 | `tests/test_ingestion_privacy.py::test_salt_length_limit` |
| la ingesta persistente recibe otra tabla, otra sal u otra carpeta | falla (`pseudonymizer_mismatch`, `non_canonical_dir`) sin publicar | `tests/test_ingestion_privacy.py::test_persistent_ingestion_rejects_another_store_salt_or_directory` |
| una copia adicional cubre una fuente que falta en la carpeta canónica | el olvido se rechaza igualmente | `tests/test_ingestion_privacy.py::test_an_extra_copy_does_not_stand_in_for_the_canonical_snapshot` |
| el volcado es un enlace simbólico | se purga el fichero real | `tests/test_ingestion_privacy.py::test_purging_through_a_symlink_rewrites_the_real_file` |
| el olvido cae tras vaciar el fichero | repetirlo termina el trabajo | `tests/test_ingestion_privacy.py::test_forget_is_retryable_after_the_last_document_is_gone` |
| con tabla persistente se pasa otra ruta al olvido | se purga además de la canónica, nunca en su lugar | `tests/test_ingestion_privacy.py::test_with_a_persistent_store_an_explicit_path_never_replaces_the_canonical_one` |
| solo queda un extracto de la fuente en la carpeta canónica | no acredita la instantánea: el olvido se rechaza | `tests/test_ingestion_privacy.py::test_an_extract_does_not_prove_the_snapshot_was_reviewed` |
| el DNI o NIE llega con puntos o guiones | se detecta al ingerir y comparte HMAC | `tests/test_ingestion_privacy.py::test_formatted_identifiers_are_detected_at_ingestion` |
| el rol se descarta por llevar PII | también sale de la cabecera del turno | `tests/test_ingestion_privacy.py::test_a_role_dropped_for_pii_is_also_removed_from_the_turn_header` |
| un enlace con otro nombre apunta a la instantánea | no acredita la fuente | `tests/test_ingestion_privacy.py::test_a_symlink_named_differently_does_not_cover_the_source` |
| se ejecuta un dry-run sin carpeta | no crea ficheros ni bloqueos | `tests/test_ingestion_privacy.py::test_dry_run_creates_nothing` |
| el dry-run revisa una copia sin `.lock` | la lee sin crear nada | `tests/test_ingestion_privacy.py::test_dry_run_reads_a_copy_without_creating_a_lock` |
| se olvida con `--no-documents` durante una ingesta | espera al bloqueo de corpus | `tests/test_ingestion_privacy.py::test_no_documents_still_waits_for_a_running_ingestion` |
| el texto cita a un cliente del histórico con cualquier grafía (acentos, mayúsculas, forma jurídica) | pasa a `<CLIENTE>` sin crear correspondencia | `tests/test_corpus_references.py::test_known_clients_are_masked_whatever_the_spelling` |
| se tacha un cliente | el resto de la frase se conserva y las palabras sueltas del nombre no se tocan | `tests/test_corpus_references.py::test_the_rest_of_the_sentence_survives` |
| cita a una empresa fuera del directorio con forma jurídica | pasa a `<CLIENTE>`; SQL, SAP, SLA o «Servidor SA» no | `tests/test_corpus_references.py::test_unknown_companies_are_caught_by_their_legal_form` |
| el cliente es un autónomo, aunque vaya en mayúsculas | se seudonimiza como persona, igual en todo el corpus | `tests/test_corpus_references.py::test_freelancers_are_people_even_in_capitals` |
| el detector marca solo parte del nombre del cliente | no queda la otra mitad en claro | `tests/test_corpus_references.py::test_a_partial_person_detection_does_not_leave_half_a_client_name` |
| una persona detectada va seguida de su organización («Ana Ruiz, de X») | la organización pasa a `<CLIENTE>`; sin persona no se adivina | `tests/test_corpus_references.py::test_a_prospect_is_caught_by_the_affiliation_of_a_detected_person` |
| el histórico trae nulos disfrazados o una tecnología como cliente | no entran en el directorio | `tests/test_corpus_references.py::test_placeholders_and_technologies_are_not_client_names` |
| un texto cita un `BUDGET-…` | recibe el mismo `ref-…` que el `Document` de ese presupuesto, sin correspondencia | `tests/test_corpus_references.py::test_a_cited_budget_gets_the_same_opaque_id_as_its_document` |
| se ingieren presupuestos, reuniones o propuestas | ningún nombre de cliente del histórico sobrevive en el contenido ni en los metadatos | `tests/test_corpus_references.py::test_no_client_name_survives_in_any_source` |
| un autónomo aparece con distintas grafías | todas comparten una correspondencia estable (clave sin acentos) y el olvido la encuentra con el nombre acentuado | `tests/test_corpus_references.py::test_every_spelling_of_a_freelancer_shares_the_registered_identity` |
| el mismo cliente figura como autónomo y como empresa | es persona, en cualquier orden de lectura | `tests/test_corpus_references.py::test_the_kind_of_a_client_does_not_depend_on_the_reading_order` |
| un email se solapa con un nombre de cliente | gana el email (queda mapeado) y el resto se tacha | `tests/test_corpus_references.py::test_structured_identifiers_win_over_a_client_name` |
| el detector propone un nombre más largo que el registrado | gana el registrado y lo que sobra se tacha | `tests/test_corpus_references.py::test_the_registered_name_wins_over_a_longer_guess` |
| el detector toma por persona una etiqueta cerrada o una palabra del dominio («mvp», «Conector») | se conserva (`app/domain/labels.py`) | `tests/test_pii_pseudonymizer.py::test_closed_labels_and_common_domain_words_are_not_people` |
| el tipo del cliente llega con espacios o mayúsculas | se lee como en la limpieza | `tests/test_corpus_references.py::test_the_kind_is_read_like_the_cleaning_reads_it` |
| el nombre de un autónomo lleva guion, apóstrofo o «M.ª» | se detecta y el olvido lo encuentra | `tests/test_corpus_references.py::test_a_freelancer_with_punctuation_can_be_forgotten_with_any_spelling` |
| una razón social contiene a un autónomo registrado | la empresa se tacha y la persona conserva su correspondencia | `tests/test_corpus_references.py::test_a_company_name_does_not_swallow_a_registered_freelancer` |
| una empresa del directorio contiene a un autónomo registrado | igual: la persona conserva su correspondencia | `tests/test_corpus_references.py::test_a_registered_company_does_not_swallow_a_registered_freelancer_either` |
| el texto escribe las iniciales o el nombre corto de otra forma | la correspondencia es la del registro; «3M sl» se tacha | `tests/test_corpus_references.py::test_the_identity_is_the_registered_key_and_not_the_one_in_the_text` |
| una filiación empieza dentro de un nombre registrado | no lo parte | `tests/test_corpus_references.py::test_an_affiliation_does_not_split_a_registered_name` |
| solo se reconoce parte del nombre de quien habla | se sustituye entero por su papel | `tests/test_corpus_references.py::test_a_speaker_covered_by_halves_is_masked_by_role` |
