"""显式编排企业 Agentic RAG 工作流。

LangChain 负责模型与工具组件；本模块用 LangGraph 将查询改写、权限边界、
工具路由、检索质量评估和引用校验固定为可审计的状态图。
"""

import asyncio
import json
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime

from app.agent.context import AgentContext
from app.agent.tools.calculator import calculator
from app.agent.tools.knowledge_search import knowledge_search
from app.agent.tools.web_search import web_search, web_search_available
from app.core.config import get_settings
from app.llm.chat_model import get_chat_model
from app.services.table_analysis_service import compute_retrieved_table_value


# 初始检索外仅允许一次查询扩展，避免低质量检索导致无限循环和额外 Token 成本。
MAX_RETRIEVAL_RETRIES = 1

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
    "项目",
    "文档",
)
CONTEXT_REFERENCE_MARKERS = ("它", "这个", "该系统", "上述", "前面")
WEB_SEARCH_MARKERS = ("最新", "今天", "近期", "实时", "新闻", "当前", "天气")
CALCULATOR_MARKERS = ("多少", "合计", "折扣", "比例", "平均", "加", "减", "乘", "除", "+", "-", "*", "/")


class EnterpriseAgentState(TypedDict, total=False):
    """工作流状态；messages 由 LangGraph 追加并由 Checkpointer 持久化。"""

    messages: Annotated[list[AnyMessage], add_messages]
    original_query: str
    rewritten_query: str
    tool_route: Literal["knowledge_search", "web_search", "calculator", "direct"]
    requires_internal_evidence: bool
    web_search_allowed: bool
    retry_count: int
    retrieval_reliable: bool
    retrieval_top_score: float | None
    conversation_summary: str
    summarized_message_count: int
    table_computation: dict[str, Any] | None


def _message_text(message: AnyMessage) -> str:
    """将 LangChain 的多种 message content 形态统一为可供提示词使用的文本。"""

    return message.content if isinstance(message.content, str) else str(message.content)


