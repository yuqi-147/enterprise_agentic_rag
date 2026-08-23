"""会话业务服务：保存 UI 历史、提供列表，并与 LangGraph 线程保持同一身份边界。"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.conversation import (
    ConversationMessageRecord,
    ConversationRecord,
)
from app.repositories.conversation_repository import (
    count_conversations_for_user,
    get_conversation_for_user,
    list_conversations_for_user,
    list_messages_for_conversation,
)
from app.schemas.chat import ChatCitation, ChatWebSource
from app.schemas.conversation import (
    ConversationDeleteResponse,
    ConversationHistoryResponse,
    ConversationListItem,
    ConversationListResponse,
    ConversationMessageResponse,
)


class ConversationNotFoundError(LookupError):
    """用户尝试读取或删除不属于自己的会话。"""


def _delete_langgraph_checkpoints(
    session: Session,
    *,
    user_id: str,
    conversation_id: str,
) -> None:
    """清理同一会话的 LangGraph 状态，防止删除后旧上下文被复用。

    Checkpointer 表仅存在于 PostgreSQL 部署；SQLite 本地开发使用内存
    Checkpointer，因此无需、也不能执行这些删除语句。thread_id 中间包含
    department_id，删除时按用户和会话后缀匹配，兼容用户后续被调部门的情况。
    """

    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return

    thread_suffix = f"%:{user_id}:{conversation_id}"
    params = {"thread_suffix": thread_suffix}

    # 子表优先，保证未来为 LangGraph 表补充外键时也能安全删除。
    for table_name in (
        "checkpoint_writes",
        "checkpoint_blobs",
        "checkpoints",
    ):
        session.execute(
            text(
                f"DELETE FROM {table_name} "
                "WHERE thread_id LIKE :thread_suffix"
            ),
            params,
        )


def _make_title(message: str) -> str:
    """使用首个问题生成稳定、紧凑的会话标题。"""

    normalized = " ".join(message.split())
    if not normalized:
        return "新对话"
    return normalized[:48] + ("…" if len(normalized) > 48 else "")


def _serialize_citations(
    citations: list[ChatCitation],
) -> list[dict[str, object]]:
    return [citation.model_dump() for citation in citations]


def _serialize_web_sources(
    web_sources: list[ChatWebSource],
) -> list[dict[str, object]]:
    return [source.model_dump() for source in web_sources]


def record_user_message(
    session: Session,
    *,
    conversation_id: str,
    user_id: str,
    tenant_id: str,
    content: str,
) -> None:
    """创建或更新会话，再写入本轮用户问题。"""

    conversation = get_conversation_for_user(
        session,
        conversation_id=conversation_id,
        user_id=user_id,
    )
    now = datetime.now(timezone.utc)

    if conversation is None:
        conversation = ConversationRecord(
            conversation_id=conversation_id,
            user_id=user_id,
            tenant_id=tenant_id,
            title=_make_title(content),
        )
        session.add(conversation)
        # 先写入父会话，使下一条 conversation_messages 的外键可通过校验。
        # ORM 未声明 relationship 时，不应依赖 flush 顺序的隐式推断。
        session.flush()
    else:
        # 不能让客户端通过复用 ID 把别人的对话写到自己名下。
        conversation.updated_at = now

    session.add(
        ConversationMessageRecord(
            message_id=str(uuid4()),
            conversation_id=conversation_id,
            role="user",
            content=content,
        )
    )
    session.commit()


def record_assistant_message(
    session: Session,
    *,
    conversation_id: str,
    user_id: str,
    content: str,
    used_tools: list[str],
    citations: list[ChatCitation],
    web_sources: list[ChatWebSource],
) -> None:
    """保存完整答案及结构化来源，刷新会话最近活跃时间。"""

    conversation = get_conversation_for_user(
        session,
        conversation_id=conversation_id,
        user_id=user_id,
    )
    if conversation is None:
        raise ConversationNotFoundError("会话不存在或无权写入")

    conversation.updated_at = datetime.now(timezone.utc)
    session.add(
        ConversationMessageRecord(
            message_id=str(uuid4()),
            conversation_id=conversation_id,
            role="assistant",
            content=content,
            used_tools=used_tools,
            citations=_serialize_citations(citations),
            web_sources=_serialize_web_sources(web_sources),
        )
    )
    session.commit()


def get_conversation_list(
    session: Session,
    *,
    user_id: str,
    offset: int,
    limit: int,
) -> ConversationListResponse:
    """返回只属于当前登录用户的会话摘要。"""

    records = list_conversations_for_user(
        session,
        user_id=user_id,
        offset=offset,
        limit=limit,
    )

    # 一次 group by 获取列表中每个会话的消息数，避免 N+1 查询。
    conversation_ids = [record.conversation_id for record in records]
    count_by_id: dict[str, int] = {}
    if conversation_ids:
        statement = (
            select(
                ConversationMessageRecord.conversation_id,
                func.count(),
            )
            .where(
                ConversationMessageRecord.conversation_id.in_(
                    conversation_ids
                )
            )
            .group_by(ConversationMessageRecord.conversation_id)
        )
        count_by_id = {
            str(conversation_id): int(count)
            for conversation_id, count in session.execute(statement)
        }

    return ConversationListResponse(
        items=[
            ConversationListItem(
                conversation_id=record.conversation_id,
                title=record.title,
                created_at=record.created_at,
                updated_at=record.updated_at,
                message_count=count_by_id.get(record.conversation_id, 0),
            )
            for record in records
        ],
        total=count_conversations_for_user(session, user_id=user_id),
        offset=offset,
        limit=limit,
    )


def get_conversation_history(
    session: Session,
    *,
    conversation_id: str,
    user_id: str,
) -> ConversationHistoryResponse:
    """读取一段会话的可展示历史，不依赖 LangGraph 内部存储结构。"""

    conversation = get_conversation_for_user(
        session,
        conversation_id=conversation_id,
        user_id=user_id,
    )
    if conversation is None:
        raise ConversationNotFoundError("会话不存在或无权访问")

    messages = list_messages_for_conversation(
        session,
        conversation_id=conversation_id,
    )
    return ConversationHistoryResponse(
        conversation_id=conversation.conversation_id,
        title=conversation.title,
        messages=[
            ConversationMessageResponse(
                message_id=message.message_id,
                role=message.role,
                content=message.content,
                used_tools=message.used_tools or [],
                citations=message.citations or [],
                web_sources=message.web_sources or [],
                created_at=message.created_at,
            )
            for message in messages
        ],
    )


def delete_conversation(
    session: Session,
    *,
    conversation_id: str,
    user_id: str,
) -> ConversationDeleteResponse:
    """删除产品侧会话及其消息；数据库外键会级联删除消息。"""

    conversation = get_conversation_for_user(
        session,
        conversation_id=conversation_id,
        user_id=user_id,
    )
    if conversation is None:
        raise ConversationNotFoundError("会话不存在或无权删除")

    try:
        _delete_langgraph_checkpoints(
            session,
            user_id=user_id,
            conversation_id=conversation_id,
        )
        session.delete(conversation)
        session.commit()
    except Exception:
        session.rollback()
        raise

    return ConversationDeleteResponse(conversation_id=conversation_id)
