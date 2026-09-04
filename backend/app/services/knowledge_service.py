from app.rag.retrievers.permission_retriever import search_knowledge
from langsmith import traceable
from app.schemas.retrieval import (
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    KnowledgeSearchResult,
)

@traceable(
    name="permission_aware_retrieval",
    run_type="retriever",
    tags=["rag", "milvus", "permission-filter"],
)

def retrieve_knowledge(
    request: KnowledgeSearchRequest,
    *,
    tenant_id: str,
    department_id: str,
) -> KnowledgeSearchResponse:
    """调用权限 Retriever,并转换为稳定的 API 响应结构。"""

    raw_results = search_knowledge(
        query=request.query,
        tenant_id=tenant_id,
        department_id=department_id,
        k=request.top_k,
    )

    results: list[KnowledgeSearchResult] = []

    for document, score in raw_results:
        metadata = document.metadata

        # 保留回答生成和引用展示需要的字段
        results.append(
            KnowledgeSearchResult(
                content=document.page_content,
                score=score,
                document_id=metadata.get("document_id"),
                chunk_id=metadata.get("chunk_id"),
                filename=metadata.get("filename"),
                page_number=metadata.get("page_number"),
                department_id=metadata.get("department_id"),
                visibility=metadata.get("visibility"),
                element_id=metadata.get("element_id"),
                chunk_type=metadata.get("chunk_type"),
            )
        )

    return KnowledgeSearchResponse(
        query=request.query,
        total=len(results),
        results=results,
    )
