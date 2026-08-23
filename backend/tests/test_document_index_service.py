from unittest import TestCase
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401: 导入全部模型以注册 Base.metadata
from app.db.session import Base
from app.services.document_index_service import (
    cancel_document_index_job,
    InvalidIndexJobStateError,
    create_document_index_job,
    create_document_index_retry,
    mark_document_index_job_running,
    mark_document_index_job_succeeded,
    update_document_index_job_progress,
)
from app.models.document import DocumentRecord
from app.services.document_service import (
    create_document_index_request,
    execute_document_index,
)


class DocumentIndexJobServiceTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_job_lifecycle_reaches_succeeded(self) -> None:
        job = create_document_index_job(
            self.session,
            document_id="a1ac02b3-48ac-4ab8-bbb5-5e218839cc9c",
        )

        self.assertEqual(job.status, "queued")
        self.assertEqual(job.stage, "saving")
        self.assertEqual(job.progress, 0)

        mark_document_index_job_running(
            job,
            stage="parsing",
            progress=25,
        )
        update_document_index_job_progress(
            job,
            stage="embedding",
            progress=80,
        )
        mark_document_index_job_succeeded(job)

        self.assertEqual(job.status, "succeeded")
        self.assertEqual(job.progress, 100)
        self.assertEqual(job.stage, "vector_storing")
        self.assertIsNotNone(job.started_at)
        self.assertIsNotNone(job.finished_at)

    def test_progress_cannot_move_backwards(self) -> None:
        job = create_document_index_job(
            self.session,
            document_id="a1ac02b3-48ac-4ab8-bbb5-5e218839cc9c",
        )
        mark_document_index_job_running(job, progress=50)

        with self.assertRaises(InvalidIndexJobStateError):
            update_document_index_job_progress(
                job,
                stage="splitting",
                progress=40,
            )

    def test_upload_creation_and_index_execution_are_separate_steps(self) -> None:
        with TemporaryDirectory() as upload_dir:
            request = create_document_index_request(
                filename="knowledge.md",
                content_type="text/markdown",
                content=b"# Internal knowledge",
                upload_dir=Path(upload_dir),
                max_size_mb=20,
                tenant_id="company_a",
                department_id="AI",
                owner_id="a1ac02b3-48ac-4ab8-bbb5-5e218839cc9c",
                uploader_role="knowledge_admin",
                visibility="department",
                allowed_department_ids=[],
                session=self.session,
            )

            self.assertEqual(request.document.status, "processing")
            self.assertEqual(request.job.status, "queued")
            self.assertTrue(
                (Path(upload_dir) / request.document.stored_filename).exists()
            )

            vector_store = Mock()
            chunk = SimpleNamespace(metadata={})
            with (
                patch(
                    "app.services.document_service.load_document",
                    return_value=[SimpleNamespace()],
                ),
                patch(
                    "app.services.document_service.split_documents",
                    return_value=[chunk],
                ),
                patch(
                    "app.services.document_service.get_vector_store",
                    return_value=vector_store,
                ),
                patch(
                    "app.services.document_service.delete_document_vectors",
                ) as delete_vectors,
            ):
                document = execute_document_index(
                    self.session,
                    document_id=request.document.document_id,
                    job_id=request.job.job_id,
                    upload_dir=Path(upload_dir),
                )

            self.assertEqual(document.status, "indexed")
            self.assertEqual(document.chunk_count, 1)
            self.assertEqual(request.job.status, "succeeded")
            vector_store.add_documents.assert_called_once()
            delete_vectors.assert_called_once_with(
                document_id=request.document.document_id,
            )

    def test_failed_document_creates_a_new_retry_job(self) -> None:
        document = DocumentRecord(
            document_id="a1ac02b3-48ac-4ab8-bbb5-5e218839cc9c",
            filename="failed.md",
            stored_filename="a1ac02b3-48ac-4ab8-bbb5-5e218839cc9c.md",
            content_type="text/markdown",
            size=1,
            file_hash="a" * 64,
            tenant_id="company_a",
            department_id="AI",
            visibility="department",
            status="failed",
            chunk_count=4,
            error_message="Milvus connection refused",
        )
        self.session.add(document)
        self.session.commit()

        original_job = create_document_index_job(
            self.session,
            document_id=document.document_id,
        )
        original_job.status = "failed"
        self.session.commit()

        retry_job = create_document_index_retry(
            self.session,
            document_id=document.document_id,
            tenant_id="company_a",
            department_id="AI",
        )

        self.assertNotEqual(retry_job.job_id, original_job.job_id)
        self.assertEqual(retry_job.status, "queued")
        self.assertEqual(document.status, "processing")
        self.assertEqual(document.chunk_count, 0)
        self.assertIsNone(document.error_message)

    def test_running_document_job_can_be_cancelled(self) -> None:
        document = DocumentRecord(
            document_id="6baee1f0-dd36-4cc5-8d6b-bc9066a46911",
            filename="cancel.md",
            stored_filename="6baee1f0-dd36-4cc5-8d6b-bc9066a46911.md",
            content_type="text/markdown",
            size=1,
            file_hash="b" * 64,
            tenant_id="company_a",
            department_id="AI",
            visibility="department",
            status="processing",
            chunk_count=0,
        )
        self.session.add(document)
        self.session.commit()
        job = create_document_index_job(
            self.session,
            document_id=document.document_id,
        )
        mark_document_index_job_running(job)

        cancelled_job = cancel_document_index_job(
            self.session,
            document_id=document.document_id,
            tenant_id="company_a",
            department_id="AI",
        )

        self.assertEqual(cancelled_job.status, "cancelled")
        self.assertEqual(document.status, "failed")
        self.assertEqual(document.error_message, "索引任务已被用户取消")
