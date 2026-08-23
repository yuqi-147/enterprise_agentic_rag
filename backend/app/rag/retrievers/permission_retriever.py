"""
目前的权限规则是：
必须属于同一租户。
internal:同一租户内所有部门可见。
department:只有同一租户、同一部门可见。
restricted:归属部门及明确授权的协作部门可见。
后面增加 private 时，还需要存储 owner_id。
流程：
JWT 解析当前用户的 tenant_id + department_id
→ 路由或 AgentContext 注入可信权限身份
→ build_permission_expr 生成权限表达式（带防注入转义）
→ search_knowledge 调用 similarity_search_with_score(expr=权限语句)
→ Milvus 先筛权限，再做向量相似度检索
→ 返回该用户有权限查看的知识库片段
"""

import re
from difflib import SequenceMatcher

from langchain_core.documents import Document

from app.core.config import get_settings
from app.rag.context_compressor import compress_document_context
from app.rag.reranker import rerank_results
from app.rag.vectorstores.milvus_store import (
    get_hybrid_bm25_search_store,
    get_hybrid_dense_search_store,
    get_vector_store,
)


def _escape_expr_value(value: str) -> str:
    """转义 Milvus 表达式中的字符串，避免特殊字符破坏过滤条件。"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_permission_expr(
    *,
    tenant_id: str,
    department_id: str,
) -> str:
    """根据当前用户身份构建 Milvus 权限过滤表达式。"""
    safe_tenant_id = _escape_expr_value(tenant_id)
    safe_department_id = _escape_expr_value(department_id)

    return (
        f'tenant_id == "{safe_tenant_id}" and '
        "("
        'visibility == "internal" or '
        "("
        'visibility == "department" and '
        f'department_id == "{safe_department_id}"'
        ") or "
        "("
        'visibility == "restricted" and '
        "("
        f'department_id == "{safe_department_id}" or '
        "json_contains("
        "allowed_department_ids, "
        f'"{safe_department_id}"'
        ")"
        ")"
        ")"
        ")"
    )


def _normalize_content(content: str) -> str:
    """统一空白和大小写，让格式差异不影响重复内容判断。"""

    return re.sub(r"\s+", "", content).casefold()


def _result_key(document: Document) -> str:
    """生成 Dense 与 BM25 两路结果之间稳定的 Chunk 标识。"""

    metadata = document.metadata
    return str(
        metadata.get("chunk_id")
        or metadata.get("pk")
        or _normalize_content(document.page_content)
    )


def _is_duplicate_content(
    content: str,
    selected_contents: list[str],
    *,
    duplicate_threshold: float,
) -> bool:
    """判断候选 Chunk 是否与已选内容完全或高度重复。"""

    normalized = _normalize_content(content)
    if not normalized:
        return True

    for selected in selected_contents:
        if normalized == selected:
            return True

        # 只对长度接近的文本执行较昂贵的近重复判断。
        length_ratio = min(len(normalized), len(selected)) / max(
            len(normalized),
            len(selected),
        )
        if length_ratio < duplicate_threshold:
            continue

        if SequenceMatcher(None, normalized, selected).ratio() >= duplicate_threshold:
            return True

    return False


def select_reliable_results(
    raw_results: list[tuple[Document, float]],
    *,
    k: int,
    min_score: float,
    max_chunks_per_document: int,
    duplicate_threshold: float,
) -> list[tuple[Document, float]]:
    """按可信度、重复内容和单文档配额筛选最终上下文。"""

    selected: list[tuple[Document, float]] = []
    selected_contents: list[str] = []
    seen_chunk_ids: set[str] = set()
    document_counts: dict[str, int] = {}

    # COSINE 相似度越高越相关，显式排序可兼容测试替身和不同客户端行为。
    for document, score in sorted(
        raw_results,
        key=lambda item: item[1],
        reverse=True,
    ):
        if score < min_score:
            continue

        metadata = document.metadata
        chunk_id = str(metadata.get("chunk_id") or "")
        if chunk_id and chunk_id in seen_chunk_ids:
            continue

        if _is_duplicate_content(
            document.page_content,
            selected_contents,
            duplicate_threshold=duplicate_threshold,
        ):
            continue

        # document_id 缺失时回退到 source/filename，兼容早期已入库的数据。
        document_key = str(
            metadata.get("document_id")
            or metadata.get("source")
            or metadata.get("filename")
            or chunk_id
            or "unknown-document"
        )
        if document_counts.get(document_key, 0) >= max_chunks_per_document:
            continue

        selected.append((document, float(score)))
        selected_contents.append(_normalize_content(document.page_content))
        document_counts[document_key] = document_counts.get(document_key, 0) + 1
        if chunk_id:
            seen_chunk_ids.add(chunk_id)

        if len(selected) >= k:
            break

    return selected


def reciprocal_rank_fusion(
    dense_results: list[tuple[Document, float]],
    bm25_results: list[tuple[Document, float]],
    *,
    rrf_k: int,
    dense_min_score: float,
    hybrid_dense_floor: float,
    bm25_relative_threshold: float,
) -> list[tuple[Document, float]]:
    """融合 Dense 与 BM25 排名，并在融合前过滤两路明显弱候选。"""

    dense_scores = {
        _result_key(document): float(score)
        for document, score in dense_results
    }
    bm25_top_score = max(
        (float(score) for _document, score in bm25_results),
        default=0.0,
    )
    bm25_min_score = max(0.0, bm25_top_score * bm25_relative_threshold)

    fused_scores: dict[str, float] = {}
    documents: dict[str, Document] = {}

    for rank, (document, score) in enumerate(dense_results, start=1):
        if score < dense_min_score:
            continue

        key = _result_key(document)
        documents[key] = document
        fused_scores[key] = fused_scores.get(key, 0.0) + 1.0 / (rrf_k + rank)

    for rank, (document, score) in enumerate(bm25_results, start=1):
        key = _result_key(document)
        dense_score = dense_scores.get(key)

        # BM25 可以救回专有名词，但仍要求最低语义关联，防止关键词噪声单独入选。
        if (
            score <= 0
            or score < bm25_min_score
            or dense_score is None
            or dense_score < hybrid_dense_floor
        ):
            continue

        documents[key] = document
        fused_scores[key] = fused_scores.get(key, 0.0) + 1.0 / (rrf_k + rank)

    # 除以双路第一名的理论最高分，将 RRF 分数归一化到 0～1，便于 API 展示。
    max_rrf_score = 2.0 / (rrf_k + 1)
    return sorted(
        [
            (documents[key], min(score / max_rrf_score, 1.0))
            for key, score in fused_scores.items()
        ],
        key=lambda item: item[1],
        reverse=True,
    )


def search_knowledge(
    *,
    query: str,
    tenant_id: str,
    department_id: str,
    k: int = 5,
) -> list[tuple[Document, float]]:
    """在权限范围内执行知识库相似度检索。"""
    if not query.strip():
        raise ValueError("检索问题不能为空")

    if not tenant_id.strip():
        raise ValueError("tenant_id 不能为空")

    if not department_id.strip():
        raise ValueError("department_id 不能为空")

    permission_expr = build_permission_expr(
        tenant_id=tenant_id,
        department_id=department_id,
    )

    settings = get_settings()

    # 扩召回后再过滤，避免低分或重复结果占满最终 Top K。
    candidate_k = min(
        max(k, k * settings.retrieval_candidate_multiplier),
        settings.retrieval_candidate_limit,
    )

    if settings.retrieval_mode == "hybrid":
        # 两路搜索都使用同一个权限表达式，随后在应用层执行可测试的 RRF。
        dense_results = get_hybrid_dense_search_store().similarity_search_with_score(
            query=query.strip(),
            k=candidate_k,
            expr=permission_expr,
        )
        bm25_results = get_hybrid_bm25_search_store().similarity_search_with_score(
            query=query.strip(),
            k=candidate_k,
            expr=permission_expr,
        )
        raw_results = reciprocal_rank_fusion(
            dense_results,
            bm25_results,
            rrf_k=settings.retrieval_rrf_k,
            dense_min_score=settings.retrieval_min_score,
            hybrid_dense_floor=settings.retrieval_hybrid_dense_floor,
            bm25_relative_threshold=settings.retrieval_bm25_relative_threshold,
        )
        min_score = settings.retrieval_hybrid_min_score
    else:
        # expr 会在 Milvus 搜索阶段过滤数据，避免召回无权限的文档。
        raw_results = get_vector_store().similarity_search_with_score(
            query=query.strip(),
            k=candidate_k,
            expr=permission_expr,
        )
        min_score = settings.retrieval_min_score

    # 先完成已有的权限、阈值、近重复及单文档配额过滤，再精排候选。这样精排器
    # 永远不会看到无权限内容，也不会因同文档重复片段浪费模型上下文。
    reranker_enabled = getattr(settings, "retrieval_reranker_enabled", False)
    candidate_results = select_reliable_results(
        raw_results,
        k=(
            max(k, getattr(settings, "retrieval_reranker_candidates", 20))
            if reranker_enabled
            else k
        ),
        min_score=min_score,
        max_chunks_per_document=settings.retrieval_max_chunks_per_document,
        duplicate_threshold=settings.retrieval_duplicate_threshold,
    )

    if reranker_enabled:
        reranked = rerank_results(
            query=query.strip(),
            candidates=candidate_results,
            weight=getattr(settings, "retrieval_reranker_weight", 0.75),
        )
        # LLM 精排失败时 rerank_results 会返回原排序；只在确实拿到低相关分时
        # 执行精排阈值，避免格式异常造成“空召回”。
        rerank_min_score = getattr(settings, "retrieval_reranker_min_score", 0.0)
        candidate_results = [
            item for item in reranked if item[1] >= rerank_min_score
        ]

    selected = candidate_results[:k]
    if not getattr(settings, "retrieval_context_compression_enabled", False):
        return selected

    max_chars = getattr(settings, "retrieval_context_max_chars_per_chunk", 900)
    return [
        (
            compress_document_context(
                document,
                query=query.strip(),
                max_chars=max_chars,
            ),
            score,
        )
        for document, score in selected
    ]
