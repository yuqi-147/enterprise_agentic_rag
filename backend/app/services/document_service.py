"""文档上传与索引流程。

上传入口与实际索引已拆分为可独立调用的两步；当前仍由 Web 进程
同步调用，下一步可直接让 Celery Worker 调用 ``execute_document_index``。
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from langchain_core.documents import Document
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.schemas.document import DocumentUploadResponse
from app.rag.parsers.document_parser import parse_document
from app.rag.parsers.document_parser import ParsedDocument
from app.rag.splitters.parent_child_splitter import build_parent_child_chunks
from app.rag.vectorstores.milvus_store import (
    delete_document_vectors,
    delete_document_version_vectors,
    delete_staging_document_version_vectors,
    get_staging_vector_store,
    get_vector_store,
)
from app.storage.object_storage import (
    build_document_object_key,
    get_object_storage_for_upload_dir,
    materialize_object,
)
from app.models.document import DocumentRecord
from app.models.document_index_job import DocumentIndexJobRecord
from app.models.document_version import DocumentVersionRecord
from app.models.document_chunk import DocumentChunkRecord
from app.repositories.document_repository import (
    add_document,
    add_document_version,
    find_duplicate_document,
    find_duplicate_document_version,
    get_document,
    get_current_document_version,
    get_document_version,
    get_next_document_version_number,
    get_document_for_indexing,
    mark_document_failed,
    mark_document_indexed,
)
from app.repositories.document_permission_repository import (
    add_document_department_permissions,
    get_document_permission_map,
)
from app.repositories.document_content_repository import (
    replace_document_parse_output,
)
from app.repositories.document_chunk_repository import (
    mark_chunks_vector_indexed,
    replace_document_chunks,
)
from app.core.config import get_settings
from app.repositories.user_repository import (
    list_tenant_department_ids,
)
from app.repositories.document_index_job_repository import (
    get_document_index_job,
)
from app.services.document_index_service import (
    DocumentIndexCancelledError,
    create_document_index_job,
    mark_document_index_job_failed,
    mark_document_index_job_running,
    mark_document_index_job_succeeded,
    update_document_index_job_progress,
)
from app.services.outbox_service import (
    cancel_document_index_outbox_event,
    release_document_index_outbox_event,
)
from app.services.incremental_version_service import (
    get_incremental_page_plan,
    load_reusable_page_prefix,
    merge_reused_prefix_and_rebuilt_suffix,
)

ALLOWED_SUFFIXES = {".pdf", ".docx", ".md"}


class UnsupportedDocumentTypeError(ValueError):
    pass


class DocumentTooLargeError(ValueError):
    pass

class DuplicateDocumentError(ValueError):
    """同一租户重复上传了内容完全相同的文档。"""

    def __init__(self, document_id: str):
        self.document_id = document_id
        super().__init__(
            f"相同文档已经存在，document_id={document_id}"
        )


class DuplicateDocumentVersionError(ValueError):
    """待上传内容与同一逻辑文档的已有版本完全一致。"""

    def __init__(self, version_id: str):
        self.version_id = version_id
        super().__init__(f"相同内容已存在于版本 version_id={version_id}")


class DocumentVersionUploadNotAllowedError(LookupError):
    """请求方无权向指定逻辑文档创建新版本。"""


class DocumentVersionValidationError(ValueError):
    """staging 版本没有通过激活前完整性校验。"""


class InvalidDocumentPermissionError(ValueError):
    """上传时提交的访问范围或协作部门不合法。"""


class DocumentIndexJobNotFoundError(LookupError):
    """后台索引任务引用了不存在或不匹配的文档。"""


@dataclass(frozen=True)
class CreatedDocumentIndexRequest:
    """上传轻量阶段创建的文档与待执行任务。"""

    document: DocumentRecord
    version: DocumentVersionRecord
    job: DocumentIndexJobRecord
    allowed_department_ids: list[str]


@dataclass(frozen=True)
class IncrementalParseResult:
    parsed_document: ParsedDocument
    total_page_count: int
    reused_page_count: int
    rebuild_page_count: int

def create_document_index_request(
    *,
    filename: str,
    content_type: str | None,
    content: bytes,
    upload_dir: Path,
    max_size_mb: int,
    tenant_id: str,
    department_id: str,
    owner_id: str,
    uploader_role: str,
    visibility: str,
    allowed_department_ids: list[str],
    session: Session,
) -> CreatedDocumentIndexRequest:
    """校验并持久化原始文件、文档记录与排队任务。

    本函数不解析文件、不调用 Embedding 或 Milvus；因此可以由上传 API
    快速完成，并在下一步改为把返回的 job 投递至 Celery。
    """
    safe_filename = Path(filename).name
    suffix = Path(safe_filename).suffix.lower()

    if suffix not in ALLOWED_SUFFIXES:
        raise UnsupportedDocumentTypeError(
            "只支持 PDF、DOCX 和 Markdown 文件"
        )

    max_size_bytes = max_size_mb * 1024 * 1024

    if len(content) > max_size_bytes:
        raise DocumentTooLargeError(
            f"文件不能超过 {max_size_mb} MB"
        )

    if visibility not in {"department", "restricted", "internal"}:
        raise InvalidDocumentPermissionError("不支持的文档访问范围")

    normalized_allowed_departments = sorted(
        {
            item.strip()
            for item in allowed_department_ids
            if item.strip() and item.strip() != department_id
        }
    )

    if visibility == "internal" and uploader_role == "department_admin":
        raise InvalidDocumentPermissionError(
            "部门管理员不能将文档开放给整个租户"
        )

    if visibility == "restricted":
        if not normalized_allowed_departments:
            raise InvalidDocumentPermissionError(
                "指定部门可见时至少需要选择一个协作部门"
            )

        tenant_departments = set(
            list_tenant_department_ids(
                session,
                tenant_id=tenant_id,
            )
        )
        unknown_departments = sorted(
            set(normalized_allowed_departments) - tenant_departments
        )

        if unknown_departments:
            raise InvalidDocumentPermissionError(
                "以下部门不属于当前租户："
                + ", ".join(unknown_departments)
            )

    elif normalized_allowed_departments:
        raise InvalidDocumentPermissionError(
            "只有指定部门可见时才能填写协作部门"
        )

    # 根据文件内容计算SHA-256，而不是只比较文件名
    file_hash = sha256(content).hexdigest()

    existing_document = find_duplicate_document(
    session,
    tenant_id=tenant_id,
    file_hash=file_hash,
)

    if existing_document is not None:
        raise DuplicateDocumentError(
        existing_document.document_id
    )

    document_id = str(uuid4())
    version_id = str(uuid4())

    # 文件名由版本 ID 派生，使未来的新版本不会覆盖旧版本原件。
    stored_filename = f"{version_id}{suffix}"
    record = DocumentRecord(
    document_id=document_id,
    title=safe_filename,
    filename=safe_filename,
    stored_filename=stored_filename,
    content_type=content_type,
    size=len(content),
    file_hash=file_hash,
    tenant_id=tenant_id,
    department_id=department_id,
    owner_id=owner_id,
    visibility=visibility,
    status="processing",
    chunk_count=0,
)

    # 文档、version 1、ACL 与任务必须在同一事务内创建，避免出现孤立任务。
    add_document(session, record)
    version = DocumentVersionRecord(
        version_id=version_id,
        document_id=document_id,
        version_number=1,
        filename=safe_filename,
        stored_filename=stored_filename,
        content_type=content_type,
        size=len(content),
        file_hash=file_hash,
        status="processing",
        chunk_count=0,
        permission_snapshot={
            "tenant_id": tenant_id,
            "department_id": department_id,
            "owner_id": owner_id,
            "visibility": visibility,
            "allowed_department_ids": normalized_allowed_departments,
        },
    )
    add_document_version(session, version)
    record.current_version_id = version.version_id
    add_document_department_permissions(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
        department_ids=normalized_allowed_departments,
        granted_by=owner_id,
    )
    job = create_document_index_job(
        session,
        document_id=document_id,
        version_id=version_id,
        dispatch_ready=False,
    )
    session.commit()

    try:
        object_key = build_document_object_key(
            tenant_id=tenant_id,
            document_id=document_id,
            version_id=version_id,
            suffix=suffix,
        )
        version.storage_uri = get_object_storage_for_upload_dir(
            upload_dir
        ).put_bytes(
            object_key=object_key,
            content=content,
            content_type=content_type,
        )
        release_document_index_outbox_event(session, job_id=job.job_id)
        session.commit()
    except Exception as error:
        # 数据库记录已提交，文件系统写入失败时也必须让前端得到终态。
        session.rollback()
        failed_record = get_document_for_indexing(
            session,
            document_id=document_id,
        )
        failed_version = get_current_document_version(
            session,
            document=failed_record,
        ) if failed_record is not None else None
        if failed_record is None:
            raise
        mark_document_failed(
            failed_record,
            error_message=str(error),
        )
        if failed_version is not None:
            failed_version.status = "failed"
            failed_version.error_message = str(error)[:2000]
        mark_document_index_job_failed(
            job,
            error_message=str(error),
        )
        cancel_document_index_outbox_event(session, job_id=job.job_id)
        session.commit()
        raise

    return CreatedDocumentIndexRequest(
        document=record,
        version=version,
        job=job,
        allowed_department_ids=normalized_allowed_departments,
    )


def create_document_version_index_request(
    *,
    document_id: str,
    filename: str,
    content_type: str | None,
    content: bytes,
    upload_dir: Path,
    max_size_mb: int,
    tenant_id: str,
    manager_department_id: str | None,
    session: Session,
) -> CreatedDocumentIndexRequest:
    """为既有逻辑文档创建不可变的新版本与异步索引任务。

    ACL 继承逻辑文档并写入版本快照；新版本在完成 staging 前绝不修改
    ``current_version_id``，因此旧版本始终可正常检索。
    """

    record = get_document(session, document_id=document_id, tenant_id=tenant_id)
    if record is None or (
        manager_department_id is not None
        and record.department_id != manager_department_id
    ):
        raise DocumentVersionUploadNotAllowedError("文档不存在或无权上传新版本")

    safe_filename = Path(filename).name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise UnsupportedDocumentTypeError("只支持 PDF、DOCX 和 Markdown 文件")
    if len(content) > max_size_mb * 1024 * 1024:
        raise DocumentTooLargeError(f"文件不能超过 {max_size_mb} MB")

    file_hash = sha256(content).hexdigest()
    duplicate = find_duplicate_document_version(
        session,
        document_id=document_id,
        file_hash=file_hash,
    )
    if duplicate is not None:
        raise DuplicateDocumentVersionError(duplicate.version_id)

    version_id = str(uuid4())
    version = DocumentVersionRecord(
        version_id=version_id,
        document_id=document_id,
        version_number=get_next_document_version_number(
            session,
            document_id=document_id,
        ),
        filename=safe_filename,
        stored_filename=f"{version_id}{suffix}",
        content_type=content_type,
        size=len(content),
        file_hash=file_hash,
        status="processing",
        permission_snapshot={
            "tenant_id": record.tenant_id,
            "department_id": record.department_id,
            "owner_id": record.owner_id,
            "visibility": record.visibility,
            "allowed_department_ids": get_document_permission_map(
                session,
                document_ids=[record.document_id],
            ).get(record.document_id, []),
        },
    )
    add_document_version(session, version)
    job = create_document_index_job(
        session,
        document_id=document_id,
        version_id=version_id,
        dispatch_ready=False,
    )
    session.commit()

    try:
        object_key = build_document_object_key(
            tenant_id=tenant_id,
            document_id=document_id,
            version_id=version_id,
            suffix=suffix,
        )
        version.storage_uri = get_object_storage_for_upload_dir(upload_dir).put_bytes(
            object_key=object_key,
            content=content,
            content_type=content_type,
        )
        release_document_index_outbox_event(session, job_id=job.job_id)
        session.commit()
    except Exception as error:
        session.rollback()
        failed_version = get_document_version(
            session,
            document_id=document_id,
            version_id=version_id,
        )
        failed_job = get_document_index_job(
            session,
            job_id=job.job_id,
            document_id=document_id,
        )
        if failed_version is not None:
            failed_version.status = "failed"
            failed_version.error_message = str(error)[:2000]
        if failed_job is not None:
            mark_document_index_job_failed(failed_job, error_message=str(error))
        cancel_document_index_outbox_event(session, job_id=job.job_id)
        session.commit()
        raise

    return CreatedDocumentIndexRequest(
        document=record,
        version=version,
        job=job,
        allowed_department_ids=(version.permission_snapshot or {}).get(
            "allowed_department_ids", []
        ),
    )


def _get_staged_version_vector_documents(
    session: Session,
    *,
    document: DocumentRecord,
    version: DocumentVersionRecord,
) -> tuple[list[Document], list[str]]:
    """从已持久化的 Child Chunk 重建主索引写入数据。

    这里刻意不复用内存中的解析对象：激活只依赖 staging 后落库的数据，
    重试 Worker 或独立激活任务都可以得到相同结果。
    """

    chunks = list(
        session.scalars(
            select(DocumentChunkRecord)
            .where(
                DocumentChunkRecord.version_id == version.version_id,
                DocumentChunkRecord.parent_chunk_id.is_not(None),
            )
            .order_by(DocumentChunkRecord.chunk_order)
        )
    )
    allowed_department_ids = get_document_permission_map(
        session,
        document_ids=[document.document_id],
    ).get(document.document_id, [])
    return (
        [
            Document(
                page_content=chunk.content,
                metadata={
                    "chunk_id": chunk.chunk_id,
                    "parent_chunk_id": chunk.parent_chunk_id,
                    "version_id": version.version_id,
                    "chunk_type": chunk.chunk_type,
                    "element_id": chunk.element_id,
                    "page_number": chunk.page_number,
                    "heading_path": chunk.heading_path or [],
                    "chunk_index": chunk.chunk_order,
                    "document_id": document.document_id,
                    "tenant_id": document.tenant_id,
                    "department_id": document.department_id,
                    "owner_id": document.owner_id,
                    "visibility": document.visibility,
                    "allowed_department_ids": allowed_department_ids,
                    "filename": version.filename,
                },
            )
            for chunk in chunks
        ],
        [chunk.chunk_id for chunk in chunks],
    )


def _validate_staged_document_version(
    session: Session,
    *,
    document: DocumentRecord,
    version: DocumentVersionRecord,
) -> None:
    """执行激活前最小完整性校验，失败时 current_version 不得变化。"""

    if version.status != "staged":
        raise DocumentVersionValidationError("只有 staging 完成的版本可以激活")
    if not version.storage_uri:
        raise DocumentVersionValidationError("版本缺少原文件存储地址")
    snapshot = version.permission_snapshot or {}
    if snapshot.get("tenant_id") != document.tenant_id:
        raise DocumentVersionValidationError("版本权限快照与逻辑文档租户不一致")

    child_count = session.scalar(
        select(func.count())
        .select_from(DocumentChunkRecord)
        .where(
            DocumentChunkRecord.version_id == version.version_id,
            DocumentChunkRecord.parent_chunk_id.is_not(None),
        )
    ) or 0
    indexed_child_count = session.scalar(
        select(func.count())
        .select_from(DocumentChunkRecord)
        .where(
            DocumentChunkRecord.version_id == version.version_id,
            DocumentChunkRecord.parent_chunk_id.is_not(None),
            DocumentChunkRecord.vector_status == "indexed",
        )
    ) or 0
    if child_count == 0:
        raise DocumentVersionValidationError("解析结果没有可检索的 Child Chunk")
    if child_count != version.chunk_count or indexed_child_count != child_count:
        raise DocumentVersionValidationError(
            "staging 校验失败：Chunk 数量或向量状态不完整"
        )


def activate_staged_document_version(
    session: Session,
    *,
    document: DocumentRecord,
    version: DocumentVersionRecord,
) -> None:
    """将经校验的新版本切换为 current，并归档旧版本。

    新版本先写入主索引，再更新数据库 current_version_id。检索端会依据
    current_version_id 二次过滤，因此写入期间不会召回尚未激活的新内容；
    归档向量的物理清理由切换提交后执行，清理失败也不会泄露历史版本。
    """

    _validate_staged_document_version(
        session,
        document=document,
        version=version,
    )
    vector_documents, vector_ids = _get_staged_version_vector_documents(
        session,
        document=document,
        version=version,
    )
    if len(vector_ids) != version.chunk_count:
        raise DocumentVersionValidationError("staging Chunk 数与待激活向量不一致")

    prior_version = get_current_document_version(session, document=document)
    # 主索引写入若失败，数据库仍保留旧 current；异常处理会清理部分新向量。
    get_vector_store().add_documents(documents=vector_documents, ids=vector_ids)

    document.current_version_id = version.version_id
    document.title = version.filename
    document.filename = version.filename
    document.stored_filename = version.stored_filename
    document.content_type = version.content_type
    document.size = version.size
    document.file_hash = version.file_hash
    mark_document_indexed(document, chunk_count=version.chunk_count)
    version.status = "active"
    version.activated_at = datetime.now(timezone.utc)
    version.error_message = None
    if prior_version is not None and prior_version.version_id != version.version_id:
        prior_version.status = "archived"
    session.commit()

    # 清理失败时历史向量仍被 current_version 过滤，不影响线上正确性；下次
    # maintenance 任务可再次按 archived 版本清理。
    if prior_version is not None and prior_version.version_id != version.version_id:
        try:
            delete_document_version_vectors(
                document_id=document.document_id,
                version_id=prior_version.version_id,
            )
        except Exception:
            pass
    try:
        delete_staging_document_version_vectors(
            document_id=document.document_id,
            version_id=version.version_id,
        )
    except Exception:
        pass


def _parse_version_with_incremental_reuse(
    session: Session,
    *,
    source_file: Path,
    current_version: DocumentVersionRecord,
    settings,
):
    """先指纹扫描，再复用连续未变化页并仅解析受影响后缀。"""

    if source_file.suffix.lower() != ".pdf":
        parsed_document = parse_document(
            source_file,
            table_row_group_size=settings.table_row_group_size,
        )
        return IncrementalParseResult(
            parsed_document=parsed_document,
            total_page_count=len(parsed_document.page_fingerprints),
            reused_page_count=0,
            rebuild_page_count=len(parsed_document.page_fingerprints),
        )
    fingerprint_document = parse_document(
        source_file,
        table_row_group_size=settings.table_row_group_size,
        fingerprints_only=True,
    )
    page_plan = get_incremental_page_plan(
        session,
        previous_version_id=current_version.version_id,
        parsed_document=fingerprint_document,
    )
    if page_plan.is_full_rebuild:
        parsed_document = parse_document(
            source_file,
            table_row_group_size=settings.table_row_group_size,
        )
        return IncrementalParseResult(
            parsed_document=parsed_document,
            total_page_count=len(parsed_document.page_fingerprints),
            reused_page_count=0,
            rebuild_page_count=len(parsed_document.page_fingerprints),
        )

    reused_prefix = load_reusable_page_prefix(
        session,
        previous_version_id=current_version.version_id,
        reusable_page_numbers=page_plan.reusable_page_numbers,
    )
    rebuilt_suffix = parse_document(
        source_file,
        table_row_group_size=settings.table_row_group_size,
        page_numbers=set(page_plan.rebuild_page_numbers),
        initial_element_order=reused_prefix.next_element_order,
        initial_heading_path=reused_prefix.heading_path,
    )
    parsed_document = merge_reused_prefix_and_rebuilt_suffix(
        reused_prefix=reused_prefix,
        rebuilt_suffix=rebuilt_suffix,
        page_fingerprints=fingerprint_document.page_fingerprints,
    )
    return IncrementalParseResult(
        parsed_document=parsed_document,
        total_page_count=len(fingerprint_document.page_fingerprints),
        reused_page_count=len(page_plan.reusable_page_numbers),
        rebuild_page_count=len(page_plan.rebuild_page_numbers),
    )


def execute_document_index(
    session: Session,
    *,
    document_id: str,
    job_id: str,
    upload_dir: Path,
    mark_failure: bool = True,
) -> DocumentRecord:
    """执行耗时索引工作，可从同步 API 或后续 Celery Task 调用。

    Worker 重试时由 Celery 决定何时将任务标记为最终失败，因此会传入
    ``mark_failure=False``；同步调用则保持立即记录失败的既有行为。
    """

    record = get_document_for_indexing(
        session,
        document_id=document_id,
    )
    job = get_document_index_job(
        session,
        job_id=job_id,
        document_id=document_id,
    )
    if record is None or job is None:
        raise DocumentIndexJobNotFoundError("文档或索引任务不存在")

    # Celery 至少一次投递；收到已成功或已取消任务时安全退出。
    if job.status in {"succeeded", "cancelled"}:
        return record
    if job.status == "failed":
        raise DocumentIndexJobNotFoundError("索引任务已失败，请创建新的重试任务")

    version = (
        get_document_version(
            session,
            document_id=document_id,
            version_id=job.version_id,
        )
        if job.version_id is not None
        else get_current_document_version(session, document=record)
    )
    is_staging_version = (
        version is not None
        and record.current_version_id is not None
        and version.version_id != record.current_version_id
    )
    staging_version_activated = False
    settings = get_settings()

    try:
        mark_document_index_job_running(
            job,
            stage="parsing",
            progress=10,
        )
        session.commit()

        with materialize_object(
            storage_uri=version.storage_uri if version is not None else None,
            legacy_filename=record.stored_filename,
            upload_dir=upload_dir,
        ) as source_file:
            current_version = get_current_document_version(session, document=record)
            parse_result = (
                _parse_version_with_incremental_reuse(
                    session,
                    source_file=source_file,
                    current_version=current_version,
                    settings=settings,
                )
                if is_staging_version and current_version is not None
                else IncrementalParseResult(
                    parsed_document=parse_document(
                        source_file,
                        table_row_group_size=settings.table_row_group_size,
                    ),
                    total_page_count=0,
                    reused_page_count=0,
                    rebuild_page_count=0,
                )
            )
        parsed_document = parse_result.parsed_document
        if parse_result.total_page_count == 0:
            parse_result = IncrementalParseResult(
                parsed_document=parsed_document,
                total_page_count=len(parsed_document.page_fingerprints),
                reused_page_count=0,
                rebuild_page_count=len(parsed_document.page_fingerprints),
            )
        element_ids: dict[str, str] = {}
        if version is not None:
            element_ids = replace_document_parse_output(
                session,
                document_id=record.document_id,
                tenant_id=record.tenant_id,
                version=version,
                parsed_document=parsed_document,
                storage=get_object_storage_for_upload_dir(upload_dir),
            )
            session.commit()
        _raise_if_document_index_job_cancelled(session, job)
        update_document_index_job_progress(
            job,
            stage="splitting",
            progress=25,
        )
        session.commit()

        if version is None:
            raise DocumentIndexJobNotFoundError("文档缺少当前版本，无法构建父子 Chunk")
        parent_child_chunks = build_parent_child_chunks(
            parsed_document=parsed_document,
            element_ids=element_ids,
            version_id=version.version_id,
            child_chunk_size=settings.child_chunk_size_chars,
            child_chunk_overlap=settings.child_chunk_overlap_chars,
            parent_max_chars=settings.parent_chunk_max_chars,
            document_title=record.filename,
            document_summary_max_chars=settings.retrieval_document_summary_max_chars,
            section_summary_max_chars=settings.retrieval_section_summary_max_chars,
        )
        replace_document_chunks(
            session,
            version_id=version.version_id,
            chunks=parent_child_chunks.chunks,
        )
        session.commit()
        _raise_if_document_index_job_cancelled(session, job)
        update_document_index_job_progress(
            job,
            stage="embedding",
            progress=40,
        )
        session.commit()

        allowed_department_ids = get_document_permission_map(
            session,
            document_ids=[record.document_id],
        ).get(record.document_id, [])
        for chunk in parent_child_chunks.vector_documents:
            chunk.metadata.update(
                {
                    "document_id": record.document_id,
                    "tenant_id": record.tenant_id,
                    "department_id": record.department_id,
                    "owner_id": record.owner_id,
                    "visibility": record.visibility,
                    "allowed_department_ids": allowed_department_ids,
                    "filename": record.filename,
                }
            )

        update_document_index_job_progress(
            job,
            stage="vector_storing",
            progress=90,
        )
        session.commit()
        if is_staging_version:
            # 新版本先写入独立集合：失败、取消、解析质量问题均不会碰线上集合。
            update_document_index_job_progress(
                job,
                stage="staging",
                progress=90,
            )
            session.commit()
            delete_document_version_vectors(
                document_id=record.document_id,
                version_id=version.version_id,
            )
            _raise_if_document_index_job_cancelled(session, job)
            get_staging_vector_store().add_documents(
                documents=parent_child_chunks.vector_documents,
                ids=parent_child_chunks.vector_ids,
            )
        else:
            # 初次上传及旧版重建沿用现有主索引写入路径。
            delete_document_vectors(document_id=record.document_id)
            _raise_if_document_index_job_cancelled(session, job)
            get_vector_store().add_documents(
                documents=parent_child_chunks.vector_documents,
                ids=parent_child_chunks.vector_ids,
            )
        _raise_if_document_index_job_cancelled(session, job)

        mark_chunks_vector_indexed(
            session,
            chunk_ids=parent_child_chunks.vector_ids,
            embedding_model_version=settings.embedding_model_name,
        )

        if is_staging_version:
            version.status = "staged"
            version.chunk_count = len(parent_child_chunks.child_vector_ids)
            version.total_page_count = parse_result.total_page_count
            version.reused_page_count = parse_result.reused_page_count
            version.rebuild_page_count = parse_result.rebuild_page_count
            version.embedding_model_version = settings.embedding_model_name
            version.error_message = None
            # staging 向量、关系型 Chunk 和 ACL 均已完成后才允许切主版本。
            session.commit()
            _raise_if_document_index_job_cancelled(session, job)
            update_document_index_job_progress(
                job,
                stage="validating",
                progress=95,
            )
            session.commit()
            _validate_staged_document_version(
                session,
                document=record,
                version=version,
            )
            update_document_index_job_progress(
                job,
                stage="activating",
                progress=98,
            )
            session.commit()
            activate_staged_document_version(
                session,
                document=record,
                version=version,
            )
            staging_version_activated = True
        else:
            mark_document_indexed(
                record,
                chunk_count=len(parent_child_chunks.child_vector_ids),
            )
            if version is not None:
                version.status = "active"
                version.chunk_count = len(parent_child_chunks.child_vector_ids)
                version.total_page_count = parse_result.total_page_count
                version.reused_page_count = parse_result.reused_page_count
                version.rebuild_page_count = parse_result.rebuild_page_count
                version.embedding_model_version = settings.embedding_model_name
                version.error_message = None
        # activate_staged_document_version 会单独提交切换事务；这里再提交任务
        # 终态，使任务审计与 current_version 切换均可独立恢复。
        mark_document_index_job_succeeded(job)
        session.commit()
        return record
    except Exception as error:
        session.rollback()
        if isinstance(error, DocumentIndexCancelledError):
            # 取消新版本只清理 staging，绝不能影响逻辑文档当前线上版本。
            if (
                is_staging_version
                and version is not None
                and not staging_version_activated
            ):
                delete_document_version_vectors(
                    document_id=document_id,
                    version_id=version.version_id,
                )
            else:
                delete_document_vectors(document_id=document_id)
        if not mark_failure:
            raise
        # rollback 后重新读取，确保将失败状态写入独立的新事务。
        failed_record = get_document_for_indexing(
            session,
            document_id=document_id,
        )
        failed_job = get_document_index_job(
            session,
            job_id=job_id,
            document_id=document_id,
        )
        if failed_record is not None and not staging_version_activated:
            failed_version = (
                get_document_version(
                    session,
                    document_id=document_id,
                    version_id=failed_job.version_id,
                )
                if failed_job is not None and failed_job.version_id is not None
                else get_current_document_version(session, document=failed_record)
            )
            if failed_version is not None:
                failed_version.status = "failed"
                failed_version.error_message = (
                    str(error) or error.__class__.__name__
                )[:2000]
            # 新版本失败时，旧 current_version 仍必须继续提供服务。
            if failed_version is None or (
                failed_version.version_id == failed_record.current_version_id
            ):
                mark_document_failed(
                    failed_record,
                    error_message=str(error) or error.__class__.__name__,
                )
        if failed_job is not None and failed_job.status not in {
            "succeeded",
            "failed",
            "cancelled",
        }:
            mark_document_index_job_failed(
                failed_job,
                error_message=str(error) or error.__class__.__name__,
            )
        session.commit()
        raise


def _raise_if_document_index_job_cancelled(
    session: Session,
    job: DocumentIndexJobRecord,
) -> None:
    """从数据库刷新状态，识别其他进程发起的取消请求。"""

    session.refresh(job)
    if job.status == "cancelled":
        raise DocumentIndexCancelledError("索引任务已被用户取消")


def record_document_index_retry(
    session: Session,
    *,
    document_id: str,
    job_id: str,
    retry_count: int,
    error_message: str,
) -> None:
    """记录一次短暂故障后的排队重试，事务由调用方提交。"""

    job = get_document_index_job(
        session,
        job_id=job_id,
        document_id=document_id,
    )
    if job is None:
        raise DocumentIndexJobNotFoundError("索引任务不存在")
    if job.status in {"succeeded", "cancelled", "failed"}:
        return

    job.status = "queued"
    job.retry_count = retry_count
    job.error_message = error_message[:2000]


def mark_document_index_terminal_failure(
    session: Session,
    *,
    document_id: str,
    job_id: str,
    error_message: str,
) -> None:
    """在重试次数耗尽或确定性异常时写入文档和任务的最终失败状态。"""

    record = get_document_for_indexing(
        session,
        document_id=document_id,
    )
    job = get_document_index_job(
        session,
        job_id=job_id,
        document_id=document_id,
    )
    if record is None or job is None:
        raise DocumentIndexJobNotFoundError("文档或索引任务不存在")
    if job.status in {"succeeded", "cancelled", "failed"}:
        return

    normalized_error = error_message or "索引任务执行失败"
    failed_version = (
        get_document_version(
            session,
            document_id=document_id,
            version_id=job.version_id,
        )
        if job.version_id is not None
        else get_current_document_version(session, document=record)
    )
    if failed_version is not None:
        failed_version.status = "failed"
        failed_version.error_message = normalized_error[:2000]
    # 后台新版本失败不能让旧的 active 逻辑文档显示为失败。
    if failed_version is None or failed_version.version_id == record.current_version_id:
        mark_document_failed(record, error_message=normalized_error)
    mark_document_index_job_failed(job, error_message=normalized_error)


def save_document(
    *,
    filename: str,
    content_type: str | None,
    content: bytes,
    upload_dir: Path,
    max_size_mb: int,
    tenant_id: str,
    department_id: str,
    owner_id: str,
    uploader_role: str,
    visibility: str,
    allowed_department_ids: list[str],
    session: Session,
) -> DocumentUploadResponse:
    """兼容当前同步上传接口的过渡包装。

    下一步改为返回 ``CreatedDocumentIndexRequest`` 并投递后台任务；在此
    之前保留既有 API 契约，调用端无需同步改动。
    """

    request = create_document_index_request(
        filename=filename,
        content_type=content_type,
        content=content,
        upload_dir=upload_dir,
        max_size_mb=max_size_mb,
        tenant_id=tenant_id,
        department_id=department_id,
        owner_id=owner_id,
        uploader_role=uploader_role,
        visibility=visibility,
        allowed_department_ids=allowed_department_ids,
        session=session,
    )
    # 此兼容同步路径自行执行索引，不应再由 Outbox 重复投递。
    cancel_document_index_outbox_event(session, job_id=request.job.job_id)
    session.commit()
    record = execute_document_index(
        session,
        document_id=request.document.document_id,
        job_id=request.job.job_id,
        upload_dir=upload_dir,
    )

    return DocumentUploadResponse(
        document_id=record.document_id,
        job_id=request.job.job_id,
        filename=record.filename,
        content_type=record.content_type,
        size=record.size,
        status="indexed",
        chunk_count=record.chunk_count,
        department_id=record.department_id,
        visibility=record.visibility,
        allowed_department_ids=request.allowed_department_ids,
    )
