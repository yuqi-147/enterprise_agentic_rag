"""文档上传与索引流程。

上传入口与实际索引已拆分为可独立调用的两步；当前仍由 Web 进程
同步调用，下一步可直接让 Celery Worker 调用 ``execute_document_index``。
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from sqlalchemy.orm import Session
from app.schemas.document import DocumentUploadResponse
from app.rag.loaders.document_loader import load_document
from app.rag.splitters.document_splitter import split_documents
from app.rag.vectorstores.milvus_store import (
    delete_document_vectors,
    get_vector_store,
)
from app.models.document import DocumentRecord
from app.models.document_index_job import DocumentIndexJobRecord
from app.repositories.document_repository import (
    add_document,
    find_duplicate_document,
    get_document_for_indexing,
    mark_document_failed,
    mark_document_indexed,
)
from app.repositories.document_permission_repository import (
    add_document_department_permissions,
    get_document_permission_map,
)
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


class InvalidDocumentPermissionError(ValueError):
    """上传时提交的访问范围或协作部门不合法。"""


class DocumentIndexJobNotFoundError(LookupError):
    """后台索引任务引用了不存在或不匹配的文档。"""


@dataclass(frozen=True)
class CreatedDocumentIndexRequest:
    """上传轻量阶段创建的文档与待执行任务。"""

    document: DocumentRecord
    job: DocumentIndexJobRecord
    allowed_department_ids: list[str]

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

    upload_dir.mkdir(parents=True, exist_ok=True)

    stored_filename = f"{document_id}{suffix}"
    destination = upload_dir / stored_filename
    record = DocumentRecord(
    document_id=document_id,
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

    # 文档、ACL 与任务必须在同一事务内创建，避免出现孤立任务。
    add_document(session, record)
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
    )
    session.commit()

    try:
        destination.write_bytes(content)
    except Exception as error:
        # 数据库记录已提交，文件系统写入失败时也必须让前端得到终态。
        mark_document_failed(
            record,
            error_message=str(error),
        )
        mark_document_index_job_failed(
            job,
            error_message=str(error),
        )
        session.commit()
        raise

    return CreatedDocumentIndexRequest(
        document=record,
        job=job,
        allowed_department_ids=normalized_allowed_departments,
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

    upload_root = upload_dir.resolve()
    source_file = (upload_root / record.stored_filename).resolve()
    if source_file.parent != upload_root:
        raise ValueError("文档存储路径不安全")

    try:
        mark_document_index_job_running(
            job,
            stage="parsing",
            progress=10,
        )
        session.commit()

        documents = load_document(source_file)
        _raise_if_document_index_job_cancelled(session, job)
        update_document_index_job_progress(
            job,
            stage="splitting",
            progress=25,
        )
        session.commit()

        chunks = split_documents(documents)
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
        chunk_ids: list[str] = []
        for chunk in chunks:
            chunk_id = str(uuid4())
            chunk_ids.append(chunk_id)
            chunk.metadata.update(
                {
                    "document_id": record.document_id,
                    "chunk_id": chunk_id,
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
        # 同一任务重试、消息重复投递或人工重新索引时，均先清除旧 Chunk。
        delete_document_vectors(document_id=record.document_id)
        _raise_if_document_index_job_cancelled(session, job)
        get_vector_store().add_documents(documents=chunks, ids=chunk_ids)
        _raise_if_document_index_job_cancelled(session, job)

        mark_document_indexed(record, chunk_count=len(chunks))
        mark_document_index_job_succeeded(job)
        session.commit()
        return record
    except Exception as error:
        session.rollback()
        if isinstance(error, DocumentIndexCancelledError):
            # 取消可能发生在向量写入中；清理已写入或部分写入的 Chunk。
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
        if failed_record is not None:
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
