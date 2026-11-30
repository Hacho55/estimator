# Privacidad: detección de PII

Motor único para la entrada, la salida, los adjuntos, las herramientas y las trazas
(`app/privacy/detector.py`). Plan de la sesión 6, §5.2.

| Cuando… | Entonces… | Test |
|---|---|---|
| el servicio arranca con `es_core_news_md` | Presidio pasa el canario y `/health` da `pii.engine = presidio` | `tests/test_guardrails.py::test_presidio_redacts_person_name` |
| un texto trae un nombre de persona | se tacha como `<PERSONA>` con el motor `presidio` | `tests/test_guardrails.py::test_presidio_redacts_person_name` |
| un texto nombra tecnologías o clientes como «Sol» y «Alba» | se conservan; email y teléfono se tachan igual | `tests/test_guardrails.py::test_presidio_keeps_the_stack_and_the_regex_net` |
| una entidad PERSON es solo un nombre de tecnología | no se tacha | `tests/test_guardrails.py::test_tech_terms_are_not_people` |
| falta el modelo de spaCy | el motor queda en regex, degradado y con motivo, sin tumbar el arranque | `tests/test_guardrails.py::test_missing_spanish_model_degrades_visibly` |
| el motor está degradado | `/health` responde `status: degraded` | `tests/test_guardrails.py::test_health_reports_a_degraded_pii_engine` |
| un texto trae un email o un IBAN | se tachan enteros: la regex va antes que Presidio y el teléfono no se come un IBAN | `tests/test_guardrails.py::test_presidio_never_breaks_an_identifier_the_regex_would_catch` |
| una estimación fuera de alcance trae PII en el motivo | ni el motivo ni el aviso la conservan | `tests/test_guardrails.py::test_out_of_scope_warning_does_not_leak_pii` |
| Presidio no está disponible | a Langfuse solo llega lo técnico: el texto se omite, porque las regex no ven nombres | `tests/test_guardrails.py::test_without_a_name_detector_no_text_reaches_langfuse` |
| llega una petición mientras Presidio se carga | espera a que termine, no sigue solo con regex | `tests/test_guardrails.py::test_whoever_arrives_while_presidio_loads_waits_for_it` |
| Presidio no está disponible y se busca en el almacén vectorial | 503 `pii_unavailable`, sin enviar la consulta | `tests/test_vector_search.py::test_a_degraded_detector_blocks_the_search_and_nothing_is_sent` |
