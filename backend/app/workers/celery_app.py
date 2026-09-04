"""Celery 应用初始化。

任务状态持久化在 PostgreSQL，不启用 Celery result backend；Redis 仅承担
消息 Broker 的职责，重启 Redis 后不应被当作业务任务记录的来源。
"""

from datetime import timedelta

from celery import Celery

from app.core.config import get_settings


settings = get_settings()

celery_app = Celery(
    "enterprise_rag",
    broker=settings.redis_url,
)

celery_app.conf.update(
    task_default_queue=settings.celery_document_index_queue,
    imports=(
        "app.tasks.document_index_tasks",
        "app.tasks.maintenance_tasks",
        "app.tasks.outbox_tasks",
    ),
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,
    task_track_started=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "dispatch-pending-document-index-outbox-events": {
            "task": "app.tasks.dispatch_pending_document_index_outbox_events",
            "schedule": timedelta(seconds=settings.outbox_dispatch_interval_seconds),
            "kwargs": {"limit": settings.outbox_dispatch_batch_size},
            "options": {"queue": settings.celery_maintenance_queue},
        },
        "cleanup-noncurrent-version-vectors": {
            "task": "app.tasks.cleanup_noncurrent_version_vectors",
            "schedule": timedelta(
                hours=settings.celery_maintenance_cleanup_interval_hours
            ),
            "kwargs": {"limit": settings.celery_maintenance_cleanup_limit},
            "options": {"queue": settings.celery_maintenance_queue},
        }
    },
)
