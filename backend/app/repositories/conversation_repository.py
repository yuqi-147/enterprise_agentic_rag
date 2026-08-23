"""会话数据访问层。所有查询都要求 user_id，确保不会跨用户读取历史。"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.conversation import (
    ConversationMessageRecord,
    ConversationRecord,
)


def get_conversation_for_user(
    session: Session,
    *,
    conversation_id: str,
    user_id: str,
) -> ConversationRecord | None:
    """按会话和所属用户查询，避免仅凭 UUID 越权读取。"""

    statement = select(ConversationRecord).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.user_id == user_id,
    )
    return session.scalar(statement)


def list_conversations_for_user(
    session: Session,
    *,
    user_id: str,
    offset: int,
    limit: int,
) -> list[ConversationRecord]:
    """按最近活跃时间分页读取当前用户的会话。"""

    statement = (
        select(ConversationRecord)
        .where(ConversationRecord.user_id == user_id)
        .order_by(ConversationRecord.updated_at.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(session.scalars(statement))


def count_conversations_for_user(session: Session, *, user_id: str) -> int:
    """统计当前用户拥有的会话数量。"""

    statement = (
        select(func.count())
        .select_from(ConversationRecord)
        .where(ConversationRecord.user_id == user_id)
    )
    return int(session.scalar(statement) or 0)


def list_messages_for_conversation(
    session: Session,
    *,
    conversation_id: str,
) -> list[ConversationMessageRecord]:
    """以写入顺序恢复一段会话的可展示消息。"""

    statement = (
        select(ConversationMessageRecord)
        .where(ConversationMessageRecord.conversation_id == conversation_id)
        .order_by(ConversationMessageRecord.created_at.asc())
    )
    return list(session.scalars(statement))
