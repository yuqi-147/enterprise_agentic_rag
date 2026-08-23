from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    ToolMessage,
)
from sqlalchemy.orm import Session

from app.agent.agent_graph import get_agent
from app.agent.context import AgentContext
from app.schemas.chat import (
    ChatCitation,
    ChatRequest,
    ChatResponse,
    ChatWebSource,
)
from app.services.conversation_service import (
    record_assistant_message,
    record_user_message,
)
from app.services.citation_service import citations_used_in_answer


def run_chat(
    request: ChatRequest,
    *,
    user_id: str,
    tenant_id: str,
    department_id: str,
    session: Session,
) -> ChatResponse:
    """运行 Agent,并从消息轨迹中提取答案、工具和引用。"""

    # 先保存用户问题：即使模型调用失败，也能在会话列表中看到本次请求。
    record_user_message(
        session,
        conversation_id=request.conversation_id,
        user_id=user_id,
        tenant_id=tenant_id,
        content=request.message,
    )

    # 将用户身份加入会话编号，避免不同用户误用同一份对话历史
    thread_id = (
    f"{tenant_id}:"
    f"{department_id}:"
    f"{user_id}:"
    f"{request.conversation_id}"
    )

    config = {
    "configurable": {
        "thread_id": thread_id,
        }
    }
    result = get_agent().invoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": request.message,
                }
            ]
        },
        config=config,
        # 权限身份通过可信运行时上下文注入工具
        context=AgentContext(
            tenant_id=tenant_id,
            department_id=department_id,
            search_scope=request.search_scope,
        ),
    )

    messages = result["messages"]
    
    # Checkpointer 返回整个会话历史，只处理最后一次用户消息之后的新消息
    human_indexes = [
    index
    for index, message in enumerate(messages)
    if isinstance(message, HumanMessage)
    ]
    if not human_indexes:
    # 没有用户消息，做业务兜底
        last_human_index = -1
    else:
        last_human_index = max(human_indexes)
    

    current_turn_messages = messages[last_human_index + 1:]

    used_tools: list[str] = []
    citations: list[ChatCitation] = []
    seen_chunk_ids: set[str] = set()
    web_sources: list[ChatWebSource] = []
    seen_urls: set[str] = set()

    for message in current_turn_messages:
        if not isinstance(message, ToolMessage):
            continue

        # 记录本次 Agent 实际调用过的工具
        if message.name and message.name not in used_tools:
            used_tools.append(message.name)

        # artifact 是工具返回的结构化数据，不需要解析 LLM 文本
        artifact = message.artifact

        if not isinstance(artifact, dict):
            continue

        # 联网搜索来源和内部文档引用使用不同的数据结构
        if message.name == "web_search":
            for item in artifact.get("results", []):
                url = str(item.get("url") or "")

                # URL 是网页来源的唯一标识，同时过滤无效来源
                if not url or url in seen_urls:
                    continue

                seen_urls.add(url)

                web_sources.append(
                    ChatWebSource(
                        title=str(
                            item.get("title") or "未命名网页"
                        ),
                        url=url,
                        snippet=item.get("content"),
                        score=item.get("score"),
                        published_date=item.get("published_date"),
                    )
                )

            continue

        if message.name != "knowledge_search":
            continue

        for item in artifact.get("results", []):
            chunk_id = item.get("chunk_id")

            # 避免同一个 Chunk 被重复添加到引用列表
            if chunk_id and chunk_id in seen_chunk_ids:
                continue

            if chunk_id:
                seen_chunk_ids.add(chunk_id)

            citations.append(
                ChatCitation(
                    filename=item.get("filename"),
                    page_number=item.get("page_number"),
                    document_id=item.get("document_id"),
                    chunk_id=chunk_id,
                    score=item.get("score"),
                    excerpt=item.get("content"),
                )
            )

    # 取最后一个不再调用工具的 AIMessage 作为最终回答
    final_message = next(
        (
            message
            for message in reversed(current_turn_messages)
            if isinstance(message, AIMessage)
            and not message.tool_calls
        ),
        None,
    )

    if final_message is None:
        raise RuntimeError("Agent 未生成最终回答")

    if not isinstance(final_message.content, str):
        raise RuntimeError("Agent 返回了暂不支持的消息格式")
    
    # 工具调用成功但模型未生成可见正文时，不能返回虚假的 200 成功
    if not final_message.content.strip():
        raise RuntimeError("Agent 生成的最终回答为空")

    # verify_citation 已判定内部证据不足时，不把低分检索片段作为“引用”返回。
    if final_message.response_metadata.get("citation_verified") is False:
        citations = []
    else:
        # 来源列表只保留回答中实际标记过的证据，建立“事实 → 证据片段”的关系。
        citations = citations_used_in_answer(
            final_message.content,
            citations,
        )

    response = ChatResponse(
        conversation_id=request.conversation_id,
        answer=final_message.content.strip(),
        used_tools=used_tools,
        citations=citations,
        web_sources=web_sources,
    )

    # UI 侧保存结构化来源；LangGraph Checkpointer 仍只负责 Agent 状态。
    record_assistant_message(
        session,
        conversation_id=request.conversation_id,
        user_id=user_id,
        content=response.answer,
        used_tools=response.used_tools,
        citations=response.citations,
        web_sources=response.web_sources,
    )
    return response
