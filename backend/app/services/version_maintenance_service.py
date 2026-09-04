"""历史版本的非破坏性索引维护。"""

from dataclasses import dataclass

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from app.models.document import DocumentRecord
from app.models.document_version import DocumentVersionRecord
from app.models.document_chunk import DocumentChunkRecord
from app.rag.splitters.parent_child_splitter import (
    ChunkSpec,
    build_hierarchical_summaries_from_parent_chunks,
)
from app.rag.vectorstores.milvus_store import (
    delete_document_version_hierarchical_summary_vectors,
    delete_document_version_vectors,
    get_vector_store,
)
from app.repositories.document_chunk_repository import mark_chunks_vector_indexed
from app.repositories.document_permission_repository import get_document_permission_map
from app.core.config import get_settings


@dataclass(frozen=True)
class VersionVectorCleanupResult:
    scanned: int
    cleaned: int
    failed: int


@dataclass(frozen=True)
class HierarchicalSummaryBackfillResult:
    scanned: int
    backfilled: int
    skipped: int
    failed: int


@dataclass(frozen=True)
class HierarchicalSummaryCoverage:
    active_versions: int
    ready_versions: int
    pending_versions: int


def cleanup_noncurrent_version_vectors(
    session: Session,
    *,
    limit: int = 200,
) -> VersionVectorCleanupResult:
    """清理归档或失败的非当前版本向量，保留原件、元素和审计历史。

    数据库版本记录绝不删除。物理向量删除是幂等操作：某次失败后下一轮
    maintenance 可继续尝试；检索侧的 current_version 过滤保证失败期间
    旧内容不会回到普通搜索结果中。
    """

    candidates = list(
        session.scalars(
            select(DocumentVersionRecord)
            .join(
                DocumentRecord,
                DocumentVersionRecord.document_id == DocumentRecord.document_id,
            )
            .where(
                or_(
                    DocumentVersionRecord.status == "archived",
                    and_(
                        DocumentVersionRecord.status == "failed",
                        DocumentVersionRecord.version_id
                        != DocumentRecord.current_version_id,
                    ),
                )
            )
            .order_by(DocumentVersionRecord.updated_at.asc())
            .limit(limit)
        )
    )

    cleaned = 0
    failed = 0
    for version in candidates:
        try:
            delete_document_version_vectors(
                document_id=version.document_id,
                version_id=version.version_id,
            )
            cleaned += 1
        except Exception:
            # 这里不能把 archive 标记改成 failed：它描述的是版本生命周期，
            # 不是一次可重试的物理清理故障。
            failed += 1
    return VersionVectorCleanupResult(
        scanned=len(candidates),
        cleaned=cleaned,
        failed=failed,
    )