def _last_human_query(messages: list[AnyMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return _message_text(message).strip()
    raise ValueError("工作流未收到用户消息")


def _current_turn_messages(messages: list[AnyMessage]) -> list[AnyMessage]:
    """只向回答节点提供当前轮工具结果，避免把旧检索结果当作当前证据。"""

    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index:]
    return messages


def _plain_conversation_messages(messages: list[AnyMessage]) -> list[AnyMessage]:
    """只保留用户与可见助手消息，工具调用不进入长期会话记忆。"""

    return [
        message
        for message in messages
        if isinstance(message, HumanMessage)
        or (isinstance(message, AIMessage) and not message.tool_calls)
    ]


def _format_conversation(messages: list[AnyMessage]) -> str:
    history: list[str] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            history.append(f"用户：{_message_text(message)}")
        elif isinstance(message, AIMessage) and not message.tool_calls:
            history.append(f"助手：{_message_text(message)}")
    return "\n".join(history)


def _conversation_for_rewrite(state: EnterpriseAgentState) -> str:
    """向查询改写器提供已压缩记忆和未压缩的最近消息。"""

    messages = state["messages"]
    # 最后一条是本轮问题，不应同时成为“历史”。
    history = _plain_conversation_messages(messages[:-1])
    recent_count = get_settings().conversation_memory_recent_messages
    recent_history = _format_conversation(history[-recent_count:]) or "（无历史对话）"
    summary = str(state.get("conversation_summary") or "").strip()
    if not summary:
        return f"最近对话：\n{recent_history}"
    return f"已压缩的早期记忆：\n{summary}\n\n最近对话：\n{recent_history}"


def refresh_conversation_memory(state: EnterpriseAgentState) -> dict[str, object]:
    """将超出窗口的旧会话压缩为可持续更新的事实摘要。"""

    history = _plain_conversation_messages(state["messages"][:-1])
    settings = get_settings()
    compress_until = max(0, len(history) - settings.conversation_memory_recent_messages)
    summarized_count = int(state.get("summarized_message_count") or 0)
    if compress_until <= summarized_count:
        return {}

    new_history = _format_conversation(history[summarized_count:compress_until])
    old_summary = str(state.get("conversation_summary") or "（无）")
    try:
        response = get_chat_model().invoke(
            [
                SystemMessage(
                    content=(
                        "你是会话记忆压缩器。将旧摘要与新增会话合并成简洁、准确的"
                        "长期记忆，保留用户目标、已确认事实、约束、待办与关键术语。"
                        "不要编造；不要保留寒暄、工具调用过程或逐字对话。只输出摘要正文。"
                    )
                ),
                HumanMessage(
                    content=(
                        f"旧摘要：\n{old_summary}\n\n新增会话：\n{new_history}\n\n"
                        f"请控制在 {settings.conversation_memory_summary_max_chars} 个字符以内。"
                    )
                ),
            ]
        )
    except Exception:
        # 摘要只是节省上下文的优化，服务降级时不能阻断正常会话。
        return {}
    summary = _clean_model_text(response.content, old_summary)
    return {
        "conversation_summary": summary[: settings.conversation_memory_summary_max_chars],
        "summarized_message_count": compress_until,
    }


async def refresh_conversation_memory_async(
    state: EnterpriseAgentState,
) -> dict[str, object]:
    """SSE 版本的长期记忆压缩，避免阻塞事件循环。"""

    history = _plain_conversation_messages(state["messages"][:-1])
    settings = get_settings()
    compress_until = max(0, len(history) - settings.conversation_memory_recent_messages)
    summarized_count = int(state.get("summarized_message_count") or 0)
    if compress_until <= summarized_count:
        return {}

    new_history = _format_conversation(history[summarized_count:compress_until])
    old_summary = str(state.get("conversation_summary") or "（无）")
    try:
        response = await get_chat_model().ainvoke(
            [
                SystemMessage(
                    content=(
                        "你是会话记忆压缩器。将旧摘要与新增会话合并成简洁、准确的"
                        "长期记忆，保留用户目标、已确认事实、约束、待办与关键术语。"
                        "不要编造；不要保留寒暄、工具调用过程或逐字对话。只输出摘要正文。"
                    )
                ),
                HumanMessage(
                    content=(
                        f"旧摘要：\n{old_summary}\n\n新增会话：\n{new_history}\n\n"
                        f"请控制在 {settings.conversation_memory_summary_max_chars} 个字符以内。"
                    )
                ),
            ]
        )
    except Exception:
        return {}
    summary = _clean_model_text(response.content, old_summary)
    return {
        "conversation_summary": summary[: settings.conversation_memory_summary_max_chars],
        "summarized_message_count": compress_until,
    }


def _previous_human_query(messages: list[AnyMessage]) -> str | None:
    """返回当前问题之前的最近一条用户问题，作为指代消解的确定性兜底。"""

    human_messages = [
        _message_text(message).strip()
        for message in messages
        if isinstance(message, HumanMessage)
    ]
    return human_messages[-2] if len(human_messages) >= 2 else None


def _has_context_reference(query: str) -> bool:
    return any(marker in query for marker in CONTEXT_REFERENCE_MARKERS)


def _preserve_context_for_retrieval(
    *,
    original_query: str,
    rewritten_query: str,
    messages: list[AnyMessage],
) -> str:
    """即使改写模型遗漏主体，也让“它”等追问携带上文主题进入检索。"""

    if not _has_context_reference(original_query):
        return rewritten_query

    previous_query = _previous_human_query(messages)
    if not previous_query:
        return rewritten_query

    return f"{rewritten_query}；上文主题：{previous_query[:1000]}"


def _clean_model_text(content: object, fallback: str) -> str:
    text = content if isinstance(content, str) else str(content)
    text = text.strip()
    return text or fallback


def rewrite_query(state: EnterpriseAgentState) -> dict[str, object]:
    """将依赖会话上下文的提问改写为检索可用的独立问题。"""

    original_query = _last_human_query(state["messages"])
    response = get_chat_model().invoke(
        [
            SystemMessage(
                content=(
                    "你是企业检索查询改写器。结合历史对话，将最后一个问题改写成"
                    "不依赖指代词的独立检索问题。只输出改写后的问题；若无需改写，"
                    "原样输出。不要回答问题，不要补充未在历史中出现的事实。"
                )
            ),
            HumanMessage(
                content=(
                    f"历史对话：\n{_conversation_for_rewrite(state)}\n\n"
                    f"最后问题：{original_query}"
                )
            ),
        ]
    )
    return {
        "original_query": original_query,
        "rewritten_query": _preserve_context_for_retrieval(
            original_query=original_query,
            rewritten_query=_clean_model_text(response.content, original_query),
            messages=state["messages"],
        ),
        "retry_count": 0,
        "retrieval_reliable": False,
        "retrieval_top_score": None,
    }


async def rewrite_query_async(state: EnterpriseAgentState) -> dict[str, object]:
    """异步版本，供 SSE 工作流使用。"""

    original_query = _last_human_query(state["messages"])
    response = await get_chat_model().ainvoke(
        [
            SystemMessage(
                content=(
                    "你是企业检索查询改写器。结合历史对话，将最后一个问题改写成"
                    "不依赖指代词的独立检索问题。只输出改写后的问题；若无需改写，"
                    "原样输出。不要回答问题，不要补充未在历史中出现的事实。"
                )
            ),
            HumanMessage(
                content=(
                    f"历史对话：\n{_conversation_for_rewrite(state)}\n\n"
                    f"最后问题：{original_query}"
                )
            ),
        ]
    )
    return {
        "original_query": original_query,
        "rewritten_query": _preserve_context_for_retrieval(
            original_query=original_query,
            rewritten_query=_clean_model_text(response.content, original_query),
            messages=state["messages"],
        ),
        "retry_count": 0,
        "retrieval_reliable": False,
        "retrieval_top_score": None,
    }


def authorize(state: EnterpriseAgentState, runtime: Runtime[AgentContext]) -> dict[str, object]:
    """在路由前固化可信后端传入的权限与联网边界。"""

    context = runtime.context
    if not context.tenant_id or not context.department_id:
        raise PermissionError("缺少可信的租户或部门身份，不能执行知识检索")

    # knowledge_base 模式是后端校验后的策略，不让模型决定是否绕过该边界。
    return {
        "web_search_allowed": (
            context.search_scope != "knowledge_base"
            and web_search_available()
        )
    }


def route(state: EnterpriseAgentState, runtime: Runtime[AgentContext]) -> dict[str, object]:
    """确定性地选择单条工具路径，企业问题优先进入受权限保护的检索。"""

    query = state["rewritten_query"]
    original_query = state.get("original_query", query)
    route_text = f"{original_query}\n{query}"
    context = runtime.context
    messages = state["messages"]
    has_history = sum(isinstance(item, HumanMessage) for item in messages) > 1
    last_human_index = max(
        index
        for index, item in enumerate(messages)
        if isinstance(item, HumanMessage)
    )
    has_prior_knowledge_result = any(
        isinstance(item, ToolMessage) and item.name == "knowledge_search"
        for item in messages[:last_human_index]
    )
    requires_internal_evidence = (
        context.search_scope == "knowledge_base"
        or any(marker in route_text for marker in INTERNAL_KNOWLEDGE_MARKERS)
        or (has_history and _has_context_reference(original_query))
        or (has_history and has_prior_knowledge_result)
    )

    if requires_internal_evidence:
        tool_route: Literal["knowledge_search", "web_search", "calculator", "direct"] = "knowledge_search"
    elif state.get("web_search_allowed", True) and any(
        marker in query for marker in WEB_SEARCH_MARKERS
    ):
        tool_route = "web_search"
    elif any(marker in query for marker in CALCULATOR_MARKERS) and any(
        character.isdigit() for character in query
    ):
        tool_route = "calculator"
    else:
        tool_route = "direct"

    return {
        "tool_route": tool_route,
        "requires_internal_evidence": requires_internal_evidence,
    }


def _tool_call_message(name: str, query: str, call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": name,
                "args": {"query": query},
                "id": call_id,
                "type": "tool_call",
            }
        ],
    )


