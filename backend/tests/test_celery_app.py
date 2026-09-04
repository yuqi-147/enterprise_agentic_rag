from unittest import TestCase

from app.workers.celery_app import celery_app
from app.tasks.document_index_tasks import (
    index_document_task,
    is_retryable_index_error,
)
from app.tasks.maintenance_tasks import (
    backfill_current_version_hierarchical_summaries_task,
)
from app.tasks.outbox_tasks import (
    dispatch_pending_document_index_outbox_events_task,
)


class CeleryAppTests(TestCase):
    def test_document_index_queue_is_configured_without_network_access(self) -> None:
        self.assertEqual(celery_app.main, "enterprise_rag")
        self.assertEqual(celery_app.conf.task_default_queue, "document_index")
        self.assertTrue(celery_app.conf.task_ignore_result)
        self.assertTrue(celery_app.conf.task_acks_late)
        self.assertEqual(celery_app.conf.worker_prefetch_multiplier, 1)

    def test_document_index_task_is_registered(self) -> None:
        self.assertIn(index_document_task.name, celery_app.tasks)
        self.assertEqual(
            celery_app.tasks[index_document_task.name].name,
            "app.tasks.document_index",
        )

    def test_hierarchical_summary_backfill_task_is_registered(self) -> None:
        self.assertIn(
            backfill_current_version_hierarchical_summaries_task.name,
            celery_app.tasks,
        )
        self.assertEqual(
            celery_app.tasks[backfill_current_version_hierarchical_summaries_task.name].name,
            "app.tasks.backfill_current_version_hierarchical_summaries",
        )

    def test_outbox_dispatch_task_is_registered_and_scheduled(self) -> None:
        self.assertIn(
            dispatch_pending_document_index_outbox_events_task.name,
            celery_app.tasks,
        )
        self.assertIn(
            "dispatch-pending-document-index-outbox-events",
            celery_app.conf.beat_schedule,
        )

    def test_only_transient_errors_are_retryable(self) -> None:
        self.assertTrue(is_retryable_index_error(TimeoutError("timeout")))
        self.assertTrue(is_retryable_index_error(RuntimeError("HTTP 429")))
        self.assertFalse(is_retryable_index_error(ValueError("文件内容为空")))
