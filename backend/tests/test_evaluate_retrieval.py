from pathlib import Path
from unittest import TestCase

from scripts.evaluate_retrieval import load_cases, summarize


class EvaluationDatasetTests(TestCase):
    def test_gold_set_has_unique_ids_and_expected_size(self) -> None:
        root = Path(__file__).resolve().parents[2]
        cases = load_cases(root / "data" / "eval" / "retrieval_cases.jsonl")

        self.assertEqual(len(cases), 44)
        self.assertEqual(len({case["id"] for case in cases}), 44)
        self.assertEqual(
            {case["category"] for case in cases},
            {
                "enterprise_policy",
                "policy_name",
                "project_material",
                "cross_document",
                "no_answer",
                "no_permission",
                "realtime_news",
                "calculation",
                "long_document",
            },
        )


class EvaluationMetricTests(TestCase):
    def test_summary_uses_document_level_recall_and_cross_document_coverage(self) -> None:
        records = [
            {
                "category": "cross_document",
                "expected": {"behavior": "answer"},
                "retrieval": {
                    "executed": True,
                    "target_document_count": 2,
                    "target_document_ranks": {"first": 1, "second": 3},
                    "reciprocal_rank": 1.0,
                    "first_target_rank": 1,
                    "retrieval_permission_leak": False,
                },
                "agent": {"executed": False},
            },
            {
                "category": "no_permission",
                "expected": {"behavior": "refuse"},
                "retrieval": {
                    "executed": True,
                    "target_document_count": 0,
                    "target_document_ranks": {},
                    "reciprocal_rank": 0.0,
                    "first_target_rank": None,
                    "retrieval_permission_leak": False,
                },
                "agent": {"executed": False},
            },
        ]

        summary = summarize(records, top_k=3)

        self.assertEqual(summary["retrieval"]["recall_at_3"], 1.0)
        self.assertEqual(summary["retrieval"]["mrr"], 1.0)
        self.assertEqual(
            summary["retrieval"]["complete_cross_document_coverage_at_3"],
            1.0,
        )
        self.assertEqual(
            summary["permission"]["retrieval_permission_leakage_rate"],
            0.0,
        )