def prepare_knowledge_search(state: EnterpriseAgentState) -> dict[str, object]:
    """构造确定性的知识检索工具调用，身份仍由 ToolRuntime 注入。"""

    return {
        "messages": [
            _tool_call_message(
                "knowledge_search",
                state["rewritten_query"],
                f"knowledge-search-{state.get('retry_count', 0)}",
            )
        ]
    }


def prepare_web_search(state: EnterpriseAgentState) -> dict[str, object]:
    return {
        "messages": [
            _tool_call_message("web_search", state["rewritten_query"], "web-search-0")
        ]
    }


def prepare_calculator(state: EnterpriseAgentState) -> dict[str, object]:
    """使用模型仅提取计算参数，再交由确定性 calculator 执行。"""

    model = get_chat_model().bind_tools([calculator], tool_choice="calculator")
    response = model.invoke(
        [
            SystemMessage(content="从用户问题中提取计算参数并调用 calculator；不要解释。"),
            HumanMessage(content=state["rewritten_query"]),
        ]
    )
    if response.tool_calls:
        return {"messages": [response]}

    # 不能可靠解析参数时，不虚构计算结果；生成节点会向用户说明限制。
    return {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "calculator",
                        "args": {"left": 0, "operation": "add", "right": 0},
                        "id": "calculator-unavailable",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    }


