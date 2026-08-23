import unittest

from app.schemas.chat import ChatCitation
from app.services.citation_service import (
    cited_chunk_ids,
    citations_used_in_answer,
)


class CitationServiceTests(unittest.TestCase):
    def test_keeps_only_evidence_explicitly_bound_to_answer_facts(self) -> None:
        answer = (
            "员工每年享有 3 天带薪培训假【引用:chunk-training】。"
            "申请须经直属主管审批【引用:chunk-approval】。"
            "重复引用【引用:chunk-training】不应重复展示。"
        )
        citations = [
            ChatCitation(chunk_id="chunk-approval", filename="审批流程.md"),
            ChatCitation(chunk_id="chunk-unused", filename="无关文档.md"),
            ChatCitation(chunk_id="chunk-training", filename="培训制度.md"),
        ]

        result = citations_used_in_answer(answer, citations)

        self.assertEqual(
            [citation.chunk_id for citation in result],
            ["chunk-training", "chunk-approval"],
        )
        self.assertEqual(cited_chunk_ids(answer), ["chunk-training", "chunk-approval"])

    def test_ignores_unknown_or_malformed_markers(self) -> None:
        answer = "没有依据【引用:unknown】；错误格式【引用】。"
        citations = [ChatCitation(chunk_id="known", filename="制度.md")]

        self.assertEqual(citations_used_in_answer(answer, citations), [])


if __name__ == "__main__":
    unittest.main()
