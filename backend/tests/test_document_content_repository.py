from unittest import TestCase
from unittest.mock import Mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import app.models  # noqa: F401: 注册全部 ORM 模型
from app.db.session import Base
from app.models.document import DocumentRecord
from app.models.document_table import DocumentTableRecord, DocumentTableRowRecord
from app.models.document_page import DocumentPageRecord
from app.models.document_version import DocumentVersionRecord
from app.rag.parsers.document_parser import (
    ParsedDocument,
    ParsedElement,
    ParsedPageFingerprint,
    ParsedTable,
)
from app.repositories.document_content_repository import replace_document_parse_output


class DocumentContentRepositoryTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        document = DocumentRecord(
            document_id="d1",
            filename="budget.pdf",
            stored_filename="d1.pdf",
            size=1,
            file_hash="a" * 64,
            tenant_id="company_a",
            department_id="Finance",
            visibility="department",
        )
        self.version = DocumentVersionRecord(
            version_id="v1",
            document_id="d1",
            version_number=1,
            filename="budget.pdf",
            stored_filename="v1.pdf",
            size=1,
            file_hash="a" * 64,
            status="processing",
        )
        self.session.add_all([document, self.version])
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_persists_table_and_calculable_rows_with_its_element(self) -> None:
        parsed = ParsedDocument(
            elements=[
                ParsedElement(
                    element_key="table-0",
                    element_type="table",
                    element_order=0,
                    page_number=2,
                    bbox=[1.0, 2.0, 3.0, 4.0],
                    heading_path=["预算"],
                    content="| 部门 | 预算 |\n| --- | --- |\n| HR | 100 |",
                    content_hash="b" * 64,
                    parser_name="test",
                    parser_version="1",
                    extra_metadata={"table_row_groups": ["部门=HR；预算=100"]},
                )
            ],
            assets=[],
            tables=[
                ParsedTable(
                    element_key="table-0",
                    page_number=2,
                    bbox=[1.0, 2.0, 3.0, 4.0],
                    heading_path=["预算"],
                    markdown="| 部门 | 预算 |\n| --- | --- |\n| HR | 100 |",
                    html="<table></table>",
                    column_definitions=["部门", "预算"],
                    rows=[{"部门": "HR", "预算": "100"}],
                    row_groups=["部门=HR；预算=100"],
                    content_hash="b" * 64,
                )
            ],
            page_fingerprints=[
                ParsedPageFingerprint(
                    page_number=2,
                    content_hash="c" * 64,
                    element_count=1,
                    parser_version="test-1",
                )
            ],
        )

        replace_document_parse_output(
            self.session,
            document_id="d1",
            tenant_id="company_a",
            version=self.version,
            parsed_document=parsed,
            storage=Mock(),
        )
        self.session.commit()

        table = self.session.scalar(select(DocumentTableRecord))
        row = self.session.scalar(select(DocumentTableRowRecord))
        page = self.session.scalar(select(DocumentPageRecord))
        self.assertIsNotNone(table)
        self.assertEqual(table.column_definitions, ["部门", "预算"])
        self.assertEqual(row.row_data, {"部门": "HR", "预算": "100"})
        self.assertEqual(row.row_group, 0)
        self.assertEqual(page.content_hash, "c" * 64)
        self.assertEqual(page.element_count, 1)

    def test_reused_table_element_clones_structured_table_for_new_version(self) -> None:
        source_parsed = ParsedDocument(
            elements=[
                ParsedElement(
                    element_key="source-table", element_type="table", element_order=0,
                    page_number=1, bbox=None, heading_path=["预算"],
                    content="| 部门 |\n| --- |\n| HR |", content_hash="a" * 64,
                    parser_name="test", parser_version="1",
                )
            ],
            assets=[],
            tables=[
                ParsedTable(
                    element_key="source-table", page_number=1, bbox=[0, 0, 1, 1],
                    heading_path=["预算"], markdown="| 部门 |\n| --- |\n| HR |",
                    html="<table></table>", column_definitions=["部门"],
                    rows=[{"部门": "HR"}], row_groups=["部门=HR"], content_hash="a" * 64,
                )
            ],
        )
        source_ids = replace_document_parse_output(
            self.session, document_id="d1", tenant_id="company_a",
            version=self.version, parsed_document=source_parsed, storage=Mock(),
        )
        self.session.commit()
        v2 = DocumentVersionRecord(
            version_id="v2", document_id="d1", version_number=2,
            filename="budget-v2.pdf", stored_filename="v2.pdf", size=2,
            file_hash="z" * 64, status="processing",
        )
        self.session.add(v2)
        self.session.commit()
        reused_key = "reused-" + source_ids["source-table"]
        reused_parsed = ParsedDocument(
            elements=[
                ParsedElement(
                    element_key=reused_key, element_type="table", element_order=0,
                    page_number=1, bbox=None, heading_path=["预算"],
                    content="| 部门 |\n| --- |\n| HR |", content_hash="a" * 64,
                    parser_name="reused", parser_version="1",
                )
            ],
            assets=[],
            reused_element_source_ids={reused_key: source_ids["source-table"]},
        )
        replace_document_parse_output(
            self.session, document_id="d1", tenant_id="company_a",
            version=v2, parsed_document=reused_parsed, storage=Mock(),
        )
        self.session.commit()

        copied = self.session.scalar(
            select(DocumentTableRecord).where(DocumentTableRecord.version_id == "v2")
        )
        copied_row = self.session.scalar(
            select(DocumentTableRowRecord).where(DocumentTableRowRecord.table_id == copied.table_id)
        )
        self.assertEqual(copied.column_definitions, ["部门"])
        self.assertEqual(copied_row.row_data, {"部门": "HR"})
