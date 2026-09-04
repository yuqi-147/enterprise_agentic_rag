"""add version incremental processing metrics

Revision ID: c9dbe3f5a7c9
Revises: b8cad2e4f6b8
Create Date: 2026-08-26 10:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c9dbe3f5a7c9"
down_revision: Union[str, Sequence[str], None] = "b8cad2e4f6b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("document_versions") as batch_op:
        batch_op.add_column(sa.Column("total_page_count", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("reused_page_count", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("rebuild_page_count", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("document_versions") as batch_op:
        batch_op.drop_column("rebuild_page_count")
        batch_op.drop_column("reused_page_count")
        batch_op.drop_column("total_page_count")
