from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import app.models  # noqa: F401: ensure all metadata is registered
from app.db.session import Base
from app.models.document import DocumentRecord
from app.models.document_index_job import DocumentIndexJobRecord
from app.models.outbox_event import OutboxEventRecord
from app.services.outbox_service import (
    claim_document_index_outbox_events,
    create_document_index_outbox_event,
    mark_outbox_event_published,
    release_document_index_outbox_event,
    reschedule_outbox_event,
)
from app.tasks.outbox_tasks import dispatch_pending_document_index_outbox_events_task


class OutboxServiceTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.session.add(
            DocumentRecord(
                document_id="document-1",
                filename="policy.md",
                stored_filename="document-1.md",
                size=1,
                file_hash="a" * 64,
                tenant_id="company_a",
                department_id="HR",
                visibility="department",
            )
        )
        self.session.add(
            DocumentIndexJobRecord(
                job_id="job-1",
                document_id="document-1",
                status="queued",
                stage="saving",
                progress=0,
                retry_count=0,
            )
        )
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_storage_gate_releases_event_only_after_original_is_saved(self) -> None:
        event = create_document_index_outbox_event(
            self.session,
            document_id="document-1",
            job_id="job-1",
            ready_for_dispatch=False,
        )
        self.session.commit()
        self.assertEqual(event.status, "awaiting_storage")

        release_document_index_outbox_event(self.session, job_id="job-1")
        self.session.commit()
        self.assertEqual(event.status, "pending")

    def test_expired_dispatch_lease_is_claimed_again_and_failure_is_rescheduled(self) -> None:
        event = create_document_index_outbox_event(
            self.session,
            document_id="document-1",
            job_id="job-1",
            ready_for_dispatch=True,
        )
        self.session.commit()
        first = claim_document_index_outbox_events(
            self.session, limit=10, lock_seconds=120
        )
        self.session.commit()
        self.assertEqual(first, [event.event_id])
        self.assertEqual(event.status, "dispatching")
        self.assertEqual(event.dispatch_attempt_count, 1)

        event.locked_at = datetime.now(timezone.utc) - timedelta(seconds=121)
        self.session.commit()
        second = claim_document_index_outbox_events(
            self.session, limit=10, lock_seconds=120
        )
        self.session.commit()
        self.assertEqual(second, [event.event_id])
        self.assertEqual(event.dispatch_attempt_count, 2)

        reschedule_outbox_event(
            event,
            error_message="redis unavailable",
            retry_base_seconds=10,
            retry_max_seconds=300,
        )
        self.session.commit()
        self.assertEqual(event.status, "pending")
        self.assertIn("redis unavailable", event.last_error)

    def test_published_event_keeps_celery_task_audit_id(self) -> None:
        event = create_document_index_outbox_event(
            self.session,
            document_id="document-1",
            job_id="job-1",
            ready_for_dispatch=True,
        )
        mark_outbox_event_published(event, celery_task_id="celery-event-1")
        self.session.commit()
        stored = self.session.scalar(select(OutboxEventRecord))
        self.assertEqual(stored.status, "published")
        self.assertEqual(stored.celery_task_id, "celery-event-1")

    def test_dispatcher_publishes_claimed_event_and_records_celery_id(self) -> None:
        create_document_index_outbox_event(
            self.session,
            document_id="document-1",
            job_id="job-1",
            ready_for_dispatch=True,
        )
        self.session.commit()

        with (
            patch(
                "app.tasks.outbox_tasks.SessionLocal",
                side_effect=lambda: Session(self.engine),
            ),
            patch(
                "app.tasks.document_index_tasks.index_document_task.apply_async",
                return_value=SimpleNamespace(id="celery-event-1"),
            ) as apply_async,
        ):
            result = dispatch_pending_document_index_outbox_events_task.run(limit=10)

        self.assertEqual(result, {"claimed": 1, "published": 1, "retried": 0, "skipped": 0})
        apply_async.assert_called_once()
        stored_event = self.session.scalar(select(OutboxEventRecord))
        stored_job = self.session.get(DocumentIndexJobRecord, "job-1")
        self.assertEqual(stored_event.status, "published")
        self.assertEqual(stored_job.celery_task_id, "celery-event-1")
