"""父子 Chunk 的持久化与向量状态更新。"""

from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.models.document_chunk import DocumentChunkRecord
from app.rag.splitters.parent_child_splitter import ChunkSpec


def replace_document_chunks(
    session: Session,
    *,
    version_id: str,
    chunks: list[ChunkSpec],
) -> None:
    """用一组完整的 Parent/Child 原子替换同一版本的旧 Chunk。"""

    # 先删 child，避免自引用外键在不同数据库实现中的删除顺序差异。
    session.execute(
        delete(DocumentChunkRecord).where(
            DocumentChunkRecord.version_id == version_id,
            DocumentChunkRecord.parent_chunk_id.is_not(None),
        )
    )
    session.execute(
        delete(DocumentChunkRecord).where(
            DocumentChunkRecord.version_id == version_id,
        )
    )
    session.add_all(
        [
            DocumentChunkRecord(
                chunk_id=chunk.chunk_id,
                version_id=chunk.version_id,
                element_id=chunk.element_id,
                parent_chunk_id=chunk.parent_chunk_id,
                chunk_type=chunk.chunk_type,
                chunk_order=chunk.chunk_order,
                page_number=chunk.page_number,
                heading_path=chunk.heading_path,
                content=chunk.content,
                normalized_content_hash=chunk.normalized_content_hash,
                vector_status=(
                    "pending"
                    if (
                        chunk.parent_chunk_id is not None
                        or chunk.chunk_type in {"document_summary", "section_summary"}
                    )
                    else "not_indexed"
                ),
                extra_metadata=chunk.extra_metadata,
            )
            for chunk in chunks
        ]
    )
    session.flush()


def mark_chunks_vector_indexed(
    session: Session,
    *,
    chunk_ids: list[str],
    embedding_model_version: str,
) -> None:
    if not chunk_ids:
        return
    session.execute(
        update(DocumentChunkRecord)
        .where(DocumentChunkRecord.chunk_id.in_(chunk_ids))
        .values(
            vector_status="indexed",
            embedding_model_version=embedding_model_version,
        )
    )
