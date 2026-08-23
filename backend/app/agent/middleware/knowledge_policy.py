"""企业知识问题的工具调用策略。"""

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import HumanMessage, ToolMessage


# 这些表达通常意味着答案依赖企业私有知识，而不是模型公共知识。
INTERNAL_KNOWLEDGE_MARKERS = (
    "公司",
    "企业",
    "内部",
    "制度",
    "流程",
    "本项目",
    "本系统",
    "这个系统",
    "知识助手",
    "内部文档",
    "项目文档",
)

# 多轮对话中的指代表达，需要结合历史判断其指向的企业对象。
CONTEXT_REFERENCE_MARKERS = (
    "它",
    "这个",
    "该系统",
    "上述",
    "前面",
)


def _tool_name(tool: object) -> str | None:
    """兼容 LangChain Tool 对象与 OpenAI tool schema 两种工具结构。"""

    name = getattr(tool, "name", None)
    if isinstance(name, str):
        return name

    if not isinstance(tool, dict):
        return None

    function = tool.get("function")
    if isinstance(function, dict):
        function_name = function.get("name")
        return function_name if isinstance(function_name, str) else None

    tool_name = tool.get("name")
    return tool_name if isinstance(tool_name, str) else None


def _is_knowledge_base_scope(request: ModelRequest) -> bool:
    """判断当前请求是否由可信后端指定为“仅企业知识库”模式。"""

    runtime = request.runtime
    context = runtime.context if runtime is not None else None
    return getattr(context, "search_scope", "auto") == "knowledge_base"


def _exclude_web_search(request: ModelRequest) -> list[Any]:
    """知识库模式下移除联网工具；权限控制不能只依赖 Prompt。"""

    return [
        tool
        for tool in request.tools
        if _tool_name(tool) != "web_search"
    ]


def _prepare_model_request(request: ModelRequest) -> ModelRequest:
    """需要企业知识且本轮尚未检索时，强制调用知识库工具。"""

    knowledge_base_only = _is_knowledge_base_scope(request)
    allowed_tools = _exclude_web_search(request) if knowledge_base_only else None

    messages = request.messages
    human_indexes = [
        index
        for index, message in enumerate(messages)
        if isinstance(message, HumanMessage)
    ]

    if not human_indexes:
        return request

    last_human_index = human_indexes[-1]
    current_turn_messages = messages[last_human_index:]

    # 工具已经在当前轮返回结果后必须解除强制，否则 Agent 会循环调用工具。
    has_current_knowledge_result = any(
        isinstance(message, ToolMessage)
        and message.name == "knowledge_search"
        for message in current_turn_messages
    )
    if has_current_knowledge_result:
        # 后续模型调用仍不暴露联网工具，避免检索完成后切换到外部网页。
        return (
            request.override(tools=allowed_tools)
            if allowed_tools is not None
            else request
        )

    current_question = messages[last_human_index].content
    question_text = (
        current_question
        if isinstance(current_question, str)
        else str(current_question)
    )

    explicitly_internal = any(
        marker in question_text
        for marker in INTERNAL_KNOWLEDGE_MARKERS
    )
    references_previous_turn = (
        len(human_indexes) > 1
        and any(
            marker in question_text
            for marker in CONTEXT_REFERENCE_MARKERS
        )
    )

    if (
        not knowledge_base_only
        and not explicitly_internal
        and not references_previous_turn
    ):
        return request

    # 企业内部问题强制指定 knowledge_search，避免被其他工具错误分流。
    overrides: dict[str, Any] = {
        "tool_choice": {
            "type": "function",
            "function": {
                "name": "knowledge_search",
            },
        },
    }
    if allowed_tools is not None:
        overrides["tools"] = allowed_tools

    return request.override(**overrides)


class KnowledgeSearchPolicyMiddleware(AgentMiddleware):
    """同步和异步 Agent 共用的企业知识检索策略。"""

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        """支持普通聊天接口使用的同步 Agent 调用。"""

        return handler(_prepare_model_request(request))

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[
            [ModelRequest],
            Awaitable[ModelResponse],
        ],
    ) -> ModelResponse:
        """支持 SSE 接口使用的异步 Agent 调用。"""

        return await handler(_prepare_model_request(request))
