from unittest import TestCase
from unittest.mock import patch

from langchain_core.documents import Document
from langchain_core.messages import AIMessage

from app.rag.context_compressor import compress_document_context
from app.rag.reranker import rerank_results


class RerankerTests(TestCase):
    def test_reranker_uses_cross_scores_to_reorder_candidates(self) -> None:
        first = Document(page_content="公司年会安排", metadata={"chunk_id": "first"})
        second = Document(page_content="培训假规定为五天", metadata={"chunk_id": "second"})

        class FakeModel:
            def invoke(self, _messages):
                return AIMessage(
                    content='[{"id": "0", "score": 0.1}, {"id": "1", "score": 0.9}]'
                )

        with patch("app.rag.reranker.get_chat_model", return_value=FakeModel()):
            results = rerank_results(
                query="培训假有几天？",
                candidates=[(first, 0.9), (second, 0.6)],
                weight=1.0,
            )

        self.assertEqual(results[0][0].metadata["chunk_id"], "second")
        self.assertEqual(results[0][1], 0.9)

    def test_invalid_reranker_response_falls_back_to_original_order(self) -> None:
        candidates = [
            (Document(page_content="第一段", metadata={}), 0.8),
            (Document(page_content="第二段", metadata={}), 0.7),
        ]

        class FakeModel:
            def invoke(self, _messages):
                return AIMessage(content="not json")

        with patch("app.rag.reranker.get_chat_model", return_value=FakeModel()):
            self.assertEqual(
                rerank_results(query="问题", candidates=candidates, weight=0.75),
                candidates,
            )


class ContextCompressionTests(TestCase):
    def test_keeps_relevant_sentences_and_preserves_citation_metadata(self) -> None:
        original = Document(
            page_content=(
                "会议室在一楼。员工每年享有五天带薪培训假。"
                "团建活动安排在十月。培训假申请需要直属主管审批。"
            ),
            metadata={"chunk_id": "chunk-1", "document_id": "doc-1"},
        )

        compressed = compress_document_context(
            original,
            query="培训假有几天，如何申请？",
            max_chars=35,
        )

        self.assertIn("五天带薪培训假", compressed.page_content)
        self.assertEqual(compressed.metadata["chunk_id"], "chunk-1")
        self.assertEqual(compressed.metadata["document_id"], "doc-1")
        self.assertTrue(compressed.metadata["context_compressed"])
