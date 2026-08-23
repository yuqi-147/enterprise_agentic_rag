"""add document index jobs

Revision ID: b7d1e4a3c902
Revises: 9e24a0b4c7d1
Create Date: 2026-08-22 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7d1e4a3c902"
down_revision: Union[str, Sequence[str], None] = "9e24a0b4c7d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the durable task table used by asynchronous indexing."""

    op.create_table(
        "document_index_jobs",
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("stage", sa.String(length=30), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.document_id"],
            name="fk_document_index_jobs_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint("celery_task_id"),
    )
    with op.batch_alter_table("document_index_jobs", schema=None) as batch_op:
        batch_op.create_index(
            "ix_document_index_jobs_document_created_at",
            ["document_id", "created_at"],
            unique=False,
        )
        batch_op.create_index(
            "ix_document_index_jobs_status_created_at",
            ["status", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    """Remove the asynchronous-indexing task table."""

    with op.batch_alter_table("document_index_jobs", schema=None) as batch_op:
        batch_op.drop_index("ix_document_index_jobs_status_created_at")
        batch_op.drop_index("ix_document_index_jobs_document_created_at")
    op.drop_table("document_index_jobs")