async def prepare_calculator_async(state: EnterpriseAgentState) -> dict[str, object]:
    """异步提取计算参数，避免阻塞 SSE 事件循环。"""

    model = get_chat_model().bind_tools([calculator], tool_choice="calculator")
    response = await model.ainvoke(
        [
            SystemMessage(content="从用户问题中提取计算参数并调用 calculator；不要解释。"),
            HumanMessage(content=state["rewritten_query"]),
        ]
    )
    if response.tool_calls:
        return {"messages": [response]}
    return {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "calculator",
                        "args": {"left": 0, "operation": "add", "right": 0},
                        "id": "calculator-unavailable",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    }


def evaluate_retrieval(state: EnterpriseAgentState) -> dict[str, object]:
    """根据最新一次检索的最高分和结果数判断证据是否可靠。"""

    artifact: dict[str, Any] | None = None
    for message in reversed(_current_turn_messages(state["messages"])):
        if isinstance(message, ToolMessage) and message.name == "knowledge_search":
            artifact = message.artifact if isinstance(message.artifact, dict) else None
            break

    results = artifact.get("results", []) if artifact else []
    scores: list[float] = []
    if isinstance(results, list):
        for result in results:
            if not isinstance(result, dict):
                continue
            try:
                scores.append(float(result["score"]))
            except (KeyError, TypeError, ValueError):
                continue

    top_score = max(scores) if scores else None
    threshold = get_settings().agent_retrieval_confidence_threshold
    return {
        "retrieval_top_score": top_score,
        "retrieval_reliable": top_score is not None and top_score >= threshold,
    }


def analyze_table_computation(
    state: EnterpriseAgentState,
    runtime: Runtime[AgentContext],
) -> dict[str, object]:
    """仅在可靠检索结果中发现表格 Child 时运行受控数值计算。"""

    artifact: dict[str, Any] | None = None
    for message in reversed(_current_turn_messages(state["messages"])):
        if isinstance(message, ToolMessage) and message.name == "knowledge_search":
            artifact = message.artifact if isinstance(message.artifact, dict) else None
            break
    results = artifact.get("results", []) if artifact else []
    if not isinstance(results, list):
        return {"table_computation": None}
    element_ids = [
        str(item["element_id"])
        for item in results
        if isinstance(item, dict)
        and item.get("element_id")
        and item.get("chunk_type") == "table_row_group"
    ]
    evidence_ids = [
        str(item["chunk_id"])
        for item in results
        if isinstance(item, dict) and item.get("chunk_id")
    ]
    computation = compute_retrieved_table_value(
        query=state["rewritten_query"],
        tenant_id=runtime.context.tenant_id,
        candidate_element_ids=element_ids,
        evidence_chunk_ids=evidence_ids,
    )
    return {"table_computation": computation}


async def analyze_table_computation_async(
    state: EnterpriseAgentState,
    runtime: Runtime[AgentContext],
) -> dict[str, object]:
    return await asyncio.to_thread(analyze_table_computation, state, runtime)


def retry_query(state: EnterpriseAgentState) -> dict[str, object]:
    """对低质量企业检索做一次受限的查询扩展。"""

    query = state["rewritten_query"]
    response = get_chat_model().invoke(
        [
            SystemMessage(
                content=(
                    "你是企业知识库检索优化器。将问题扩展为更精确的关键词查询，"
                    "保留已知实体，不要回答问题，不要添加未知事实。只输出一个查询。"
                )
            ),
            HumanMessage(content=query),
        ]
    )
    return {
        "rewritten_query": _clean_model_text(response.content, query),
        "retry_count": state.get("retry_count", 0) + 1,
    }


async def retry_query_async(state: EnterpriseAgentState) -> dict[str, object]:
    """SSE 链路中的单次异步检索重试。"""

    query = state["rewritten_query"]
    response = await get_chat_model().ainvoke(
        [
            SystemMessage(
                content=(
                    "你是企业知识库检索优化器。将问题扩展为更精确的关键词查询，"
                    "保留已知实体，不要回答问题，不要添加未知事实。只输出一个查询。"
                )
            ),
            HumanMessage(content=query),
        ]
    )
    return {
        "rewritten_query": _clean_model_text(response.content, query),
        "retry_count": state.get("retry_count", 0) + 1,
    }


