from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from fastapi import HTTPException, UploadFile

from app.api.routes.documents import upload_document
from app.api.routes.documents import get_document_index_status_endpoint


class DocumentUploadDispatchTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.user = SimpleNamespace(
            tenant_id="company_a",
            department_id="AI",
            user_id="a1ac02b3-48ac-4ab8-bbb5-5e218839cc9c",
            role="knowledge_admin",
        )
        self.document = SimpleNamespace(
            document_id="c86a0631-f9d2-47a8-a7f1-77e9e1511c02",
            filename="knowledge.md",
            content_type="text/markdown",
            size=20,
            department_id="AI",
            visibility="department",
        )
        self.job = SimpleNamespace(
            job_id="4af59f8e-0a9f-4ff0-b18f-ebc71c9f1890",
            status="queued",
            celery_task_id=None,
        )
        self.request = SimpleNamespace(
            document=self.document,
            job=self.job,
            allowed_department_ids=[],
        )
        self.session = Mock()

    def _upload_file(self) -> UploadFile:
        return UploadFile(
            filename="knowledge.md",
            file=BytesIO(b"# Internal knowledge"),
        )

    async def test_upload_dispatches_task_and_returns_processing(self) -> None:
        with (
            patch(
                "app.api.routes.documents.create_document_index_request",
                return_value=self.request,
            ),
            patch(
                "app.api.routes.documents.index_document_task.apply_async",
                return_value=SimpleNamespace(id="celery-task-1"),
            ) as apply_async,
        ):
            response = await upload_document(
                current_user=self.user,
                file=self._upload_file(),
                visibility="department",
                allowed_department_ids="",
                session=self.session,
            )

        self.assertEqual(response.status, "processing")
        self.assertEqual(response.job_id, self.job.job_id)
        self.assertEqual(self.job.celery_task_id, "celery-task-1")
        apply_async.assert_called_once_with(
            kwargs={
                "document_id": self.document.document_id,
                "job_id": self.job.job_id,
            }
        )
        self.session.commit.assert_called_once()

    async def test_upload_marks_job_failed_when_broker_is_unavailable(self) -> None:
        with (
            patch(
                "app.api.routes.documents.create_document_index_request",
                return_value=self.request,
            ),
            patch(
                "app.api.routes.documents.index_document_task.apply_async",
                side_effect=ConnectionError("connection refused"),
            ),
            patch(
                "app.api.routes.documents.mark_document_index_terminal_failure",
            ) as mark_failed,
        ):
            with self.assertRaises(HTTPException) as raised:
                await upload_document(
                    current_user=self.user,
                    file=self._upload_file(),
                    visibility="department",
                    allowed_department_ids="",
                    session=self.session,
                )

        self.assertEqual(raised.exception.status_code, 503)
        mark_failed.assert_called_once()
        self.session.rollback.assert_called_once()

    def test_index_status_returns_latest_job(self) -> None:
        job = SimpleNamespace(
            job_id="4af59f8e-0a9f-4ff0-b18f-ebc71c9f1890",
            document_id="c86a0631-f9d2-47a8-a7f1-77e9e1511c02",
            status="succeeded",
            stage="vector_storing",
            progress=100,
            retry_count=0,
            error_message=None,
            started_at=None,
            finished_at=None,
            created_at="2026-08-22T00:00:00+00:00",
            updated_at="2026-08-22T00:00:00+00:00",
        )
        # Pydantic 支持解析 ISO 字符串时间，便于此处保持 Mock 精简。
        with patch(
            "app.api.routes.documents.get_latest_document_index_job_status",
            return_value=job,
        ):
            response = get_document_index_status_endpoint(
                current_user=self.user,
                document_id=self.document.document_id,
                session=self.session,
            )

        self.assertEqual(response.status, "succeeded")
        self.assertEqual(response.progress, 100)
