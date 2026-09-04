"""Child 召回后的 Parent / 相邻兄弟 Chunk 回填。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from langchain_core.documents import Document
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.document_chunk import DocumentChunkRecord


def expand_parent_context(
    results: list[tuple[Document, float]],
    *,
    neighbor_count: int,
    session_factory: Callable[[], Session] = SessionLocal,
) -> list[tuple[Document, float]]:
    """将命中的 Child 扩展为对应 Parent 上下文；旧平铺 Chunk 安全回退。"""

    parent_ids = {
        str(document.metadata.get("parent_chunk_id"))
        for document, _score in results
        if document.metadata.get("parent_chunk_id")
    }
    if not parent_ids:
        return results

    session = session_factory()
    try:
        parents = list(
            session.scalars(
                select(DocumentChunkRecord).where(
                    DocumentChunkRecord.chunk_id.in_(parent_ids),
                    DocumentChunkRecord.chunk_type == "parent",
                )
            )
        )
        siblings = list(
            session.scalars(
                select(DocumentChunkRecord)
                .where(DocumentChunkRecord.parent_chunk_id.in_(parent_ids))
                .order_by(DocumentChunkRecord.parent_chunk_id, DocumentChunkRecord.chunk_order)
            )
        )
    finally:
        session.close()

    return hydrate_parent_context(
        results,
        parents=parents,
        siblings=siblings,
        neighbor_count=neighbor_count,
    )


def hydrate_parent_context(
    results: list[tuple[Document, float]],
    *,
    parents: list[DocumentChunkRecord],
    siblings: list[DocumentChunkRecord],
    neighbor_count: int,
) -> list[tuple[Document, float]]:
    """纯函数版本，方便用固定 Parent/Child 关系进行单元测试。"""

    parent_by_id = {parent.chunk_id: parent for parent in parents}
    siblings_by_parent: dict[str, list[DocumentChunkRecord]] = defaultdict(list)
    for sibling in siblings:
        if sibling.parent_chunk_id:
            siblings_by_parent[sibling.parent_chunk_id].append(sibling)

    expanded: list[tuple[Document, float]] = []
    for document, score in results:
        metadata = dict(document.metadata)
        parent_id = metadata.get("parent_chunk_id")
        parent = parent_by_id.get(str(parent_id)) if parent_id else None
        if parent is None:
            expanded.append((document, score))
            continue

        matched_child_id = str(metadata.get("chunk_id") or "")
        sibling_ids = [item.chunk_id for item in siblings_by_parent[parent.chunk_id]]
        try:
            matched_index = sibling_ids.index(matched_child_id)
        except ValueError:
            neighbor_ids: list[str] = []
        else:
            start = max(0, matched_index - neighbor_count)
            end = matched_index + neighbor_count + 1
            neighbor_ids = sibling_ids[start:end]

        # chunk_id 保持 Child ID，保证引用仍然指向实际召回的精确证据。
        metadata.update(
            {
                "parent_chunk_id": parent.chunk_id,
                "parent_page_number": parent.page_number,
                "parent_heading_path": parent.heading_path,
                "matched_child_id": matched_child_id or None,
                "neighbor_chunk_ids": neighbor_ids,
                "retrieval_scope": "parent_with_neighbors",
            }
        )
        expanded.append((Document(page_content=parent.content, metadata=metadata), score))
    return expanded
