"""Índice HNSW de ``chunks`` sobre ``embedding::halfvec`` con ``halfvec_cosine_ops`` (m=16, ef_construction=200).

La configuración y los números que la deciden están en ``docs/tuning-pgvector.md``. Es un índice de expresión: solo lo usa
una consulta que repita el cast (``ranking_statement``). ``CREATE INDEX CONCURRENTLY`` no bloquea las escrituras, pero no
puede ir dentro de una transacción: va en un bloque autocommit de Alembic (``MigrationContext.autocommit_block``), que
confirma antes lo anterior. Después, ``ANALYZE`` para que el planificador vea el índice con estadísticas al día.

Si un ``CONCURRENTLY`` se interrumpe, deja el índice inválido (``pg_index.indisvalid = false``) y Alembic sigue en 0004, así
que basta con repetir ``alembic upgrade head``: la migración ve el índice inválido, lo borra con ``DROP INDEX CONCURRENTLY`` y
lo rehace (``IF NOT EXISTS`` por sí solo lo daría por bueno). Si con ese nombre hay un índice válido con otra definición, falla
con un error en vez de darlo por bueno.

Revision ID: 0005
Revises: 0004
"""

from sqlalchemy import text

from alembic import op
from app.persistence.models import VECTOR_DIMENSIONS

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

INDEX = "chunks_embedding_halfvec_idx"
# Cola de ``pg_get_indexdef`` para el índice de esta migración (Postgres normaliza la expresión y las opciones así).
EXPECTED_DEFINITION = f"USING hnsw (((embedding)::halfvec({VECTOR_DIMENSIONS})) halfvec_cosine_ops) WITH (m='16', ef_construction='200')"
EXISTING = text(
    "SELECT i.indisvalid, i.indrelid = to_regclass('chunks'), pg_get_indexdef(i.indexrelid) FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        existing = op.get_bind().execute(EXISTING, {"name": INDEX}).first()
        if existing is not None:
            valid, on_chunks, definition = existing
            if not valid:  # Un CONCURRENTLY interrumpido: no sirve y IF NOT EXISTS no lo rehace.
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
            elif not (on_chunks and definition.endswith(EXPECTED_DEFINITION)):
                raise RuntimeError(
                    f"ya existe un índice {INDEX} válido con otra definición ({definition}); se esperaba {EXPECTED_DEFINITION} "
                    "sobre chunks. Bórralo a mano (DROP INDEX CONCURRENTLY) si sobra y repite la migración."
                )
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON chunks "
            f"USING hnsw ((embedding::halfvec({VECTOR_DIMENSIONS})) halfvec_cosine_ops) WITH (m = 16, ef_construction = 200)"
        )
        op.execute("ANALYZE chunks")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
