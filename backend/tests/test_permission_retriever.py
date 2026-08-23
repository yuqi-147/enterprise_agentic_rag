from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from langchain_core.documents import Document

from app.rag.retrievers.permission_retriever import (
    build_permission_expr,
    reciprocal_rank_fusion,
    search_knowledge,
    select_reliable_results,
)


def _document(
    content: str,
    *,
    chunk_id: str,
    document_id: str,
) -> Document:
    """创建带最小业务元数据的测试 Chunk。"""

    return Document(
        page_content=content,
        metadata={
            "chunk_id": chunk_id,
            "document_id": document_id,
        },
    )


class SelectReliableResultsTests(TestCase):
    def test_filters_low_scores_duplicates_and_document_overflow(self) -> None:
        raw_results = [
            (_document("公司制度正文", chunk_id="c1", document_id="d1"), 0.82),
            (_document("第二条相关制度", chunk_id="c2", document_id="d1"), 0.76),
            (_document("第三条同文档内容", chunk_id="c3", document_id="d1"), 0.71),
            (_document(" 公司制度正文 ", chunk_id="c4", document_id="d2"), 0.69),
            (_document("另一个文档证据", chunk_id="c5", document_id="d2"), 0.63),
            (_document("明显不相关", chunk_id="c6", document_id="d3"), 0.20),
        ]

        results = select_reliable_results(
            raw_results,
            k=5,
            min_score=0.35,
            max_chunks_per_document=2,
            duplicate_threshold=0.92,
        )

        self.assertEqual(
            [document.metadata["chunk_id"] for document, _score in results],
            ["c1", "c2", "c5"],
        )

    def test_orders_results_by_cosine_score(self) -> None:
        raw_results = [
            (_document("较低", chunk_id="c1", document_id="d1"), 0.45),
            (_document("较高", chunk_id="c2", document_id="d2"), 0.80),
        ]

        results = select_reliable_results(
            raw_results,
            k=2,
            min_score=0.35,
            max_chunks_per_document=2,
            duplicate_threshold=0.92,
        )

        self.assertEqual([score for _document, score in results], [0.80, 0.45])


class ReciprocalRankFusionTests(TestCase):
    def test_fuses_dense_and_bm25_and_rejects_lexical_noise(self) -> None:
        first = _document("Polaris 项目", chunk_id="c1", document_id="d1")
        second = _document("普通制度", chunk_id="c2", document_id="d2")
        lexical_noise = _document("项目模板", chunk_id="c3", document_id="d3")

        results = reciprocal_rank_fusion(
            dense_results=[
                (first, 0.75),
                (second, 0.55),
                (lexical_noise, 0.20),
            ],
            bm25_results=[
                (first, 8.0),
                (lexical_noise, 7.0),
                (second, 2.0),
            ],
            rrf_k=60,
            dense_min_score=0.35,
            hybrid_dense_floor=0.25,
            bm25_relative_threshold=0.50,
        )

        self.assertEqual(
            [document.metadata["chunk_id"] for document, _score in results],
            ["c1", "c2"],
        )
        self.assertGreater(results[0][1], results[1][1])


class SearchKnowledgeTests(TestCase):
    def test_expands_candidates_and_keeps_permission_filter(self) -> None:
        class FakeVectorStore:
            def __init__(self) -> None:
                self.arguments: dict = {}

            def similarity_search_with_score(self, **kwargs):
                self.arguments = kwargs
                return []

        vector_store = FakeVectorStore()
        settings = SimpleNamespace(
            retrieval_mode="dense",
            retrieval_candidate_multiplier=4,
            retrieval_candidate_limit=80,
            retrieval_min_score=0.35,
            retrieval_max_chunks_per_document=2,
            retrieval_duplicate_threshold=0.92,
        )

        with (
            patch(
                "app.rag.retrievers.permission_retriever.get_vector_store",
                return_value=vector_store,
            ),
            patch(
                "app.rag.retrievers.permission_retriever.get_settings",
                return_value=settings,
            ),
        ):
            results = search_knowledge(
                query="  公司培训制度  ",
                tenant_id="company_a",
                department_id="Sales",
                k=5,
            )

        self.assertEqual(results, [])
        self.assertEqual(vector_store.arguments["query"], "公司培训制度")
        self.assertEqual(vector_store.arguments["k"], 20)
        self.assertIn('tenant_id == "company_a"', vector_store.arguments["expr"])
        self.assertIn('"Sales"', vector_store.arguments["expr"])

    def test_escapes_permission_expression_values(self) -> None:
        expression = build_permission_expr(
            tenant_id='company"a',
            department_id="AI\\Research",
        )

        self.assertIn('company\\"a', expression)
        self.assertIn("AI\\\\Research", expression)
