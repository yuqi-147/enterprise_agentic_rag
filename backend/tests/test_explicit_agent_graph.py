"""显式 Agentic RAG 状态图的无外部依赖单元测试。"""

import unittest
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.context import AgentContext
from app.agent.explicit_graph import (
    _after_retrieval,
    refresh_conversation_memory,
    _preserve_context_for_retrieval,
    build_explicit_agent_graph,
    evaluate_retrieval,
    route,
    verify_citation,
)
from langgraph.runtime import Runtime


class _FakeModel:
    """只覆盖状态图测试会触发的最小模型接口。"""

    def invoke(self, messages):
        prompt = messages[0].content
        if "查询改写器" in prompt:
            return AIMessage(content="公司制度是什么？")
        if "检索优化器" in prompt:
            return AIMessage(content="公司 制度 规定")
        return AIMessage(content="不应在证据不足时生成此回答")


class _AsyncFakeModel:
    async def ainvoke(self, messages):
        return AIMessage(content="你好")

    async def astream(self, messages):
        yield AIMessageChunk(content="流式回答")


class ExplicitAgentGraphTests(unittest.TestCase):
    def test_long_history_is_incrementally_summarized(self) -> None:
        class SummaryModel:
            def invoke(self, _messages):
                return AIMessage(content="用户正在推进 Polaris 项目的检索优化。")

        state = {
            "messages": [
                HumanMessage(content="我们要优化 Polaris 项目"),
                AIMessage(content="好的。"),
                HumanMessage(content="先做混合检索"),
                AIMessage(content="已记录。"),
                HumanMessage(content="接着做精排"),
            ],
            "conversation_summary": "",
            "summarized_message_count": 0,
        }
        settings = SimpleNamespace(
            conversation_memory_recent_messages=2,
            conversation_memory_summary_max_chars=100,
        )

        with (
            patch("app.agent.explicit_graph.get_settings", return_value=settings),
            patch("app.agent.explicit_graph.get_chat_model", return_value=SummaryModel()),
        ):
            result = refresh_conversation_memory(state)

        self.assertIn("Polaris", result["conversation_summary"])
        self.assertEqual(result["summarized_message_count"], 2)

    def test_context_reference_routes_to_knowledge_search(self) -> None:
        """多轮中的“它”应在改写后被判定为企业知识问题。"""

        state = {
            "messages": [
                HumanMessage(content="介绍一下 Polaris 项目"),
                AIMessage(content="Polaris 是企业内部项目。"),
                HumanMessage(content="它的技术栈是什么？"),
            ],
            "rewritten_query": "Polaris 项目的技术栈是什么？",
            "web_search_allowed": True,
        }
        result = route(
            state,
            Runtime(context=AgentContext("company_a", "AI")),
        )

        self.assertEqual(result["tool_route"], "knowledge_search")
        self.assertTrue(result["requires_internal_evidence"])

    def test_explicit_knowledge_base_intent_survives_query_rewrite(self) -> None:
        """改写模型不能移除“根据企业知识库回答”的路由意图。"""

        result = route(
            {
                "messages": [HumanMessage(content="根据企业知识库回答，智拿面试平台是什么")],
                "original_query": "根据企业知识库回答，智拿面试平台是什么",
                "rewritten_query": "智拿面试平台是什么",
                "web_search_allowed": True,
            },
            Runtime(context=AgentContext("company_a", "AI")),
        )

        self.assertEqual(result["tool_route"], "knowledge_search")

    def test_context_reference_keeps_previous_topic_in_retrieval_query(self) -> None:
        query = _preserve_context_for_retrieval(
            original_query="它用什么编程语言做的？",
            rewritten_query="它用什么编程语言做的？",
            messages=[
                HumanMessage(content="微服务AI智能面试平台"),
                AIMessage(content="该平台也称智拿Offer。"),
                HumanMessage(content="它用什么编程语言做的？"),
            ],
        )

        self.assertIn("微服务AI智能面试平台", query)
        self.assertIn("它用什么编程语言做的", query)

    def test_low_confidence_retrieval_has_exactly_one_retry(self) -> None:
        """第一次失败可重试，重试过后进入核验，不能形成循环。"""

        self.assertEqual(
            _after_retrieval({"retrieval_reliable": False, "retry_count": 0}),
            "retry_query",
        )
        self.assertEqual(
            _after_retrieval({"retrieval_reliable": False, "retry_count": 1}),
            "verify_citation",
        )
        self.assertEqual(
            _after_retrieval({"retrieval_reliable": True, "retry_count": 0}),
            "analyze_table_computation",
        )

    def test_evaluate_retrieval_marks_low_score_unreliable(self) -> None:
        state = {
            "messages": [
                HumanMessage(content="公司制度是什么？"),
                ToolMessage(
                    content="低分结果",
                    name="knowledge_search",
                    tool_call_id="knowledge-search-0",
                    artifact={"results": [{"score": 0.2}]},
                ),
            ]
        }

        result = evaluate_retrieval(state)

        self.assertEqual(result["retrieval_top_score"], 0.2)
        self.assertFalse(result["retrieval_reliable"])

    def test_verify_citation_refuses_without_reliable_internal_evidence(self) -> None:
        result = verify_citation(
            {
                "requires_internal_evidence": True,
                "retrieval_reliable": False,
            }
        )

        self.assertIn("不能对此作答", result["messages"][0].content)

    def test_low_quality_retrieval_retries_once_then_refuses(self) -> None:
        """端到端状态图应执行两次检索，并跳过生成节点直接拒答。"""

        queries: list[str] = []

        @tool("knowledge_search", response_format="content_and_artifact")
        def low_quality_search(
            query: str,
            runtime: ToolRuntime[AgentContext],
        ) -> tuple[str, dict]:
            """返回固定的低置信度内部检索结果。"""
            queries.append(query)
            return "低置信度检索结果", {"results": [{"score": 0.2}]}

        with (
            patch("app.agent.explicit_graph.get_chat_model", return_value=_FakeModel()),
            patch("app.agent.explicit_graph.knowledge_search", low_quality_search),
        ):
            graph = build_explicit_agent_graph(checkpointer=InMemorySaver())
            result = graph.invoke(
                {"messages": [{"role": "user", "content": "公司制度是什么？"}]},
                config={"configurable": {"thread_id": "test-low-quality"}},
                context=AgentContext("company_a", "AI"),
            )

        self.assertEqual(len(queries), 2)
        self.assertIn("不能对此作答", result["messages"][-1].content)
        self.assertFalse(
            result["messages"][-1].response_metadata["citation_verified"]
        )

    def test_async_graph_emits_final_tokens_via_custom_stream(self) -> None:
        """SSE 版本使用 custom stream 提供正文，不依赖 create_agent 的消息流。"""

        async def collect_custom_events() -> list[dict]:
            with patch(
                "app.agent.explicit_graph.get_chat_model",
                return_value=_AsyncFakeModel(),
            ):
                graph = build_explicit_agent_graph(
                    checkpointer=InMemorySaver(),
                    execution_mode="async",
                )
                events: list[dict] = []
                async for stream_mode, payload in graph.astream(
                    {"messages": [{"role": "user", "content": "你好"}]},
                    config={"configurable": {"thread_id": "test-stream"}},
                    context=AgentContext("company_a", "AI"),
                    stream_mode=["messages", "custom"],
                ):
                    if stream_mode == "custom":
                        events.append(payload)
                return events

        events = asyncio.run(collect_custom_events())

        self.assertIn({"event": "token", "content": "流式回答"}, events)
