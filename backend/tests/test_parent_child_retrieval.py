from types import SimpleNamespace
from unittest import TestCase

from langchain_core.documents import Document

from app.rag.parsers.document_parser import ParsedDocument, ParsedElement
from app.rag.retrievers.parent_child_retriever import hydrate_parent_context
from app.rag.retrievers.permission_retriever import filter_current_version_results
from app.rag.splitters.parent_child_splitter import build_parent_child_chunks
from app.rag.splitters.parent_child_splitter import (
    build_hierarchical_summaries_from_parent_chunks,
)


def _element(
    key: str,
    order: int,
    content: str,
    *,
    element_type: str = "paragraph",
    heading_path: list[str] | None = None,
) -> ParsedElement:
    return ParsedElement(
        element_key=key,
        element_type=element_type,
        element_order=order,
        page_number=1,
        bbox=None,
        heading_path=heading_path or ["员工手册", "培训制度"],
        content=content,
        content_hash="a" * 64,
        parser_name="test",
        parser_version="1",
    )


class ParentChildSplitterTests(TestCase):
    def test_children_keep_heading_and_never_cross_table_element(self) -> None:
        parsed = ParsedDocument(
            elements=[
                _element("title", 0, "培训制度", element_type="title"),
                _element("p1", 1, "第一段内容。" * 30),
                _element("table", 2, "表格第一行\n表格第二行", element_type="table"),
            ],
            assets=[],
        )
        result = build_parent_child_chunks(
            parsed_document=parsed,
            element_ids={"title": "e-title", "p1": "e-p1", "table": "e-table"},
            version_id="v1",
            child_chunk_size=80,
            child_chunk_overlap=10,
            parent_max_chars=500,
        )

        parents = [chunk for chunk in result.chunks if chunk.chunk_type == "parent"]
        children = [
            chunk
            for chunk in result.chunks
            if chunk.chunk_type in {"child", "table_row_group", "image_ocr"}
        ]
        table_child = next(chunk for chunk in children if chunk.element_id == "e-table")

        self.assertEqual(len(parents), 2)
        self.assertGreater(len(children), 2)
        self.assertEqual(table_child.content, "标题路径：员工手册 > 培训制度\n\n表格第一行\n表格第二行")
        self.assertEqual(table_child.chunk_type, "table_row_group")
        evidence_documents = [
            item
            for item in result.vector_documents
            if item.metadata["chunk_type"] in {"child", "table_row_group", "image_ocr"}
        ]
        self.assertTrue(all("标题路径：员工手册 > 培训制度" in item.page_content for item in evidence_documents))
        self.assertTrue(all(chunk.parent_chunk_id for chunk in children))

    def test_builds_document_and_section_summaries_for_hierarchical_routing(self) -> None:
        parsed = ParsedDocument(
            elements=[
                _element("p1", 0, "培训假为五天。", heading_path=["手册", "假期"]),
                _element("p2", 1, "报销需要审批。", heading_path=["手册", "报销"]),
            ],
            assets=[],
        )

        result = build_parent_child_chunks(
            parsed_document=parsed,
            element_ids={"p1": "e1", "p2": "e2"},
            version_id="v1",
            child_chunk_size=80,
            child_chunk_overlap=10,
            parent_max_chars=500,
            document_title="员工手册.pdf",
        )

        summaries = [
            item for item in result.chunks
            if item.chunk_type in {"document_summary", "section_summary"}
        ]
        self.assertEqual([item.chunk_type for item in summaries], [
            "document_summary", "section_summary", "section_summary",
        ])
        self.assertIn("员工手册.pdf", summaries[0].content)
        self.assertTrue(all(item.chunk_id in result.vector_ids for item in summaries))
        self.assertEqual(len(result.child_vector_ids), 2)

    def test_backfills_summaries_from_existing_parent_chunks_without_children(self) -> None:
        parents = [
            SimpleNamespace(
                chunk_id="p1",
                chunk_order=4,
                heading_path=["手册", "假期"],
                page_number=2,
                content="标题路径：手册 > 假期\n\n培训假五天。",
            ),
        ]

        specs, documents = build_hierarchical_summaries_from_parent_chunks(
            parent_chunks=parents,
            version_id="v1",
            document_title="员工手册.pdf",
            document_summary_max_chars=3600,
            section_summary_max_chars=1800,
        )

        self.assertEqual([item.chunk_type for item in specs], ["document_summary", "section_summary"])
        self.assertEqual(len(documents), 2)
        self.assertTrue(all(item.chunk_order > 4 for item in specs))


class ParentContextHydrationTests(TestCase):
    def test_preserves_child_citation_id_while_returning_parent_context(self) -> None:
        parent = SimpleNamespace(
            chunk_id="parent-1",
            content="完整章节：第一段。第二段。第三段。",
            page_number=8,
            heading_path=["员工手册", "培训制度"],
        )
        siblings = [
            SimpleNamespace(chunk_id="child-1", parent_chunk_id="parent-1", chunk_order=2),
            SimpleNamespace(chunk_id="child-2", parent_chunk_id="parent-1", chunk_order=3),
            SimpleNamespace(chunk_id="child-3", parent_chunk_id="parent-1", chunk_order=4),
        ]
        source = Document(
            page_content="第二段",
            metadata={"chunk_id": "child-2", "parent_chunk_id": "parent-1", "page_number": 8},
        )

        hydrated, score = hydrate_parent_context(
            [(source, 0.91)],
            parents=[parent],
            siblings=siblings,
            neighbor_count=1,
        )[0]

        self.assertEqual(score, 0.91)
        self.assertEqual(hydrated.page_content, parent.content)
        self.assertEqual(hydrated.metadata["chunk_id"], "child-2")
        self.assertEqual(hydrated.metadata["neighbor_chunk_ids"], ["child-1", "child-2", "child-3"])


class CurrentVersionFilterTests(TestCase):
    def test_archived_version_is_not_returned_after_current_switch(self) -> None:
        active = Document(page_content="新版制度", metadata={"document_id": "d1", "version_id": "v2"})
        archived = Document(page_content="旧版制度", metadata={"document_id": "d1", "version_id": "v1"})
        legacy = Document(page_content="迁移前内容", metadata={"document_id": "d2"})

        results = filter_current_version_results(
            [(active, 0.9), (archived, 0.95), (legacy, 0.8)],
            current_version_ids={"d1": "v2", "d2": "v3"},
        )

        self.assertEqual([item[0].page_content for item in results], ["新版制度", "迁移前内容"])
