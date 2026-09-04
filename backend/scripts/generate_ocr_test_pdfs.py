"""生成本地 OCR 手工测试文件；该脚本不属于自动化测试套件。"""

from pathlib import Path

import fitz


OUTPUT_DIR = Path(__file__).resolve().parents[2] / "docs"


def generate_image_table_pdf() -> Path:
    """生成仅含表格位图的 PDF，用于验证表格 OCR。"""
    doc = fitz.open()
    page = doc.new_page(width=800, height=500)
    x0, y0 = 50, 50
    cell_w, cell_h = 220, 80
    rows, cols = 4, 3

    for row in range(rows + 1):
        y = y0 + row * cell_h
        page.draw_line((x0, y), (x0 + cols * cell_w, y), width=1)
    for column in range(cols + 1):
        x = x0 + column * cell_w
        page.draw_line((x, y0), (x, y0 + rows * cell_h), width=1)

    table_data = [
        ["序号", "部门", "文档名称"],
        ["1", "研发部", "RAG项目方案"],
        ["2", "产品部", "知识库需求清单"],
        ["3", "运维部", "私有化部署手册"],
    ]
    for row, values in enumerate(table_data):
        for column, text in enumerate(values):
            page.insert_text((x0 + column * cell_w + 20, y0 + row * cell_h + 50), text, fontsize=24)

    image_pdf = fitz.open()
    image_page = image_pdf.new_page(width=800, height=500)
    image_page.insert_image(image_page.rect, pixmap=page.get_pixmap(matrix=fitz.Matrix(2, 2)))
    output_path = OUTPUT_DIR / "ocr_image_table.pdf"
    image_pdf.save(str(output_path))
    image_pdf.close()
    doc.close()
    return output_path


def generate_image_only_pdf() -> Path:
    """生成仅含位图文字的 PDF，用于验证基础 OCR。"""
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((50, 150), "This is OCR TEST PDF 2026", fontsize=32)
    page.insert_text((50, 200), "企业知识库扫描文档测试", fontsize=32)

    image_pdf = fitz.open()
    image_page = image_pdf.new_page(width=600, height=400)
    image_page.insert_image(image_page.rect, pixmap=page.get_pixmap(matrix=fitz.Matrix(2, 2)))
    output_path = OUTPUT_DIR / "ocr-test-image-only.pdf"
    image_pdf.save(str(output_path))
    image_pdf.close()
    doc.close()
    return output_path


if __name__ == "__main__":
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for generated_path in (generate_image_table_pdf(), generate_image_only_pdf()):
        print(f"generated: {generated_path}")
