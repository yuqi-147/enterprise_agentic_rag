from unittest import TestCase

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401: 注册全部 ORM 模型
from app.db.session import Base
from app.models.document import DocumentRecord
from app.models.document_element import DocumentElementRecord
from app.models.document_table import DocumentTableRecord, DocumentTableRowRecord
from app.models.document_version import DocumentVersionRecord
from app.services.table_analysis_service import compute_retrieved_table_value


class TableAnalysisServiceTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add_all(
                [
                    DocumentRecord(
                        document_id="d1", filename="budget.pdf", stored_filename="d1.pdf",
                        size=1, file_hash="a" * 64, tenant_id="company_a",
                        department_id="Finance", visibility="department",
                    ),
                    DocumentVersionRecord(
                        version_id="v1", document_id="d1", version_number=1,
                        filename="budget.pdf", stored_filename="v1.pdf", size=1,
                        file_hash="a" * 64, status="active",
                    ),
                    DocumentElementRecord(
                        element_id="e1", version_id="v1", element_type="table",
                        element_order=1, content="预算表", content_hash="b" * 64,
                    ),
                    DocumentTableRecord(
                        table_id="t1", version_id="v1", element_id="e1",
                        column_definitions=["部门", "预算"], content_hash="c" * 64,
                        table_data=[
                            {"部门": "Sales", "预算": "100"},
                            {"部门": "HR", "预算": "80"},
                        ],
                    ),
                    DocumentTableRowRecord(
                        row_id="r1", table_id="t1", row_number=1,
                        row_data={"部门": "Sales", "预算": "100"},
                        row_text="部门=Sales；预算=100", content_hash="d" * 64,
                    ),
                    DocumentTableRowRecord(
                        row_id="r2", table_id="t1", row_number=2,
                        row_data={"部门": "HR", "预算": "80"},
                        row_text="部门=HR；预算=80", content_hash="e" * 64,
                    ),
                ]
            )
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def _session(self) -> Session:
        return Session(self.engine)

    def test_computes_maximum_from_retrieved_table_only(self) -> None:
        result = compute_retrieved_table_value(
            query="哪个部门预算最高？",
            tenant_id="company_a",
            candidate_element_ids=["e1"],
            evidence_chunk_ids=["child-1"],
            session_factory=self._session,
        )

        self.assertEqual(result["operation"], "max")
        self.assertEqual(result["value"], "100")
        self.assertEqual(result["matched_rows"], [{"部门": "Sales", "预算": "100"}])
        self.assertEqual(result["evidence_chunk_ids"], ["child-1"])

    def test_uses_only_numeric_column_when_query_omits_column_name(self) -> None:
        result = compute_retrieved_table_value(
            query="哪个部门最高？",
            tenant_id="company_a",
            candidate_element_ids=["e1"],
            evidence_chunk_ids=["child-1"],
            session_factory=self._session,
        )

        self.assertEqual(result["value"], "100")
