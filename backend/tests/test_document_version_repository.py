from unittest import TestCase
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401: 注册所有 ORM 模型
from app.db.session import Base
from app.models.document import DocumentRecord
from app.models.document_index_job import DocumentIndexJobRecord
from app.models.document_chunk import DocumentChunkRecord
from app.models.document_version import DocumentVersionRecord
from app.repositories.document_repository import (
    find_duplicate_document_version,
    get_next_document_version_number,
    list_document_versions,
)
from app.services.document_service import activate_staged_document_version


class DocumentVersionRepositoryTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.document = DocumentRecord(
            document_id="d1",
            filename="handbook.pdf",
            stored_filename="d1.pdf",
            size=1,
            file_hash="a" * 64,
            tenant_id="company_a",
            department_id="HR",
            visibility="department",
        )
        self.session.add(self.document)
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_versions_are_numbered_and_deduplicated_per_logical_document(self) -> None:
        v1 = DocumentVersionRecord(
            version_id="v1", document_id="d1", version_number=1,
            filename="handbook.pdf", stored_filename="v1.pdf", size=1,
            file_hash="a" * 64, status="active",
        )
        v2 = DocumentVersionRecord(
            version_id="v2", document_id="d1", version_number=2,
            filename="handbook-v2.pdf", stored_filename="v2.pdf", size=2,
            file_hash="b" * 64, status="staged",
        )
        self.session.add_all([v1, v2])
        self.session.commit()

        self.assertEqual(
            find_duplicate_document_version(
                self.session, document_id="d1", file_hash="a" * 64
            ).version_id,
            "v1",
        )
        self.assertIsNone(
            find_duplicate_document_version(
                self.session, document_id="d1", file_hash="c" * 64
            )
        )
        self.assertEqual(
            get_next_document_version_number(self.session, document_id="d1"),
            3,
        )
        self.assertEqual(
            [item.version_id for item in list_document_versions(self.session, document_id="d1")],
            ["v2", "v1"],
        )

    def test_index_job_can_be_bound_to_a_specific_version(self) -> None:
        version = DocumentVersionRecord(
            version_id="v1", document_id="d1", version_number=1,
            filename="handbook.pdf", stored_filename="v1.pdf", size=1,
            file_hash="a" * 64, status="active",
        )
        job = DocumentIndexJobRecord(
            job_id="j1", document_id="d1", version_id="v1",
        )
        self.session.add_all([version, job])
        self.session.commit()

        self.assertEqual(job.version_id, version.version_id)

    def test_staged_version_becomes_current_and_archives_previous_version(self) -> None:
        v1 = DocumentVersionRecord(
            version_id="v1", document_id="d1", version_number=1,
            filename="handbook.pdf", stored_filename="v1.pdf", size=1,
            file_hash="a" * 64, status="active", storage_uri="local://v1.pdf",
        )
        v2 = DocumentVersionRecord(
            version_id="v2", document_id="d1", version_number=2,
            filename="handbook-v2.pdf", stored_filename="v2.pdf", size=2,
            file_hash="b" * 64, status="staged", storage_uri="local://v2.pdf",
            chunk_count=1, permission_snapshot={"tenant_id": "company_a"},
        )
        parent = DocumentChunkRecord(
            chunk_id="p2", version_id="v2", chunk_type="parent", chunk_order=0,
            content="完整段落", normalized_content_hash="p" * 64,
        )
        child = DocumentChunkRecord(
            chunk_id="c2", version_id="v2", parent_chunk_id="p2",
            chunk_type="child", chunk_order=1, content="新的培训制度",
            normalized_content_hash="c" * 64, vector_status="indexed",
        )
        self.session.add_all([v1, v2, parent, child])
        self.session.flush()
        self.document.current_version_id = "v1"
        self.session.commit()
        vector_store = Mock()

        with (
            patch("app.services.document_service.get_vector_store", return_value=vector_store),
            patch("app.services.document_service.delete_document_version_vectors"),
            patch("app.services.document_service.delete_staging_document_version_vectors"),
        ):
            activate_staged_document_version(
                self.session,
                document=self.document,
                version=v2,
            )

        self.session.refresh(self.document)
        self.session.refresh(v1)
        self.session.refresh(v2)
        self.assertEqual(self.document.current_version_id, "v2")
        self.assertEqual(self.document.filename, "handbook-v2.pdf")
        self.assertEqual(v1.status, "archived")
        self.assertEqual(v2.status, "active")
        vector_store.add_documents.assert_called_once()
