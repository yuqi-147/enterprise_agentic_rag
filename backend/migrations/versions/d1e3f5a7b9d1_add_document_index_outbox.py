"""add transactional outbox for document index dispatch

Revision ID: d1e3f5a7b9d1
Revises: c9dbe3f5a7c9
Create Date: 2026-09-03 10:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d1e3f5a7b9d1"
down_revision: Union[str, Sequence[str], None] = "c9dbe3f5a7c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "outbox_events",
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
        sa.Column("dispatch_attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.document_id"],
            name="fk_outbox_events_document_id_documents", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["document_index_jobs.job_id"],
            name="fk_outbox_events_job_id_document_index_jobs", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("event_id"),
        sa.UniqueConstraint(
            "event_type", "aggregate_type", "aggregate_id",
            name="uq_outbox_events_event_aggregate",
        ),
    )
    op.create_index(
        "ix_outbox_events_status_available", "outbox_events", ["status", "available_at"]
    )
    op.create_index(
        "ix_outbox_events_document_created", "outbox_events", ["document_id", "created_at"]
    )
    op.create_index("ix_outbox_events_job", "outbox_events", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_outbox_events_job", table_name="outbox_events")
    op.drop_index("ix_outbox_events_document_created", table_name="outbox_events")
    op.drop_index("ix_outbox_events_status_available", table_name="outbox_events")
    op.drop_table("outbox_events")
