from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services.document_index_service import (
    DocumentIndexRetryNotAllowedError,
    create_document_version_index_retry,
)


class DocumentVersionRetryTests(TestCase):
    @patch("app.services.document_index_service.create_document_index_job")
    @patch("app.services.document_index_service.get_document_version")
    @patch("app.services.document_index_service.get_document")
    def test_retries_failed_staged_version_without_changing_logical_document(
        self,
        mocked_get_document,
        mocked_get_version,
        mocked_create_job,
    ) -> None:
        document = SimpleNamespace(document_id="document-1", status="indexed")
        version = SimpleNamespace(
            version_id="version-2",
            status="failed",
            chunk_count=18,
            error_message="temporary failure",
        )
        mocked_get_document.return_value = document
        mocked_get_version.return_value = version
        expected_job = SimpleNamespace(job_id="job-2")
        mocked_create_job.return_value = expected_job

        session = SimpleNamespace()
        result = create_document_version_index_retry(
            session,
            document_id="document-1",
            version_id="version-2",
            tenant_id="tenant-a",
            department_id=None,
        )

        self.assertIs(result, expected_job)
        self.assertEqual(document.status, "indexed")
        self.assertEqual(version.status, "processing")
        self.assertEqual(version.chunk_count, 0)
        self.assertIsNone(version.error_message)
        mocked_create_job.assert_called_once_with(
            session,
            document_id="document-1",
            version_id="version-2",
            dispatch_ready=True,
        )

    @patch("app.services.document_index_service.get_document_version")
    @patch("app.services.document_index_service.get_document")
    def test_rejects_retry_for_non_failed_version(
        self,
        mocked_get_document,
        mocked_get_version,
    ) -> None:
        mocked_get_document.return_value = SimpleNamespace(document_id="document-1")
        mocked_get_version.return_value = SimpleNamespace(status="active")

        with self.assertRaises(DocumentIndexRetryNotAllowedError):
            create_document_version_index_retry(
                SimpleNamespace(),
                document_id="document-1",
                version_id="version-1",
                tenant_id="tenant-a",
                department_id=None,
            )
