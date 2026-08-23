"""add conversation history

Revision ID: 9e24a0b4c7d1
Revises: c30878bea796
Create Date: 2026-08-17 09:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9e24a0b4c7d1"
down_revision: Union[str, Sequence[str], None] = "c30878bea796"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create product-facing conversations and their displayable messages."""

    op.create_table(
        "conversations",
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
            name="fk_conversations_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("conversation_id"),
    )
    with op.batch_alter_table("conversations", schema=None) as batch_op:
        batch_op.create_index(
            "ix_conversations_user_updated_at",
            ["user_id", "updated_at"],
            unique=False,
        )
        batch_op.create_index(
            "ix_conversations_tenant_updated_at",
            ["tenant_id", "updated_at"],
            unique=False,
        )

    op.create_table(
        "conversation_messages",
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("used_tools", sa.JSON(), nullable=False),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("web_sources", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.conversation_id"],
            name=(
                "fk_conversation_messages_conversation_id_conversations"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("message_id"),
    )
    with op.batch_alter_table("conversation_messages", schema=None) as batch_op:
        batch_op.create_index(
            "ix_conversation_messages_conversation_created_at",
            ["conversation_id", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    """Remove the UI history tables in reverse dependency order."""

    with op.batch_alter_table("conversation_messages", schema=None) as batch_op:
        batch_op.drop_index(
            "ix_conversation_messages_conversation_created_at"
        )
    op.drop_table("conversation_messages")

    with op.batch_alter_table("conversations", schema=None) as batch_op:
        batch_op.drop_index("ix_conversations_tenant_updated_at")
        batch_op.drop_index("ix_conversations_user_updated_at")
    op.drop_table("conversations")