def backfill_current_version_hierarchical_summaries(
    session: Session,
    *,
    limit: int = 200,
    force: bool = False,
) -> HierarchicalSummaryBackfillResult:
    """为存量 current version 增加 L1/L2，绝不触碰既有 Parent/Child。"""

    settings = get_settings()
    candidates = list(
        session.execute(
            select(DocumentRecord, DocumentVersionRecord)
            .join(
                DocumentVersionRecord,
                DocumentVersionRecord.version_id == DocumentRecord.current_version_id,
            )
            .where(DocumentRecord.status == "indexed")
            .order_by(DocumentRecord.updated_at.asc())
            .limit(limit)
        ).all()
    )

    backfilled = skipped = failed = 0
    for document, version in candidates:
        try:
            existing_count = session.scalar(
                select(func.count())
                .select_from(DocumentChunkRecord)
                .where(
                    DocumentChunkRecord.version_id == version.version_id,
                    DocumentChunkRecord.chunk_type.in_(
                        ["document_summary", "section_summary"]
                    ),
                )
            ) or 0
            indexed_count = session.scalar(
                select(func.count())
                .select_from(DocumentChunkRecord)
                .where(
                    DocumentChunkRecord.version_id == version.version_id,
                    DocumentChunkRecord.chunk_type.in_(
                        ["document_summary", "section_summary"]
                    ),
                    DocumentChunkRecord.vector_status == "indexed",
                )
            ) or 0
            if not force and existing_count > 0 and existing_count == indexed_count:
                skipped += 1
                continue

            parents = list(
                session.scalars(
                    select(DocumentChunkRecord)
                    .where(
                        DocumentChunkRecord.version_id == version.version_id,
                        DocumentChunkRecord.chunk_type == "parent",
                    )
                    .order_by(DocumentChunkRecord.chunk_order)
                )
            )
            if not parents:
                skipped += 1
                continue

            next_chunk_order = (
                session.scalar(
                    select(func.max(DocumentChunkRecord.chunk_order)).where(
                        DocumentChunkRecord.version_id == version.version_id
                    )
                )
                or -1
            ) + 1

            specs, vector_documents = build_hierarchical_summaries_from_parent_chunks(
                parent_chunks=parents,
                version_id=version.version_id,
                document_title=document.filename,
                document_summary_max_chars=settings.retrieval_document_summary_max_chars,
                section_summary_max_chars=settings.retrieval_section_summary_max_chars,
                initial_chunk_order=next_chunk_order,
            )
            if not specs:
                skipped += 1
                continue

            # 回填阶段分层开关保持关闭；因此先清理残留摘要再写入，不会影响线上
            # L3 检索。若某轮失败，下次维护任务会识别 pending 状态并重试。
            delete_document_version_hierarchical_summary_vectors(
                document_id=document.document_id,
                version_id=version.version_id,
            )
            session.execute(
                delete(DocumentChunkRecord).where(
                    DocumentChunkRecord.version_id == version.version_id,
                    DocumentChunkRecord.chunk_type.in_(
                        ["document_summary", "section_summary"]
                    ),
                )
            )
            session.add_all([_summary_record(spec) for spec in specs])
            session.commit()

            allowed_department_ids = get_document_permission_map(
                session,
                document_ids=[document.document_id],
            ).get(document.document_id, [])
            for vector_document in vector_documents:
                vector_document.metadata.update(
                    {
                        "document_id": document.document_id,
                        "tenant_id": document.tenant_id,
                        "department_id": document.department_id,
                        "owner_id": document.owner_id,
                        "visibility": document.visibility,
                        "allowed_department_ids": allowed_department_ids,
                        "filename": document.filename,
                    }
                )
            get_vector_store().add_documents(
                documents=vector_documents,
                ids=[spec.chunk_id for spec in specs],
            )
            mark_chunks_vector_indexed(
                session,
                chunk_ids=[spec.chunk_id for spec in specs],
                embedding_model_version=settings.embedding_model_name,
            )
            session.commit()
            backfilled += 1
        except Exception:
            session.rollback()
            failed += 1

    return HierarchicalSummaryBackfillResult(
        scanned=len(candidates),
        backfilled=backfilled,
        skipped=skipped,
        failed=failed,
    )


def get_hierarchical_summary_coverage(
    session: Session,
) -> HierarchicalSummaryCoverage:
    """返回启用开关前必须核验的当前版本覆盖率。"""

    active_versions = session.scalar(
        select(func.count())
        .select_from(DocumentRecord)
        .where(
            DocumentRecord.status == "indexed",
            DocumentRecord.current_version_id.is_not(None),
        )
    ) or 0
    ready_versions = session.scalar(
        select(func.count(func.distinct(DocumentRecord.document_id)))
        .select_from(DocumentRecord)
        .where(
            DocumentRecord.status == "indexed",
            DocumentRecord.current_version_id.is_not(None),
            _has_indexed_hierarchical_summary(
                version_id=DocumentRecord.current_version_id,
                chunk_type="document_summary",
            ),
            _has_indexed_hierarchical_summary(
                version_id=DocumentRecord.current_version_id,
                chunk_type="section_summary",
            ),
        )
    ) or 0
    return HierarchicalSummaryCoverage(
        active_versions=int(active_versions),
        ready_versions=int(ready_versions),
        pending_versions=max(int(active_versions) - int(ready_versions), 0),
    )


def _summary_record(spec: ChunkSpec) -> DocumentChunkRecord:
    return DocumentChunkRecord(
        chunk_id=spec.chunk_id,
        version_id=spec.version_id,
        element_id=None,
        parent_chunk_id=None,
        chunk_type=spec.chunk_type,
        chunk_order=spec.chunk_order,
        page_number=spec.page_number,
        heading_path=spec.heading_path,
        content=spec.content,
        normalized_content_hash=spec.normalized_content_hash,
        vector_status="pending",
        extra_metadata=spec.extra_metadata,
    )


def _has_indexed_hierarchical_summary(*, version_id, chunk_type: str):
    return select(DocumentChunkRecord.chunk_id).where(
        DocumentChunkRecord.version_id == version_id,
        DocumentChunkRecord.chunk_type == chunk_type,
        DocumentChunkRecord.vector_status == "indexed",
    ).exists()
