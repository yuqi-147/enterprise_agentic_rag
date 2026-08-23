"""会话列表与历史记录的 API Schema。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.chat import ChatCitation, ChatWebSource


class ConversationListItem(BaseModel):
    """侧边栏中展示的一条会话摘要。"""

    model_config = ConfigDict(from_attributes=True)

    conversation_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int = Field(ge=0)


class ConversationListResponse(BaseModel):
    """会话分页列表。"""

    items: list[ConversationListItem]
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1)


class ConversationMessageResponse(BaseModel):
    """恢复前端聊天气泡所需的一条完整消息。"""

    model_config = ConfigDict(from_attributes=True)

    message_id: str
    role: Literal["user", "assistant"]
    content: str
    used_tools: list[str] = Field(default_factory=list)
    citations: list[ChatCitation] = Field(default_factory=list)
    web_sources: list[ChatWebSource] = Field(default_factory=list)
    created_at: datetime


class ConversationHistoryResponse(BaseModel):
    """指定会话的产品侧历史记录。"""

    conversation_id: str
    title: str
    messages: list[ConversationMessageResponse]


class ConversationDeleteResponse(BaseModel):
    """删除会话后的确认信息。"""

    conversation_id: str
    status: Literal["deleted"] = "deleted"
