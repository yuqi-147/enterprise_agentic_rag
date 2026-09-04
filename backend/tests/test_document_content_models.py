from unittest import TestCase

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401: 注册所有 ORM 模型
from app.db.session import Base
from app.models.document import DocumentRecord
from app.models.document_chunk import DocumentChunkRecord
from app.models.document_element import DocumentElementRecord
from app.models.document_table import DocumentTableRecord, DocumentTableRowRecord
from app.models.document_version import DocumentVersionRecord


class DocumentContentModelTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        self.session = Session(self.engine)
        Base.metadata.create_all(self.engine)

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_logical_document_can_reference_an_active_version(self) -> None:
        document = DocumentRecord(
            document_id="d1",
            title="员工手册",
            filename="employee-handbook.pdf",
            stored_filename="d1.pdf",
            size=1,
            file_hash="a" * 64,
            tenant_id="company_a",
            department_id="HR",
            visibility="department",
        )
        version = DocumentVersionRecord(
            version_id="v1",
            document_id="d1",
            version_number=1,
            filename="employee-handbook.pdf",
            stored_filename="v1.pdf",
            size=1,
            file_hash="a" * 64,
            status="active",
        )
        self.session.add_all([document, version])
        self.session.flush()
        document.current_version_id = version.version_id
        self.session.commit()

        self.assertEqual(document.current_version_id, "v1")
        self.assertEqual(version.document_id, document.document_id)

    def test_elements_chunks_and_table_rows_share_the_same_version(self) -> None:
        document = DocumentRecord(
            document_id="d1", filename="policy.pdf", stored_filename="d1.pdf",
            size=1, file_hash="a" * 64, tenant_id="company_a",
            department_id="HR", visibility="department",
        )
        version = DocumentVersionRecord(
            version_id="v1", document_id="d1", version_number=1,
            filename="policy.pdf", stored_filename="v1.pdf", size=1,
            file_hash="a" * 64, status="active",
        )
        element = DocumentElementRecord(
            element_id="e1", version_id="v1", element_type="table",
            element_order=2, page_number=3, heading_path=["制度"],
            content="| 部门 | 预算 |", content_hash="b" * 64,
        )
        parent = DocumentChunkRecord(
            chunk_id="p1", version_id="v1", element_id="e1",
            chunk_type="parent", chunk_order=1, content="培训预算",
            normalized_content_hash="c" * 64,
        )
        child = DocumentChunkRecord(
            chunk_id="c1", version_id="v1", element_id="e1",
            parent_chunk_id="p1", chunk_type="child", chunk_order=2,
            content="HR 100", normalized_content_hash="d" * 64,
        )
        table = DocumentTableRecord(
            table_id="t1", version_id="v1", element_id="e1", page_number=3,
            content_hash="b" * 64,
        )
        row = DocumentTableRowRecord(
            row_id="r1", table_id="t1", row_number=1,
            row_data={"department": "HR", "budget": 100},
            row_text="部门 HR，预算 100", content_hash="e" * 64,
        )
        self.session.add_all([document, version, element, parent, child, table, row])
        self.session.commit()

        self.assertEqual(child.parent_chunk_id, parent.chunk_id)
        self.assertEqual(row.row_data["budget"], 100)
