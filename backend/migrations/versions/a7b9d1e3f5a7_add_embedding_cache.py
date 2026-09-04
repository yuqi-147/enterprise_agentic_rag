"""add reusable embedding cache

Revision ID: a7b9d1e3f5a7
Revises: f6a8c0d2e4f6
Create Date: 2026-08-26 09:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7b9d1e3f5a7"
down_revision: Union[str, Sequence[str], None] = "f6a8c0d2e4f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "embedding_cache",
        sa.Column("embedding_model_version", sa.String(length=100), nullable=False),
        sa.Column("normalized_content_hash", sa.String(length=64), nullable=False),
        sa.Column("vector", sa.JSON(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "embedding_model_version",
            "normalized_content_hash",
            name="pk_embedding_cache",
        ),
    )


def downgrade() -> None:
    op.drop_table("embedding_cache")
