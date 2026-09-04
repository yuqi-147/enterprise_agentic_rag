"""bind document index jobs to immutable versions

Revision ID: f6a8c0d2e4f6
Revises: e5f7a9b2c3d4
Create Date: 2026-08-25 14:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6a8c0d2e4f6"
down_revision: Union[str, Sequence[str], None] = "e5f7a9b2c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("document_index_jobs") as batch_op:
        batch_op.add_column(
            sa.Column("version_id", sa.String(length=36), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_document_index_jobs_version_id_document_versions",
            "document_versions",
            ["version_id"],
            ["version_id"],
            ondelete="CASCADE",
        )
        batch_op.create_index(
            "ix_document_index_jobs_version_created_at",
            ["version_id", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("document_index_jobs") as batch_op:
        batch_op.drop_index("ix_document_index_jobs_version_created_at")
        batch_op.drop_constraint(
            "fk_document_index_jobs_version_id_document_versions",
            type_="foreignkey",
        )
        batch_op.drop_column("version_id")
