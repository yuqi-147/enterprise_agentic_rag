"""
联网搜索工具。
TavilySearch
  └─ 返回 dict
       └─ 自定义 web_search 将其拆成：
            content：给 LLM 阅读的文本
            artifact：后端使用的结构化来源
"""

import os

from langchain_tavily import TavilySearch

from app.core.config import get_settings
from langchain_core.tools import tool


settings = get_settings()

_tavily_search: TavilySearch | None = None

if settings.tavily_api_key:
    # Tavily 官方组件默认从环境变量读取 Key。
    os.environ.setdefault(
        "TAVILY_API_KEY",
        settings.tavily_api_key,
    )
    _tavily_search = TavilySearch(
        name="web_search",
        description=(
            "搜索互联网中的最新公开信息。"
            "适用于最新新闻、实时政策、近期事件和其他具有时效性的问题。"
            "不要用它查询企业内部制度或私有文档。"
        ),
        max_results=5,
        topic="general",
        search_depth="basic",
        include_answer=False,
        include_raw_content=False,

        # 保留结构化结果，后续用于提取网页标题和 URL
        response_format="content",
    )


def web_search_available() -> bool:
    """仅在 Tavily 密钥已配置时允许工作流选择联网检索。"""

    return _tavily_search is not None

@tool(response_format="content_and_artifact")
def web_search(query: str) -> tuple[str, dict]:
    """
    搜索互联网中的最新公开信息。

    适用于最新新闻、实时政策和近期事件。
    不要用它查询企业内部制度或私有文档。
    """

    if _tavily_search is None:
        return (
            "当前部署未启用联网搜索，请使用企业知识库检索或联系管理员配置 Tavily。",
            {
                "query": query,
                "results": [],
                "error": "web_search_not_configured",
            },
        )

    try:
        response = _tavily_search.invoke({"query": query})
    except Exception as error:
        return (
            f"联网搜索暂时失败：{type(error).__name__}",
            {
                "query": query,
                "results": [],
                "error": str(error),
            },
        )

    if not isinstance(response, dict):
        return (
            "联网搜索未返回有效的结构化结果。",
            {
                "query": query,
                "results": [],
            },
        )

    normalized_results: list[dict] = []
    sections: list[str] = []

    for index, item in enumerate(
        response.get("results", []),
        start=1,
    ):
        title = str(item.get("title") or "未命名网页")
        url = str(item.get("url") or "")
        content = str(item.get("content") or "")

        normalized_results.append(
            {
                "title": title,
                "url": url,
                "content": content,
                "score": item.get("score"),
                "published_date": item.get("published_date"),
            }
        )

        sections.append(
            "\n".join(
                [
                    f"[外部来源{index}]",
                    f"标题：{title}",
                    f"URL：{url}",
                    f"摘要：{content}",
                ]
            )
        )

    if not sections:
        return (
            "未找到可靠的互联网搜索结果。",
            {
                "query": query,
                "results": [],
            },
        )

    return (
        "\n\n".join(sections),
        {
            "query": query,
            "results": normalized_results,
        },
    )
