"""add document page fingerprints

Revision ID: b8cad2e4f6b8
Revises: a7b9d1e3f5a7
Create Date: 2026-08-26 10:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8cad2e4f6b8"
down_revision: Union[str, Sequence[str], None] = "a7b9d1e3f5a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "document_pages",
        sa.Column("page_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("element_count", sa.Integer(), nullable=False),
        sa.Column("parser_version", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"], ["document_versions.version_id"],
            name="fk_document_pages_version_id_document_versions", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("page_id"),
        sa.UniqueConstraint("version_id", "page_number", name="uq_document_pages_version_number"),
    )
    op.create_index(
        "ix_document_pages_version_hash",
        "document_pages",
        ["version_id", "content_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_document_pages_version_hash", table_name="document_pages")
    op.drop_table("document_pages")
