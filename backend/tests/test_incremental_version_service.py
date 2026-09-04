from unittest import TestCase

from app.rag.parsers.document_parser import ParsedDocument, ParsedPageFingerprint
from app.services.incremental_version_service import build_incremental_page_plan


def _parsed(*hashes: str) -> ParsedDocument:
    return ParsedDocument(
        elements=[],
        assets=[],
        page_fingerprints=[
            ParsedPageFingerprint(
                page_number=index,
                content_hash=value,
                element_count=1,
                parser_version="test",
            )
            for index, value in enumerate(hashes, start=1)
        ],
    )


class IncrementalVersionPlanTests(TestCase):
    def test_reuses_only_unchanged_prefix_before_first_changed_page(self) -> None:
        plan = build_incremental_page_plan(
            previous_page_hashes={1: "a", 2: "b", 3: "c", 4: "d"},
            parsed_document=_parsed("a", "changed", "c", "d"),
        )

        self.assertEqual(plan.reusable_page_numbers, [1])
        self.assertEqual(plan.rebuild_page_numbers, [2, 3, 4])

    def test_appended_pages_keep_existing_prefix_reusable(self) -> None:
        plan = build_incremental_page_plan(
            previous_page_hashes={1: "a", 2: "b"},
            parsed_document=_parsed("a", "b", "new"),
        )

        self.assertEqual(plan.reusable_page_numbers, [1, 2])
        self.assertEqual(plan.rebuild_page_numbers, [3])

    def test_first_page_change_forces_full_rebuild(self) -> None:
        plan = build_incremental_page_plan(
            previous_page_hashes={1: "a", 2: "b"},
            parsed_document=_parsed("changed", "b"),
        )

        self.assertTrue(plan.is_full_rebuild)
        self.assertEqual(plan.rebuild_page_numbers, [1, 2])
