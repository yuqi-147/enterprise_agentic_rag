"""文档索引任务的生命周期服务。"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.document_index_job import DocumentIndexJobRecord
from app.repositories.document_repository import get_document, get_document_version
from app.repositories.document_index_job_repository import (
    add_document_index_job,
    get_latest_document_index_job,
)
from app.services.outbox_service import (
    cancel_document_index_outbox_event,
    create_document_index_outbox_event,
)
from app.schemas.index_job import IndexJobStage


class InvalidIndexJobStateError(ValueError):
    """调用方试图对已结束任务做不合法的状态变更。"""


_TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


class DocumentIndexJobNotFoundError(LookupError):
    """当前租户和管理范围内不存在可查询的索引任务。"""


class DocumentIndexRetryNotAllowedError(ValueError):
    """当前文档状态不允许创建重新索引任务。"""


class DocumentIndexCancelledError(RuntimeError):
    """Worker 在安全检查点发现任务已被用户取消。"""


def get_latest_document_index_job_status(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    department_id: str | None,
) -> DocumentIndexJobRecord:
    """读取最新任务，并复用文档管理边界避免任务状态越权。"""

    document = get_document(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
    )
    if document is None or (
        department_id is not None
        and document.department_id != department_id
    ):
        raise DocumentIndexJobNotFoundError("文档不存在或无权查看索引状态")

    job = get_latest_document_index_job(
        session,
        document_id=document_id,
    )
    if job is None:
        raise DocumentIndexJobNotFoundError("该文档没有索引任务")
    return job


def create_document_index_job(
    session: Session,
    *,
    document_id: str,
    version_id: str | None = None,
    dispatch_ready: bool = True,
) -> DocumentIndexJobRecord:
    """创建待投递的任务，但不提交，以便与文档创建同事务完成。"""

    job = DocumentIndexJobRecord(
        job_id=str(uuid4()),
        document_id=document_id,
        version_id=version_id,
        status="queued",
        stage="saving",
        progress=0,
        retry_count=0,
    )
    job = add_document_index_job(session, job)
    # 与 job 同一数据库事务提交：无论 API 在提交后何时崩溃，事件都可由
    # Dispatcher 扫描到。首传文件在对象存储完成前保持 awaiting_storage。
    create_document_index_outbox_event(
        session,
        document_id=document_id,
        job_id=job.job_id,
        ready_for_dispatch=dispatch_ready,
    )
    return job


def create_document_index_retry(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    department_id: str | None,
) -> DocumentIndexJobRecord:
    """为失败文档创建一条新的索引任务，不覆盖原有任务审计记录。"""

    document = get_document(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
    )
    if document is None or (
        department_id is not None
        and document.department_id != department_id
    ):
        raise DocumentIndexJobNotFoundError("文档不存在或无权重新索引")
    if document.status != "failed":
        raise DocumentIndexRetryNotAllowedError(
            "只有索引失败的文档可以重新索引"
        )

    document.status = "processing"
    document.chunk_count = 0
    document.error_message = None
    return create_document_index_job(
        session,
        document_id=document.document_id,
        dispatch_ready=True,
    )


def create_document_version_index_retry(
    session: Session,
    *,
    document_id: str,
    version_id: str,
    tenant_id: str,
    department_id: str | None,
) -> DocumentIndexJobRecord:
    """为失败的新版本原地创建索引任务，不影响仍在线的 current version。"""

    document = get_document(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
    )
    if document is None or (
        department_id is not None
        and document.department_id != department_id
    ):
        raise DocumentIndexJobNotFoundError("文档不存在或无权重新索引")

    version = get_document_version(
        session,
        document_id=document_id,
        version_id=version_id,
    )
    if version is None:
        raise DocumentIndexJobNotFoundError("文档版本不存在或无权重新索引")
    if version.status != "failed":
        raise DocumentIndexRetryNotAllowedError("只有索引失败的版本可以重新索引")

    version.status = "processing"
    version.chunk_count = 0
    version.error_message = None
    return create_document_index_job(
        session,
        document_id=document.document_id,
        version_id=version.version_id,
        dispatch_ready=True,
    )


def cancel_document_index_job(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    department_id: str | None,
) -> DocumentIndexJobRecord:
    """取消最新的排队或运行任务，并让文档进入可重试的失败状态。"""

    document = get_document(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
    )
    if document is None or (
        department_id is not None
        and document.department_id != department_id
    ):
        raise DocumentIndexJobNotFoundError("文档不存在或无权取消索引")

    job = get_latest_document_index_job(session, document_id=document_id)
    if job is None:
        raise DocumentIndexJobNotFoundError("该文档没有索引任务")
    if job.status not in {"queued", "running"}:
        raise InvalidIndexJobStateError("只有排队或运行中的任务可以取消")

    mark_document_index_job_cancelled(job)
    cancel_document_index_outbox_event(session, job_id=job.job_id)
    cancelled_version = (
        get_document_version(
            session,
            document_id=document.document_id,
            version_id=job.version_id,
        )
        if job.version_id is not None
        else None
    )
    if cancelled_version is not None:
        cancelled_version.status = "failed"
        cancelled_version.error_message = "索引任务已被用户取消"
    # 只取消新版本时，当前 active 文档必须保持 indexed 状态。
    if cancelled_version is None or (
        cancelled_version.version_id == document.current_version_id
    ):
        document.status = "failed"
        document.error_message = "索引任务已被用户取消"
    return job


def set_celery_task_id(
    job: DocumentIndexJobRecord,
    *,
    celery_task_id: str,
) -> None:
    """写入队列返回的任务 ID，供排障与取消任务使用。"""

    if job.status != "queued":
        raise InvalidIndexJobStateError("只有排队中的任务可以关联 Celery 任务")
    job.celery_task_id = celery_task_id


def mark_document_index_job_running(
    job: DocumentIndexJobRecord,
    *,
    stage: IndexJobStage = "parsing",
    progress: int = 10,
) -> None:
    """标记 Worker 已开始处理任务。"""

    if job.status in _TERMINAL_STATUSES:
        raise InvalidIndexJobStateError("已结束的任务不能重新开始")
    _validate_progress(progress)
    job.status = "running"
    job.stage = stage
    job.progress = progress
    job.started_at = job.started_at or datetime.now(timezone.utc)
    job.error_message = None


def update_document_index_job_progress(
    job: DocumentIndexJobRecord,
    *,
    stage: IndexJobStage,
    progress: int,
) -> None:
    """更新正在执行任务的阶段与进度，不负责提交事务。"""

    if job.status != "running":
        raise InvalidIndexJobStateError("只有运行中的任务可以更新进度")
    _validate_progress(progress)
    if progress < job.progress:
        raise InvalidIndexJobStateError("任务进度不能倒退")
    job.stage = stage
    job.progress = progress


def mark_document_index_job_succeeded(job: DocumentIndexJobRecord) -> None:
    """标记索引已经完整写入向量库。"""

    if job.status != "running":
        raise InvalidIndexJobStateError("只有运行中的任务可以完成")
    job.status = "succeeded"
    job.stage = "vector_storing"
    job.progress = 100
    job.finished_at = datetime.now(timezone.utc)
    job.error_message = None


def mark_document_index_job_failed(
    job: DocumentIndexJobRecord,
    *,
    error_message: str,
) -> None:
    """记录可展示、长度受限的失败信息。"""

    if job.status in _TERMINAL_STATUSES:
        raise InvalidIndexJobStateError("已结束的任务不能再次失败")
    job.status = "failed"
    job.error_message = error_message[:2000]
    job.finished_at = datetime.now(timezone.utc)


def mark_document_index_job_cancelled(job: DocumentIndexJobRecord) -> None:
    """标记未完成任务已被用户取消。"""

    if job.status in _TERMINAL_STATUSES:
        raise InvalidIndexJobStateError("已结束的任务不能取消")
    job.status = "cancelled"
    job.finished_at = datetime.now(timezone.utc)


def _validate_progress(progress: int) -> None:
    if not 0 <= progress <= 100:
        raise ValueError("任务进度必须在 0 到 100 之间")
