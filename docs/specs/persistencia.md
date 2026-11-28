# Persistencia: jobs de ingesta y pseudónimos

Postgres (servicio `estimator-postgres`, migraciones con Alembic) para los jobs de ingesta y la
tabla de correspondencias de pseudónimos (ADR 0007). Los repositorios (`app/persistence/repositories.py`)
tienen una implementación en memoria y otra SQL con el mismo contrato; los tests `postgres` repiten
los contratos contra el contenedor.

| Cuando… | Entonces… | Test |
|---|---|---|
| se crea un job y avanza hasta completarse | pasa por `pending`, `running` y `completed` con sus contadores, informe y `finished_at` | `tests/test_persistence.py::test_job_lifecycle` |
| un job falla | queda `failed` con su `error_code` y `finished_at` | `tests/test_persistence.py::test_job_failure_records_code` |
| el mismo valor llega dos veces o desde otra fuente | el pseudónimo no cambia y la fuente nueva se acumula en `sources` | `tests/test_persistence.py::test_get_or_create_is_idempotent_and_accumulates_sources` |
| se buscan o borran correspondencias | `find_by_hmacs` devuelve todas las del HMAC y `delete` cuenta solo las existentes | `tests/test_persistence.py::test_find_by_hmacs_and_delete` |
| se atiende una petición de olvido | queda una fila de auditoría con operador, HMAC del sujeto y recuentos | `tests/test_persistence.py::test_log_forget_is_recorded` |
| Postgres tras `alembic upgrade head` | los jobs siguen el mismo ciclo de vida | `tests/test_persistence_postgres.py::test_sql_job_lifecycle` |
| Postgres y un job falla | queda `failed` con su código | `tests/test_persistence_postgres.py::test_sql_job_failure` |
| Postgres recibe el mismo valor otra vez | una sola fila, fuentes acumuladas | `tests/test_persistence_postgres.py::test_sql_get_or_create_is_idempotent_and_accumulates_sources` |
| Postgres busca y borra correspondencias | mismo contrato que en memoria | `tests/test_persistence_postgres.py::test_sql_find_by_hmacs_and_delete` |
| Postgres registra un olvido | la fila de `forget_audit_log` existe | `tests/test_persistence_postgres.py::test_sql_log_forget_is_recorded` |
| dos sesiones crean a la vez el mismo valor | `INSERT … ON CONFLICT DO NOTHING` deja una sola fila con ambas fuentes | `tests/test_persistence_postgres.py::test_sql_get_or_create_is_concurrency_safe` |
| dos valores distintos del mismo tipo reciben el mismo candidato (Postgres) | la restricción única `(entity_type, pseudonym)` lo rechaza y se reintenta con el siguiente intento | `tests/test_persistence_postgres.py::test_sql_pseudonym_collision_takes_the_next_candidate` |
| se inserta a mano un seudónimo repetido del mismo tipo | `IntegrityError` (migración `0002`) | `tests/test_persistence_postgres.py::test_sql_unique_constraint_rejects_duplicate_pseudonyms` |
| se olvida a un sujeto | `forget` borra las correspondencias y escribe la auditoría en una sola transacción (el documento se reescribe antes, bajo bloqueo, y el comando es reintentable) | `tests/test_persistence_postgres.py::test_sql_forget_deletes_and_audits_in_one_transaction` |
