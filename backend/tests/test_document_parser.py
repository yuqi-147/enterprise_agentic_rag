from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

from app.rag.parsers.document_parser import (
    _classify_text_block,
    _embedded_image_ocr_skip_reason,
    _is_scanned_page,
    _normalize_text,
)
from app.rag.parsers.paddle_ocr import _result_texts


class DocumentParserTests(TestCase):
    def test_native_pdf_table_becomes_structured_table_and_row_group(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "budget.pdf"
            pdf = pymupdf.open()
            page = pdf.new_page(width=400, height=260)
            for x in (40, 160, 280, 380):
                page.draw_line((x, 40), (x, 160))
            for y in (40, 80, 120, 160):
                page.draw_line((40, y), (380, y))
            for x, y, text in [
                (55, 65, "Department"), (175, 65, "Budget"), (295, 65, "Year"),
                (55, 105, "Sales"), (175, 105, "100"), (295, 105, "2025"),
                (55, 145, "HR"), (175, 145, "80"), (295, 145, "2025"),
            ]:
                page.insert_text((x, y), text, fontsize=10)
            pdf.save(path)
            pdf.close()

            from app.rag.parsers.document_parser import parse_document

            parsed = parse_document(path)

        table = next(element for element in parsed.elements if element.element_type == "table")
        self.assertEqual(len(parsed.tables), 1)
        self.assertEqual(parsed.tables[0].rows[0]["Department"], "Sales")
        self.assertIn("| Department | Budget | Year |", table.content)
        self.assertEqual(len(table.extra_metadata["table_row_groups"]), 1)
        self.assertEqual(len(parsed.page_fingerprints), 1)
        self.assertEqual(parsed.page_fingerprints[0].page_number, 1)
        self.assertEqual(len(parsed.page_fingerprints[0].content_hash), 64)

    def test_normalizes_spacing_without_losing_paragraph_boundary(self) -> None:
        self.assertEqual(
            _normalize_text(" 第一段   内容\n\n第二段\t内容 "),
            "第一段 内容\n第二段 内容",
        )

    def test_large_short_text_block_is_a_title(self) -> None:
        block = {
            "lines": [{"spans": [{"size": 18.0, "text": "第三章"}]}]
        }
        self.assertEqual(_classify_text_block(block, "第三章", 10.0), "title")

    def test_text_dense_page_is_not_scanned(self) -> None:
        class Rect:
            width = 600
            height = 800

        class Page:
            rect = Rect()

            def get_images(self, full: bool):
                return []

        self.assertFalse(_is_scanned_page(Page(), "policy content " * 100))

    def test_sparse_native_cover_without_page_image_is_not_scanned(self) -> None:
        class Rect:
            width = 600
            height = 800

        class Page:
            rect = Rect()

            def get_images(self, full: bool):
                return []

        self.assertFalse(
            _is_scanned_page(Page(), "Employee Handbook 2026 Edition")
        )

    def test_paddle_result_adapter_reads_recognition_texts(self) -> None:
        self.assertEqual(
            _result_texts({"res": {"rec_texts": ["第一行", "第二行"]}}),
            ["第一行", "第二行"],
        )

    def test_skips_tall_embedded_image_ocr_to_protect_small_worker(self) -> None:
        self.assertEqual(
            _embedded_image_ocr_skip_reason(width=736, height=11219),
            "max_side_exceeded",
        )
