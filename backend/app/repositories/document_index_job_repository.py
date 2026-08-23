"""文档索引任务的数据访问层。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document_index_job import DocumentIndexJobRecord


def add_document_index_job(
    session: Session,
    job: DocumentIndexJobRecord,
) -> DocumentIndexJobRecord:
    """将新任务加入当前事务；提交时机由服务层调用方决定。"""

    session.add(job)
    session.flush()
    return job


def get_document_index_job(
    session: Session,
    *,
    job_id: str,
    document_id: str,
) -> DocumentIndexJobRecord | None:
    """读取指定文档的某一次任务，避免仅凭 job_id 关联到其他文档。"""

    statement = select(DocumentIndexJobRecord).where(
        DocumentIndexJobRecord.job_id == job_id,
        DocumentIndexJobRecord.document_id == document_id,
    )
    return session.scalar(statement)


def get_latest_document_index_job(
    session: Session,
    *,
    document_id: str,
) -> DocumentIndexJobRecord | None:
    """返回一份文档最近创建的索引任务。"""

    statement = (
        select(DocumentIndexJobRecord)
        .where(DocumentIndexJobRecord.document_id == document_id)
        .order_by(DocumentIndexJobRecord.created_at.desc())
        .limit(1)
    )
    return session.scalar(statement)
