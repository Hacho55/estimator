"""Olvido pendiente: originales cuyo olvido empezó y aún no ha terminado; la ingesta vectorial los rechaza (ADR 0010).

Una fila por original y correspondencia: cae en cascada cuando el olvido termina y borra esa correspondencia.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vector_forget_pending",
        sa.Column("source_id", sa.Text(), primary_key=True),
        sa.Column("mapping_id", sa.Integer(), sa.ForeignKey("pseudonym_mappings.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("vector_forget_pending")
