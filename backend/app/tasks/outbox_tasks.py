"""将数据库 Outbox 可靠桥接到 Celery 的维护任务。"""

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.repositories.document_index_job_repository import get_document_index_job
from app.services.outbox_service import (
    claim_document_index_outbox_events,
    get_claimed_document_index_event,
    mark_outbox_event_published,
    reschedule_outbox_event,
)
from app.workers.celery_app import celery_app


@celery_app.task(
    name="app.tasks.dispatch_pending_document_index_outbox_events",
    queue=get_settings().celery_maintenance_queue,
)
def dispatch_pending_document_index_outbox_events_task(
    *, limit: int | None = None
) -> dict[str, int]:
    """投递已提交的索引事件；Broker 异常时事件会留在 PostgreSQL 重试。"""

    settings = get_settings()
    session = SessionLocal()
    try:
        event_ids = claim_document_index_outbox_events(
            session,
            limit=limit or settings.outbox_dispatch_batch_size,
            lock_seconds=settings.outbox_dispatch_lock_seconds,
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    published = 0
    retried = 0
    skipped = 0
    for event_id in event_ids:
        session = SessionLocal()
        try:
            event = get_claimed_document_index_event(session, event_id=event_id)
            if event is None:
                skipped += 1
                continue
            job = get_document_index_job(
                session,
                job_id=event.job_id,
                document_id=event.document_id,
            )
            if job is None or job.status in {"succeeded", "failed", "cancelled"}:
                event.status = "cancelled"
                event.locked_at = None
                session.commit()
                skipped += 1
                continue

            # 将 event_id 同时作为 Celery task id，使 Broker 重复投递可追溯；
            # 业务 Worker 对已完成/取消的 job 已幂等退出。
            from app.tasks.document_index_tasks import index_document_task

            result = index_document_task.apply_async(
                kwargs={"document_id": event.document_id, "job_id": event.job_id},
                task_id=event.event_id,
                queue=settings.celery_document_index_queue,
            )
            job.celery_task_id = result.id
            mark_outbox_event_published(event, celery_task_id=result.id)
            session.commit()
            published += 1
        except Exception as error:
            session.rollback()
            event = get_claimed_document_index_event(session, event_id=event_id)
            if event is not None:
                reschedule_outbox_event(
                    event,
                    error_message=str(error) or error.__class__.__name__,
                    retry_base_seconds=settings.outbox_dispatch_retry_base_seconds,
                    retry_max_seconds=settings.outbox_dispatch_retry_max_seconds,
                )
                session.commit()
            retried += 1
        finally:
            session.close()

    return {"claimed": len(event_ids), "published": published, "retried": retried, "skipped": skipped}
