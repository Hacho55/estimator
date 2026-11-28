"""Unicidad de ``(entity_type, pseudonym)``: dos valores distintos nunca comparten seudónimo.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_pseudonym_entity_pseudonym"


def upgrade() -> None:
    op.create_unique_constraint(CONSTRAINT, "pseudonym_mappings", ["entity_type", "pseudonym"])


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT, "pseudonym_mappings", type_="unique")
