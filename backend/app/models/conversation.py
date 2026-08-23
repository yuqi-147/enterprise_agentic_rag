"""面向产品界面的会话与消息持久化模型。

LangGraph Checkpointer 保存的是 Agent 的执行状态；本模块保存可供前端查询、
审计和管理的业务会话记录。两者职责分开，避免将工作流内部结构直接暴露给界面。
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class ConversationRecord(Base):
    """用户拥有的一段企业知识助手会话。"""

    __tablename__ = "conversations"

    # 前端生成的 conversation_id 同时也是 LangGraph thread_id 的后缀。
    conversation_id: Mapped[str] = mapped_column(
        String(100),
        primary_key=True,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "users.user_id",
            name="fk_conversations_user_id_users",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    tenant_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        # 会话列表按“当前用户 + 最近更新”读取，避免扫描其他用户数据。
        Index("ix_conversations_user_updated_at", "user_id", "updated_at"),
        Index("ix_conversations_tenant_updated_at", "tenant_id", "updated_at"),
    )


class ConversationMessageRecord(Base):
    """可用于恢复前端聊天界面的业务消息。"""

    __tablename__ = "conversation_messages"

    message_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    conversation_id: Mapped[str] = mapped_column(
        String(100),
        ForeignKey(
            "conversations.conversation_id",
            name="fk_conversation_messages_conversation_id_conversations",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    # 当前仅保存 user / assistant 两类可展示消息，工具过程保留在 LangSmith。
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    used_tools: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    citations: Mapped[list[dict[str, object]]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    web_sources: Mapped[list[dict[str, object]]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index(
            "ix_conversation_messages_conversation_created_at",
            "conversation_id",
            "created_at",
        ),
    )
