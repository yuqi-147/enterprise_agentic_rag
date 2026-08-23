from unittest import TestCase
from unittest.mock import patch

from app.agent.tools.web_search import web_search


class WebSearchToolTests(TestCase):
    def test_missing_tavily_configuration_returns_a_safe_tool_result(self) -> None:
        with patch(
            "app.agent.tools.web_search._tavily_search",
            None,
        ):
            content, artifact = web_search.func("最新政策")

        self.assertIn("未启用联网搜索", content)
        self.assertEqual(artifact["results"], [])
        self.assertEqual(artifact["error"], "web_search_not_configured")
