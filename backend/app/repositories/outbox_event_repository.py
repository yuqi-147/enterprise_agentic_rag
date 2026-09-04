"""事务 Outbox 的数据访问层。"""

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.outbox_event import OutboxEventRecord


def add_outbox_event(
    session: Session,
    event: OutboxEventRecord,
) -> OutboxEventRecord:
    session.add(event)
    session.flush()
    return event


def get_outbox_event_for_job(
    session: Session,
    *,
    job_id: str,
    event_type: str,
) -> OutboxEventRecord | None:
    return session.scalar(
        select(OutboxEventRecord).where(
            OutboxEventRecord.job_id == job_id,
            OutboxEventRecord.event_type == event_type,
        )
    )


def get_outbox_event(
    session: Session,
    *,
    event_id: str,
) -> OutboxEventRecord | None:
    return session.get(OutboxEventRecord, event_id)


def get_dispatchable_outbox_events(
    session: Session,
    *,
    now: datetime,
    expired_lock_before: datetime,
    limit: int,
) -> list[OutboxEventRecord]:
    """锁定本批可投递事件；PostgreSQL 上跳过其他 Dispatcher 已锁行。"""

    statement = (
        select(OutboxEventRecord)
        .where(
            or_(
                (OutboxEventRecord.status == "pending")
                & (OutboxEventRecord.available_at <= now),
                (OutboxEventRecord.status == "dispatching")
                & (OutboxEventRecord.locked_at <= expired_lock_before),
            )
        )
        .order_by(OutboxEventRecord.available_at, OutboxEventRecord.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(session.scalars(statement))
