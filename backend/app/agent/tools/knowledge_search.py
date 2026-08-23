"""创建知识库工具"""
from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from app.agent.context import AgentContext
from app.core.config import get_settings
from app.schemas.retrieval import KnowledgeSearchRequest
from app.services.knowledge_service import retrieve_knowledge

"""
content_and_artifact 的作用：
content:提供给 LLM 阅读和总结。
artifact:保存结构化检索结果，方便后端生成引用。
避免后续从模型生成的文本中反向解析文件名和页码。
"""
@tool(response_format="content_and_artifact")   
def knowledge_search(
    query: str,
    runtime: ToolRuntime[AgentContext],
) -> tuple[str, dict]:
    """
    检索企业内部知识库。

    当用户询问公司制度、内部流程、项目资料、产品文档或企业技术文档时，
    应调用此工具。不要用它查询实时新闻或普通常识。
    """
    # 身份来自可信运行时上下文，而不是模型生成的工具参数
    context = runtime.context
    settings = get_settings()

    response = retrieve_knowledge(
        KnowledgeSearchRequest(
            query=query,
            top_k=settings.retrieval_top_k,
        ),
        # 权限身份由 Agent 运行时上下文注入，不能成为 LLM 工具参数
        tenant_id=context.tenant_id,
        department_id=context.department_id,
    )

    if not response.results:
        return (
            "当前用户权限范围内未找到达到可信度要求的知识库内容，"
            "请明确告知用户没有可靠依据，不要根据常识猜测或编造。",
            response.model_dump(),
        )

    sections: list[str] = []

    for index, result in enumerate(response.results, start=1):
        # 将稳定 Chunk ID 暴露给模型，使正文中的每一个事实都能精确绑定证据。
        # 不能使用本次检索的临时序号：检索重试或多次调用时临时序号会重复。
        sections.append(
            "\n".join(
                [
                    f"证据标识（Chunk ID）：{result.chunk_id or '不可引用'}",
                    f"文件：{result.filename}",
                    (
                        f"页码：{result.page_number}"
                        if result.page_number is not None
                        else "页码：未提供"
                    ),
                    f"内容：{result.content}",
                ]
            )
        )

    # artifact 保存结构化数据，后续接口可直接生成 citations
    return (
        "\n\n".join(sections),
        response.model_dump(),
    )
