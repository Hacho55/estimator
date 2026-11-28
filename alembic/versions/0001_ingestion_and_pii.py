"""Ingesta y PII: jobs, tabla de pseudónimos y auditoría del olvido; extensión pgvector.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "ingestion_jobs",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_name", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("documents_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quarantined_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("discarded_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("report", postgresql.JSONB(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "pseudonym_mappings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("entity_type", sa.String(), nullable=False),
        sa.Column("value_hmac", sa.String(64), nullable=False),
        sa.Column("pseudonym", sa.String(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("sources", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.UniqueConstraint("entity_type", "value_hmac", name="uq_pseudonym_entity_hmac"),
    )
    op.create_index("ix_pseudonym_mappings_pseudonym", "pseudonym_mappings", ["pseudonym"])
    op.create_table(
        "forget_audit_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("subject_hmac", sa.String(64), nullable=False),
        sa.Column("mappings_deleted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("documents_affected", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("operator", sa.String(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("forget_audit_log")
    op.drop_index("ix_pseudonym_mappings_pseudonym", table_name="pseudonym_mappings")
    op.drop_table("pseudonym_mappings")
    op.drop_table("ingestion_jobs")
    # La extensión vector se deja: otras migraciones (embeddings) pueden depender de ella.
