"""文档异步索引 Celery Task。"""

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.document_service import (
    execute_document_index,
    mark_document_index_terminal_failure,
    record_document_index_retry,
)
from app.services.document_index_service import DocumentIndexCancelledError
from app.workers.celery_app import celery_app


_TRANSIENT_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "connection reset",
    "connection refused",
    "connection aborted",
    "temporarily unavailable",
    "service unavailable",
    "ocr 服务不可用",
    "ocr service unavailable",
    "rate limit",
    "too many requests",
    " 429",
    " 502",
    " 503",
    " 504",
    "remote end closed connection",
)


def is_retryable_index_error(error: Exception) -> bool:
    """判断异常是否可能由短暂网络或上游限流引起。"""

    if isinstance(error, (ConnectionError, TimeoutError)):
        return True
    message = str(error).lower()
    return any(marker in message for marker in _TRANSIENT_ERROR_MARKERS)


def _with_session(action: Callable[[Session], None]) -> None:
    """为任务状态更新创建独立、短生命周期的数据库事务。"""

    session = SessionLocal()
    try:
        action(session)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@celery_app.task(
    bind=True,
    name="app.tasks.document_index",
)
def index_document_task(
    self,
    *,
    document_id: str,
    job_id: str,
) -> None:
    """运行一次索引尝试，并按错误类型决定重试或最终失败。"""

    settings = get_settings()
    session = SessionLocal()
    try:
        execute_document_index(
            session,
            document_id=document_id,
            job_id=job_id,
            upload_dir=settings.upload_dir,
            mark_failure=False,
        )
        return
    except DocumentIndexCancelledError:
        # 取消是产品侧终态，不计为 Worker 执行错误，也不触发重试。
        return
    except Exception as error:
        error_message = str(error) or error.__class__.__name__
        retry_count = self.request.retries + 1

        if (
            is_retryable_index_error(error)
            and self.request.retries < settings.celery_index_max_retries
        ):
            _with_session(
                lambda retry_session: record_document_index_retry(
                    retry_session,
                    document_id=document_id,
                    job_id=job_id,
                    retry_count=retry_count,
                    error_message=error_message,
                )
            )
            countdown = settings.celery_index_retry_base_seconds * (
                2 ** self.request.retries
            )
            raise self.retry(
                exc=error,
                countdown=countdown,
                max_retries=settings.celery_index_max_retries,
            ) from error

        _with_session(
            lambda failure_session: mark_document_index_terminal_failure(
                failure_session,
                document_id=document_id,
                job_id=job_id,
                error_message=error_message,
            )
        )
        raise
    finally:
        session.close()
