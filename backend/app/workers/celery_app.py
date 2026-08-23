"""Celery 应用初始化。

任务状态持久化在 PostgreSQL，不启用 Celery result backend；Redis 仅承担
消息 Broker 的职责，重启 Redis 后不应被当作业务任务记录的来源。
"""

from celery import Celery

from app.core.config import get_settings


settings = get_settings()

celery_app = Celery(
    "enterprise_rag",
    broker=settings.redis_url,
)

celery_app.conf.update(
    task_default_queue=settings.celery_document_index_queue,
    imports=("app.tasks.document_index_tasks",),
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
)
