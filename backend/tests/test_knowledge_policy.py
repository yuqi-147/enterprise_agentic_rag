from types import SimpleNamespace
from unittest import TestCase

from langchain_core.messages import HumanMessage, ToolMessage

from app.agent.context import AgentContext
from app.agent.middleware.knowledge_policy import _prepare_model_request


class FakeTool:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeModelRequest:
    """仅实现策略函数所需的 ModelRequest 最小接口。"""

    def __init__(
        self,
        *,
        messages: list,
        context: AgentContext,
    ) -> None:
        self.messages = messages
        self.tools = [
            FakeTool("knowledge_search"),
            FakeTool("web_search"),
            FakeTool("calculator"),
        ]
        self.runtime = SimpleNamespace(context=context)
        self.overrides: dict[str, object] = {}

    def override(self, **overrides: object):
        self.overrides = overrides
        return self


class KnowledgeScopePolicyTests(TestCase):
    def test_knowledge_base_scope_forces_internal_search_and_hides_web_tool(self) -> None:
        request = FakeModelRequest(
            messages=[HumanMessage(content="什么是 RAG？")],
            context=AgentContext(
                tenant_id="company_a",
                department_id="AI",
                search_scope="knowledge_base",
            ),
        )

        _prepare_model_request(request)  # type: ignore[arg-type]

        tool_choice = request.overrides["tool_choice"]
        self.assertEqual(
            tool_choice,
            {"type": "function", "function": {"name": "knowledge_search"}},
        )
        tool_names = [tool.name for tool in request.overrides["tools"]]  # type: ignore[index,union-attr]
        self.assertEqual(tool_names, ["knowledge_search", "calculator"])

    def test_knowledge_base_scope_keeps_web_tool_hidden_after_retrieval(self) -> None:
        request = FakeModelRequest(
            messages=[
                HumanMessage(content="什么是 RAG？"),
                ToolMessage(
                    content="内部资料",
                    tool_call_id="call-1",
                    name="knowledge_search",
                ),
            ],
            context=AgentContext(
                tenant_id="company_a",
                department_id="AI",
                search_scope="knowledge_base",
            ),
        )

        _prepare_model_request(request)  # type: ignore[arg-type]

        self.assertNotIn("tool_choice", request.overrides)
        tool_names = [tool.name for tool in request.overrides["tools"]]  # type: ignore[index,union-attr]
        self.assertEqual(tool_names, ["knowledge_search", "calculator"])

    def test_auto_scope_leaves_generic_question_unforced(self) -> None:
        request = FakeModelRequest(
            messages=[HumanMessage(content="什么是 RAG？")],
            context=AgentContext(
                tenant_id="company_a",
                department_id="AI",
            ),
        )

        result = _prepare_model_request(request)  # type: ignore[arg-type]

        self.assertIs(result, request)
        self.assertEqual(request.overrides, {})
