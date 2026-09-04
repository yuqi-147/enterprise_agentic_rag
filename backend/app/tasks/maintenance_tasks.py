"""可独立伸缩的版本维护 Celery 任务。"""

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.version_maintenance_service import (
    backfill_current_version_hierarchical_summaries,
    cleanup_noncurrent_version_vectors,
)
from app.workers.celery_app import celery_app


@celery_app.task(
    name="app.tasks.cleanup_noncurrent_version_vectors",
    queue=get_settings().celery_maintenance_queue,
)
def cleanup_noncurrent_version_vectors_task(
    *, limit: int | None = None
) -> dict[str, int]:
    """清理可安全移除的历史向量；可由 Celery Beat 或运维手工投递。"""

    session = SessionLocal()
    try:
        result = cleanup_noncurrent_version_vectors(
            session,
            limit=limit or get_settings().celery_maintenance_cleanup_limit,
        )
        return {
            "scanned": result.scanned,
            "cleaned": result.cleaned,
            "failed": result.failed,
        }
    finally:
        session.close()


@celery_app.task(
    name="app.tasks.backfill_current_version_hierarchical_summaries",
    queue=get_settings().celery_maintenance_queue,
)
def backfill_current_version_hierarchical_summaries_task(
    *, limit: int | None = None, force: bool = False
) -> dict[str, int]:
    """批量回填 current version 的 L1/L2；由运维手工投递后再灰度启用。"""

    session = SessionLocal()
    try:
        result = backfill_current_version_hierarchical_summaries(
            session,
            limit=limit or get_settings().celery_hierarchical_backfill_limit,
            force=force,
        )
        return {
            "scanned": result.scanned,
            "backfilled": result.backfilled,
            "skipped": result.skipped,
            "failed": result.failed,
        }
    finally:
        session.close()
