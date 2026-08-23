from typing import Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """聊天请求。"""

    message: str = Field(min_length=1, max_length=5000)
    # 同一会话的多次请求使用相同 conversation_id
    conversation_id: str = Field(min_length=1, max_length=100)
    # auto 由 Agent 路由；knowledge_base 仅允许使用企业内部知识库。
    search_scope: Literal["auto", "knowledge_base"] = "auto"


class ChatCitation(BaseModel):
    """回答引用来源。"""

    filename: str | None = None
    page_number: int | None = None
    document_id: str | None = None
    chunk_id: str | None = None
    score: float | None = None
    excerpt: str | None = None

class ChatWebSource(BaseModel):
    """联网搜索返回的网页来源。"""

    title: str
    url: str
    snippet: str | None = None
    score: float | None = None
    published_date: str | None = None

class ChatResponse(BaseModel):
    """Agent 最终响应。"""

    answer: str
    used_tools: list[str]
    citations: list[ChatCitation]
    conversation_id: str
    web_sources: list[ChatWebSource] = Field(
        default_factory=list
    )
