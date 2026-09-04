from unittest import TestCase
from unittest.mock import call, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401: 注册全部 ORM 模型
from app.db.session import Base
from app.models.document import DocumentRecord
from app.models.document_version import DocumentVersionRecord
from app.services.version_maintenance_service import (
    cleanup_noncurrent_version_vectors,
)


class VersionMaintenanceServiceTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        document = DocumentRecord(
            document_id="d1", filename="policy.pdf", stored_filename="d1.pdf",
            size=1, file_hash="a" * 64, tenant_id="company_a",
            department_id="HR", visibility="department",
        )
        active = DocumentVersionRecord(
            version_id="v2", document_id="d1", version_number=2,
            filename="policy-v2.pdf", stored_filename="v2.pdf", size=2,
            file_hash="b" * 64, status="active",
        )
        archived = DocumentVersionRecord(
            version_id="v1", document_id="d1", version_number=1,
            filename="policy-v1.pdf", stored_filename="v1.pdf", size=1,
            file_hash="a" * 64, status="archived",
        )
        failed_candidate = DocumentVersionRecord(
            version_id="v3", document_id="d1", version_number=3,
            filename="policy-v3.pdf", stored_filename="v3.pdf", size=3,
            file_hash="c" * 64, status="failed",
        )
        self.session.add_all([document, active, archived, failed_candidate])
        self.session.flush()
        document.current_version_id = "v2"
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_cleans_only_noncurrent_archived_or_failed_versions(self) -> None:
        with patch(
            "app.services.version_maintenance_service.delete_document_version_vectors"
        ) as delete_vectors:
            result = cleanup_noncurrent_version_vectors(self.session)

        self.assertEqual((result.scanned, result.cleaned, result.failed), (2, 2, 0))
        self.assertCountEqual(
            delete_vectors.call_args_list,
            [
                call(document_id="d1", version_id="v1"),
                call(document_id="d1", version_id="v3"),
            ],
        )
