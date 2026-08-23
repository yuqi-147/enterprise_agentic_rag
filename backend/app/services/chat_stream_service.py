"""智能问答的 SSE 流式响应服务。"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import ToolMessage

from app.agent.agent_graph import get_agent
from app.agent.context import AgentContext
from app.db.session import SessionLocal
from app.schemas.chat import ChatCitation, ChatRequest, ChatWebSource
from app.services.citation_service import citations_used_in_answer
from app.services.conversation_service import (
    record_assistant_message,
    record_user_message,
)


def _format_sse(event: str, data: dict[str, Any]) -> str:
    """将事件名称和数据编码为标准 SSE 文本。"""

    payload = json.dumps(data, ensure_ascii=False)

    return (
        f"event: {event}\n"
        f"data: {payload}\n\n"
    )


def _record_stream_user_message(
    *,
    conversation_id: str,
    user_id: str,
    tenant_id: str,
    content: str,
) -> None:
    """SSE 没有请求级同步 Session，因此在独立短事务中记录提问。"""

    session = SessionLocal()
    try:
        record_user_message(
            session,
            conversation_id=conversation_id,
            user_id=user_id,
            tenant_id=tenant_id,
            content=content,
        )
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _record_stream_assistant_message(
    *,
    conversation_id: str,
    user_id: str,
    content: str,
    used_tools: list[str],
    citations: list[dict[str, Any]],
    web_sources: list[dict[str, Any]],
) -> None:
    """在流结束后保存完整回答和来源，供刷新页面后的会话恢复使用。"""

    session = SessionLocal()
    try:
        record_assistant_message(
            session,
            conversation_id=conversation_id,
            user_id=user_id,
            content=content,
            used_tools=used_tools,
            citations=[ChatCitation.model_validate(item) for item in citations],
            web_sources=[
                ChatWebSource.model_validate(item)
                for item in web_sources
            ],
        )
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def stream_chat(
    request: ChatRequest,
    *,
    user_id: str,
    tenant_id: str,
    department_id: str,
) -> AsyncIterator[str]:
    """运行 Agent,并依次输出状态、Token、引用和完成事件。"""

    # 身份信息加入线程编号，防止不同用户共享同名会话历史。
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

    # 这些集合必须在请求内部创建，避免不同请求之间共享来源数据。
    seen_chunk_ids: set[str] = set()
    seen_urls: set[str] = set()
    citations: list[dict[str, Any]] = []
    web_sources: list[dict[str, Any]] = []
    used_tools: list[str] = []
    answer_parts: list[str] = []

    # 在返回第一个 SSE 事件前写入问题，前端随即就可以看到新的会话条目。
    await asyncio.to_thread(
        _record_stream_user_message,
        conversation_id=request.conversation_id,
        user_id=user_id,
        tenant_id=tenant_id,
        content=request.message,
    )

    yield _format_sse(
        "status",
        {
            "stage": "agent_start",
            "message": (
                "正在检索企业知识库"
                if request.search_scope == "knowledge_base"
                else "正在分析问题"
            ),
        },
    )

    try:
        # 流式链路使用 AsyncPostgresSaver，避免同步 Checkpointer 阻塞事件循环。
        async for stream_mode, payload in get_agent("async").astream(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": request.message,
                    }
                ]
            },
            config=config,
            context=AgentContext(
                tenant_id=tenant_id,
                department_id=department_id,
                search_scope=request.search_scope,
            ),
            # ToolMessage 仍通过 messages 取得 artifact；最终 Token 由显式生成节点通过
            # custom writer 发送，避免对模型流事件和最终 AIMessage 重复输出。
            stream_mode=["messages", "custom"],
        ):
            if stream_mode == "custom":
                if not isinstance(payload, dict):
                    continue

                if payload.get("event") == "citation_rejected":
                    citations.clear()
                    continue

                if payload.get("event") != "token":
                    continue

                content = payload.get("content")
                if not isinstance(content, str) or not content:
                    continue

                answer_parts.append(content)
                yield _format_sse("token", {"content": content})
                continue

            # messages 模式始终返回 (message, metadata)。忽略 LLM token，避免与
            # generate_answer_async 的 custom token 重复；只消费工具的结构化 artifact。
            if not isinstance(payload, tuple) or len(payload) != 2:
                continue
            message, _metadata = payload

            # 工具执行结束后，从 artifact 中提取可信的结构化来源。
            if isinstance(message, ToolMessage):
                if message.name and message.name not in used_tools:
                    used_tools.append(message.name)

                artifact = message.artifact

                if not isinstance(artifact, dict):
                    continue

                results = artifact.get("results", [])

                if not isinstance(results, list):
                    continue

                if message.name == "web_search":
                    for item in results:
                        if not isinstance(item, dict):
                            continue

                        url = str(item.get("url") or "")

                        if not url or url in seen_urls:
                            continue

                        seen_urls.add(url)
                        web_sources.append(
                            {
                                "title": str(
                                    item.get("title") or "未命名网页"
                                ),
                                "url": url,
                                "snippet": item.get("content"),
                                "score": item.get("score"),
                                "published_date": item.get(
                                    "published_date"
                                ),
                            }
                        )

                    yield _format_sse(
                        "status",
                        {
                            "stage": "web_searched",
                            "message": "互联网搜索完成",
                        },
                    )
                    continue

                if message.name != "knowledge_search":
                    continue

                for item in results:
                    if not isinstance(item, dict):
                        continue

                    chunk_id_value = item.get("chunk_id")
                    chunk_id = (
                        str(chunk_id_value)
                        if chunk_id_value
                        else None
                    )

                    if chunk_id and chunk_id in seen_chunk_ids:
                        continue

                    if chunk_id:
                        seen_chunk_ids.add(chunk_id)

                    citations.append(
                        {
                            "filename": item.get("filename"),
                            "page_number": item.get("page_number"),
                            "document_id": item.get("document_id"),
                            "chunk_id": chunk_id,
                            "score": item.get("score"),
                            "excerpt": item.get("content"),
                        }
                    )

                yield _format_sse(
                    "status",
                    {
                        "stage": "knowledge_retrieved",
                        "message": "知识库检索完成",
                    },
                )
                continue


        answer = "".join(answer_parts).strip()
        if not answer:
            raise RuntimeError("Agent 生成的最终回答为空")

        citations = [
            citation.model_dump()
            for citation in citations_used_in_answer(
                answer,
                [ChatCitation.model_validate(item) for item in citations],
            )
        ]

        # 使用独立线程执行同步 ORM 写入，不阻塞 SSE 所在的事件循环。
        await asyncio.to_thread(
            _record_stream_assistant_message,
            conversation_id=request.conversation_id,
            user_id=user_id,
            content=answer,
            used_tools=used_tools,
            citations=citations,
            web_sources=web_sources,
        )

        # 正文结束后统一发送来源，便于前端渲染来源卡片。
        yield _format_sse(
            "citations",
            {
                "items": citations,
            },
        )
        yield _format_sse(
            "web_sources",
            {
                "items": web_sources,
            },
        )
        yield _format_sse(
            "done",
            {
                "conversation_id": request.conversation_id,
            },
        )

    except Exception as error:
        # 当前开发阶段返回 detail 便于排查，生产环境应改为仅记录服务端日志。
        yield _format_sse(
            "error",
            {
                "message": "智能问答执行失败",
                "detail": str(error),
            },
        )