def generate_answer(state: EnterpriseAgentState) -> dict[str, object]:
    """基于当前轮工具结果生成答案；内部事实只能使用本轮内部检索证据。"""

    evidence_instruction = (
        "这是企业内部问题。只可依据当前轮 knowledge_search 的结果回答；"
        "每个能由内部证据验证的具体事实后，必须紧跟使用该证据的"
        " `【引用:Chunk ID】` 标记；Chunk ID 必须逐字使用检索结果中的“证据标识”，"
        "不能编造，也不能引用不支持该事实的片段。一个事实可使用多个标记。"
        "除上述标记外，正文不要输出文件名、页码或来源列表。"
        if state.get("requires_internal_evidence")
        else "如使用工具结果，请忠实说明其来源；不要将网页资料称作内部资料。"
    )
    table_context = state.get("table_computation")
    calculation_instruction = (
        "\n本轮受控表格计算结果如下（它由程序而非模型完成）。如用于回答，"
        "必须忠实使用 value 与 matched_rows，且引用 evidence_chunk_ids 中对应的 Chunk ID：\n"
        + json.dumps(table_context, ensure_ascii=False)
        if table_context
        else ""
    )
    response = get_chat_model().invoke(
        [
            SystemMessage(
                content=(
                    "你是企业知识库智能助手。" + evidence_instruction + calculation_instruction +
                    "若证据不足，明确说明未找到可靠依据，绝不猜测或编造。"
                )
            ),
            *_current_turn_messages(state["messages"]),
        ]
    )
    return {"messages": [AIMessage(content=_clean_model_text(response.content, "未能生成回答。"))]}


async def generate_answer_async(
    state: EnterpriseAgentState,
    runtime: Runtime[AgentContext],
) -> dict[str, object]:
    """生成 SSE Token，并将最终文本写回状态供会话持久化和核验使用。"""

    evidence_instruction = (
        "这是企业内部问题。只可依据当前轮 knowledge_search 的结果回答；"
        "每个能由内部证据验证的具体事实后，必须紧跟使用该证据的"
        " `【引用:Chunk ID】` 标记；Chunk ID 必须逐字使用检索结果中的“证据标识”，"
        "不能编造，也不能引用不支持该事实的片段。一个事实可使用多个标记。"
        "除上述标记外，正文不要输出文件名、页码或来源列表。"
        if state.get("requires_internal_evidence")
        else "如使用工具结果，请忠实说明其来源；不要将网页资料称作内部资料。"
    )
    table_context = state.get("table_computation")
    calculation_instruction = (
        "\n本轮受控表格计算结果如下（它由程序而非模型完成）。如用于回答，"
        "必须忠实使用 value 与 matched_rows，且引用 evidence_chunk_ids 中对应的 Chunk ID：\n"
        + json.dumps(table_context, ensure_ascii=False)
        if table_context
        else ""
    )
    parts: list[str] = []
    async for chunk in get_chat_model().astream(
        [
            SystemMessage(
                content=(
                    "你是企业知识库智能助手。" + evidence_instruction + calculation_instruction +
                    "若证据不足，明确说明未找到可靠依据，绝不猜测或编造。"
                )
            ),
            *_current_turn_messages(state["messages"]),
        ]
    ):
        content = chunk.content
        if isinstance(content, str) and content:
            parts.append(content)
            runtime.stream_writer({"event": "token", "content": content})

    return {"messages": [AIMessage(content="".join(parts).strip() or "未能生成回答。")]} 


def verify_citation(state: EnterpriseAgentState) -> dict[str, object]:
    """没有达到阈值的内部证据时，以拒答覆盖模型的潜在幻觉回答。"""

    if state.get("requires_internal_evidence") and not state.get("retrieval_reliable"):
        return {
            "messages": [
                AIMessage(
                    content=(
                        "抱歉，我在您当前权限可访问的内部知识库中未找到足够可靠的依据，"
                        "因此不能对此作答。"
                    ),
                    response_metadata={"citation_verified": False},
                )
            ]
        }
    return {}


