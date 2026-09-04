"""文档索引事务 Outbox 的创建、释放、锁定和投递状态转换。"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.outbox_event import OutboxEventRecord
from app.repositories.outbox_event_repository import (
    add_outbox_event,
    get_dispatchable_outbox_events,
    get_outbox_event,
    get_outbox_event_for_job,
)


DOCUMENT_INDEX_REQUESTED = "document.index.requested"


def create_document_index_outbox_event(
    session: Session,
    *,
    document_id: str,
    job_id: str,
    ready_for_dispatch: bool,
) -> OutboxEventRecord:
    """创建与索引任务同事务提交的唯一事件。"""

    existing = get_outbox_event_for_job(
        session,
        job_id=job_id,
        event_type=DOCUMENT_INDEX_REQUESTED,
    )
    if existing is not None:
        return existing

    now = datetime.now(timezone.utc)
    return add_outbox_event(
        session,
        OutboxEventRecord(
            event_id=str(uuid4()),
            event_type=DOCUMENT_INDEX_REQUESTED,
            aggregate_type="document_index_job",
            aggregate_id=job_id,
            document_id=document_id,
            job_id=job_id,
            payload={"document_id": document_id, "job_id": job_id},
            status="pending" if ready_for_dispatch else "awaiting_storage",
            available_at=now,
        ),
    )


def release_document_index_outbox_event(session: Session, *, job_id: str) -> None:
    """原文件已可靠写入对象存储后，允许事件进入消息队列。"""

    event = get_outbox_event_for_job(
        session,
        job_id=job_id,
        event_type=DOCUMENT_INDEX_REQUESTED,
    )
    if event is None:
        raise LookupError("索引任务缺少 Outbox 事件")
    if event.status == "awaiting_storage":
        event.status = "pending"
        event.available_at = datetime.now(timezone.utc)
        event.last_error = None


def cancel_document_index_outbox_event(session: Session, *, job_id: str) -> None:
    """阻止尚未发布的任务在对象存储失败或用户取消后被投递。"""

    event = get_outbox_event_for_job(
        session,
        job_id=job_id,
        event_type=DOCUMENT_INDEX_REQUESTED,
    )
    if event is not None and event.status != "published":
        event.status = "cancelled"
        event.locked_at = None


def claim_document_index_outbox_events(
    session: Session,
    *,
    limit: int,
    lock_seconds: int,
) -> list[str]:
    """认领一批事件并持久化短租约，避免多个 Dispatcher 重复发送。"""

    now = datetime.now(timezone.utc)
    events = get_dispatchable_outbox_events(
        session,
        now=now,
        expired_lock_before=now - timedelta(seconds=lock_seconds),
        limit=limit,
    )
    for event in events:
        event.status = "dispatching"
        event.locked_at = now
        event.dispatch_attempt_count += 1
    return [event.event_id for event in events]


def get_claimed_document_index_event(
    session: Session,
    *,
    event_id: str,
) -> OutboxEventRecord | None:
    event = get_outbox_event(session, event_id=event_id)
    if event is None or event.status != "dispatching":
        return None
    return event


def mark_outbox_event_published(
    event: OutboxEventRecord,
    *,
    celery_task_id: str,
) -> None:
    event.status = "published"
    event.celery_task_id = celery_task_id
    event.published_at = datetime.now(timezone.utc)
    event.locked_at = None
    event.last_error = None


def reschedule_outbox_event(
    event: OutboxEventRecord,
    *,
    error_message: str,
    retry_base_seconds: int,
    retry_max_seconds: int,
) -> None:
    """Broker 故障不丢事件，按有限指数退避回到 pending。"""

    exponent = min(max(event.dispatch_attempt_count - 1, 0), 8)
    delay = min(retry_base_seconds * (2**exponent), retry_max_seconds)
    event.status = "pending"
    event.available_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
    event.locked_at = None
    event.last_error = error_message[:2000]