async def verify_citation_async(
    state: EnterpriseAgentState,
    runtime: Runtime[AgentContext],
) -> dict[str, object]:
    """SSE 链路在拒答时同时发送安全正文，并清空此前收集的低质量来源。"""

    if not state.get("requires_internal_evidence") or state.get("retrieval_reliable"):
        return {}

    answer = (
        "抱歉，我在您当前权限可访问的内部知识库中未找到足够可靠的依据，"
        "因此不能对此作答。"
    )
    runtime.stream_writer({"event": "citation_rejected"})
    runtime.stream_writer({"event": "token", "content": answer})
    return {
        "messages": [
            AIMessage(
                content=answer,
                response_metadata={"citation_verified": False},
            )
        ]
    }


def finalize(_: EnterpriseAgentState) -> dict[str, object]:
    """显式终止节点，为后续审计、指标记录或人工复核预留位置。"""

    return {}


def _route_target(state: EnterpriseAgentState) -> str:
    return state["tool_route"]


def _after_retrieval(state: EnterpriseAgentState) -> str:
    if not state.get("retrieval_reliable") and state.get("retry_count", 0) < MAX_RETRIEVAL_RETRIES:
        return "retry_query"
    if not state.get("retrieval_reliable"):
        return "verify_citation"
    return "analyze_table_computation"


def build_explicit_agent_graph(
    *,
    checkpointer: object,
    execution_mode: Literal["sync", "async"] = "sync",
):
    """编译可持久化的显式 LangGraph 工作流。"""

    workflow = StateGraph(EnterpriseAgentState, context_schema=AgentContext)
    is_async = execution_mode == "async"
    workflow.add_node(
        "refresh_conversation_memory",
        refresh_conversation_memory_async if is_async else refresh_conversation_memory,
    )
    workflow.add_node("rewrite_query", rewrite_query_async if is_async else rewrite_query)
    workflow.add_node("authorize", authorize)
    workflow.add_node("route", route)
    workflow.add_node("prepare_knowledge_search", prepare_knowledge_search)
    workflow.add_node("knowledge_search", ToolNode([knowledge_search]))
    workflow.add_node("evaluate_retrieval", evaluate_retrieval)
    workflow.add_node(
        "analyze_table_computation",
        analyze_table_computation_async if is_async else analyze_table_computation,
    )
    workflow.add_node("retry_query", retry_query_async if is_async else retry_query)
    workflow.add_node("prepare_web_search", prepare_web_search)
    workflow.add_node("web_search", ToolNode([web_search]))
    workflow.add_node(
        "prepare_calculator",
        prepare_calculator_async if is_async else prepare_calculator,
    )
    workflow.add_node("calculator", ToolNode([calculator]))
    workflow.add_node("generate_answer", generate_answer_async if is_async else generate_answer)
    workflow.add_node(
        "verify_citation",
        verify_citation_async if is_async else verify_citation,
    )
    workflow.add_node("finalize", finalize)

    workflow.add_edge(START, "refresh_conversation_memory")
    workflow.add_edge("refresh_conversation_memory", "rewrite_query")
    workflow.add_edge("rewrite_query", "authorize")
    workflow.add_edge("authorize", "route")
    workflow.add_conditional_edges(
        "route",
        _route_target,
        {
            "knowledge_search": "prepare_knowledge_search",
            "web_search": "prepare_web_search",
            "calculator": "prepare_calculator",
            "direct": "generate_answer",
        },
    )
    workflow.add_edge("prepare_knowledge_search", "knowledge_search")
    workflow.add_edge("knowledge_search", "evaluate_retrieval")
    workflow.add_conditional_edges(
        "evaluate_retrieval",
        _after_retrieval,
        {
            "retry_query": "retry_query",
            "analyze_table_computation": "analyze_table_computation",
            "verify_citation": "verify_citation",
        },
    )
    workflow.add_edge("retry_query", "prepare_knowledge_search")
    workflow.add_edge("analyze_table_computation", "generate_answer")
    workflow.add_edge("prepare_web_search", "web_search")
    workflow.add_edge("web_search", "generate_answer")
    workflow.add_edge("prepare_calculator", "calculator")
    workflow.add_edge("calculator", "generate_answer")
    workflow.add_edge("generate_answer", "verify_citation")
    workflow.add_edge("verify_citation", "finalize")
    workflow.add_edge("finalize", END)

    return workflow.compile(checkpointer=checkpointer, name="enterprise_agentic_rag_graph")
