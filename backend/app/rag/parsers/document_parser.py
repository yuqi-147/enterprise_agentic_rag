"""将不同格式文档解析为保留版面信息的统一内容元素。"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from html import escape
from pathlib import Path
from statistics import median

import pymupdf
from langchain_core.documents import Document
from langchain_community.document_loaders import Docx2txtLoader, TextLoader

from app.core.config import get_settings


class UnsupportedDocumentTypeError(ValueError):
    """上传了系统暂不支持的文件类型。"""


class OcrRuntimeUnavailableError(RuntimeError):
    """扫描页需要 OCR，但当前 Worker 没有配置 OCR 运行时。"""


@dataclass(frozen=True)
class ParsedElement:
    element_key: str
    element_type: str
    element_order: int
    page_number: int | None
    bbox: list[float] | None
    heading_path: list[str]
    content: str | None
    content_hash: str
    parser_name: str
    parser_version: str
    parse_confidence: float | None = None
    extra_metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ParsedAsset:
    element_key: str
    asset_type: str
    page_number: int | None
    bbox: list[float] | None
    content: bytes
    content_type: str
    content_hash: str
    ocr_text: str | None = None


@dataclass(frozen=True)
class ParsedTable:
    """一张已抽取的原生 PDF 表格，关联同一个 table DocumentElement。"""

    element_key: str
    page_number: int
    bbox: list[float]
    heading_path: list[str]
    markdown: str
    html: str
    column_definitions: list[str]
    rows: list[dict[str, str]]
    row_groups: list[str]
    content_hash: str


@dataclass(frozen=True)
class ParsedPageFingerprint:
    page_number: int
    content_hash: str
    element_count: int
    parser_version: str | None


@dataclass(frozen=True)
class ParsedDocument:
    elements: list[ParsedElement]
    assets: list[ParsedAsset]
    tables: list[ParsedTable] = field(default_factory=list)
    page_fingerprints: list[ParsedPageFingerprint] = field(default_factory=list)
    # 新版本复用的元素键 -> 源版本 element_id；持久化层据此克隆表格/图片资产。
    reused_element_source_ids: dict[str, str] = field(default_factory=dict)

    def to_langchain_documents(self) -> list[Document]:
        """保留现有 splitter 接口，后续父子切分将直接使用 elements。"""

        return [
            Document(
                page_content=element.content,
                metadata={
                    "page_number": element.page_number,
                    "heading_path": element.heading_path,
                    "element_type": element.element_type,
                    "element_key": element.element_key,
                    "bbox": element.bbox,
                },
            )
            for element in self.elements
            if element.content
        ]


def parse_document(
    file_path: Path,
    *,
    table_row_group_size: int = 20,
    page_numbers: set[int] | None = None,
    initial_element_order: int = 0,
    initial_heading_path: list[str] | None = None,
    fingerprints_only: bool = False,
) -> ParsedDocument:
    """解析器路由：PDF 使用版面感知解析，其他格式生成基础元素。"""

    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        return _parse_pdf(
            file_path,
            table_row_group_size=table_row_group_size,
            page_numbers=page_numbers,
            initial_element_order=initial_element_order,
            initial_heading_path=initial_heading_path,
            fingerprints_only=fingerprints_only,
        )
    if fingerprints_only:
        # DOCX/Markdown 暂无稳定的页边界；仍返回一页内容指纹供后续扩展。
        page_numbers = None
    if suffix == ".docx":
        return _parse_loader_documents(Docx2txtLoader(str(file_path)).load())
    if suffix == ".md":
        return _parse_loader_documents(
            TextLoader(
                str(file_path), encoding="utf-8", autodetect_encoding=True
            ).load()
        )
    raise UnsupportedDocumentTypeError(f"暂不支持该文件类型：{suffix}")


def _parse_loader_documents(documents: list[Document]) -> ParsedDocument:
    elements: list[ParsedElement] = []
    for order, document in enumerate(documents):
        content = _normalize_text(document.page_content)
        if not content:
            continue
        elements.append(
            ParsedElement(
                element_key=f"element-{order}",
                element_type="paragraph",
                element_order=order,
                page_number=document.metadata.get("page_number"),
                bbox=None,
                heading_path=[],
                content=content,
                content_hash=_hash_text(content),
                parser_name="langchain_loader",
                parser_version="1",
            )
        )
    combined_content = "\n".join(item.content or "" for item in elements)
    return ParsedDocument(
        elements=elements,
        assets=[],
        page_fingerprints=[
            ParsedPageFingerprint(
                page_number=1,
                content_hash=_hash_text(combined_content),
                element_count=len(elements),
                parser_version="langchain_loader-1",
            )
        ] if elements else [],
    )


def _parse_pdf(
    file_path: Path,
    *,
    table_row_group_size: int,
    page_numbers: set[int] | None = None,
    initial_element_order: int = 0,
    initial_heading_path: list[str] | None = None,
    fingerprints_only: bool = False,
) -> ParsedDocument:
    elements: list[ParsedElement] = []
    assets: list[ParsedAsset] = []
    tables: list[ParsedTable] = []
    page_fingerprints: list[ParsedPageFingerprint] = []
    heading_path: list[str] = list(initial_heading_path or [])
    order = initial_element_order

    with pymupdf.open(file_path) as pdf:
        parser_version = pymupdf.VersionBind
        for page_index, page in enumerate(pdf):
            page_number = page_index + 1
            if page_numbers is not None and page_number not in page_numbers:
                continue
            page_start_order = order
            blocks = [block for block in page.get_text("dict")["blocks"] if block["type"] == 0]
            native_text = "\n".join(_block_text(block) for block in blocks)
            page_hash = _page_content_hash(
                pdf=pdf,
                page=page,
                native_text=native_text,
            )
            if fingerprints_only:
                page_fingerprints.append(
                    ParsedPageFingerprint(
                        page_number=page_number,
                        content_hash=page_hash,
                        element_count=0,
                        parser_version=parser_version,
                    )
                )
                continue
            is_scanned = _is_scanned_page(page, native_text)
            detected_tables = [] if is_scanned else _find_page_tables(page)
            table_bboxes = [item[1] for item in detected_tables]

            if is_scanned:
                ocr_text = _run_page_ocr(page)
                if not ocr_text:
                    raise OcrRuntimeUnavailableError(
                        f"第 {page_number} 页需要 OCR，但当前 Worker 未配置 PaddleOCR"
                    )
                content = _normalize_text(ocr_text)
                if content:
                    elements.append(
                        ParsedElement(
                            element_key=f"element-{order}",
                            element_type="paragraph",
                            element_order=order,
                            page_number=page_number,
                            bbox=[0.0, 0.0, page.rect.width, page.rect.height],
                            heading_path=heading_path.copy(),
                            content=content,
                            content_hash=_hash_text(content),
                            parser_name="paddleocr",
                            parser_version="pending-container-runtime",
                            extra_metadata={"source": "page_ocr", "is_scanned": True},
                        )
                    )
                    order += 1
            else:
                font_sizes = _font_sizes(blocks)
                page_median_font_size = median(font_sizes) if font_sizes else 0.0
                for block in blocks:
                    if _block_belongs_to_table(block, table_bboxes):
                        continue
                    content = _normalize_text(_block_text(block))
                    if not content:
                        continue
                    element_type = _classify_text_block(
                        block, content, page_median_font_size
                    )
                    if element_type == "title":
                        heading_path = [content]
                    elements.append(
                        ParsedElement(
                            element_key=f"element-{order}",
                            element_type=element_type,
                            element_order=order,
                            page_number=page_number,
                            bbox=[float(item) for item in block["bbox"]],
                            heading_path=heading_path.copy(),
                            content=content,
                            content_hash=_hash_text(content),
                            parser_name="pymupdf",
                            parser_version=parser_version,
                            extra_metadata={"source": "native_text", "is_scanned": False},
                        )
                    )
                    order += 1

                for table_index, (table, table_bbox) in enumerate(detected_tables):
                    element_key = f"element-{order}"
                    parsed_table = _parse_table(
                        table,
                        element_key=element_key,
                        page_number=page_number,
                        bbox=table_bbox,
                        heading_path=heading_path.copy(),
                        row_group_size=table_row_group_size,
                    )
                    if parsed_table is None:
                        continue
                    elements.append(
                        ParsedElement(
                            element_key=element_key,
                            element_type="table",
                            element_order=order,
                            page_number=page_number,
                            bbox=table_bbox,
                            heading_path=heading_path.copy(),
                            content=parsed_table.markdown,
                            content_hash=parsed_table.content_hash,
                            parser_name="pymupdf.find_tables",
                            parser_version=parser_version,
                            extra_metadata={
                                "table_index": table_index,
                                "row_count": len(parsed_table.rows),
                                "column_count": len(parsed_table.column_definitions),
                                "table_row_groups": parsed_table.row_groups,
                            },
                        )
                    )
                    tables.append(parsed_table)
                    order += 1

            for image_number, image in enumerate(page.get_images(full=True)):
                xref = image[0]
                extracted = pdf.extract_image(xref)
                image_bytes = extracted["image"]
                extension = extracted.get("ext", "png")
                image_bbox = _first_image_bbox(page, xref)
                element_key = f"element-{order}"
                image_hash = sha256(image_bytes).hexdigest()
                image_width = int(extracted.get("width", 0) or 0)
                image_height = int(extracted.get("height", 0) or 0)
                ocr_skip_reason = _embedded_image_ocr_skip_reason(
                    width=image_width,
                    height=image_height,
                )
                ocr_text = (
                    None
                    if ocr_skip_reason is not None
                    else _run_image_ocr(image_bytes, extension)
                )
                image_content = (
                    f"图片 OCR 文本：{ocr_text}"
                    if ocr_text
                    else None
                )
                elements.append(
                    ParsedElement(
                        element_key=element_key,
                        element_type="image",
                        element_order=order,
                        page_number=page_number,
                        bbox=image_bbox,
                        heading_path=heading_path.copy(),
                        content=image_content,
                        content_hash=image_hash,
                        parser_name="pymupdf",
                        parser_version=parser_version,
                        extra_metadata={
                            "xref": xref,
                            "image_number": image_number,
                            "image_width": image_width,
                            "image_height": image_height,
                            "has_ocr_text": bool(ocr_text),
                            "ocr_skipped_reason": ocr_skip_reason,
                        },
                    )
                )
                assets.append(
                    ParsedAsset(
                        element_key=element_key,
                        asset_type="image",
                        page_number=page_number,
                        bbox=image_bbox,
                        content=image_bytes,
                        content_type=f"image/{extension}",
                        content_hash=image_hash,
                        ocr_text=ocr_text,
                    )
                )
                order += 1

            page_fingerprints.append(
                ParsedPageFingerprint(
                    page_number=page_number,
                    content_hash=page_hash,
                    element_count=order - page_start_order,
                    parser_version=parser_version,
                )
            )

    return ParsedDocument(
        elements=elements,
        assets=assets,
        tables=tables,
        page_fingerprints=page_fingerprints,
    )


def _find_page_tables(page: pymupdf.Page) -> list[tuple[object, list[float]]]:
    """检测原生 PDF 表格；检测失败不影响正文解析。"""

    try:
        finder = page.find_tables()
        raw_tables = getattr(finder, "tables", [])
    except Exception:
        return []
    results: list[tuple[object, list[float]]] = []
    for table in raw_tables:
        bbox = getattr(table, "bbox", None)
        if not bbox or len(bbox) != 4:
            continue
        results.append((table, [float(value) for value in bbox]))
    return results


def _block_belongs_to_table(block: dict, table_bboxes: list[list[float]]) -> bool:
    if not table_bboxes:
        return False
    x0, y0, x1, y1 = (float(value) for value in block["bbox"])
    block_area = max((x1 - x0) * (y1 - y0), 1.0)
    for tx0, ty0, tx1, ty1 in table_bboxes:
        overlap = max(0.0, min(x1, tx1) - max(x0, tx0)) * max(
            0.0,
            min(y1, ty1) - max(y0, ty0),
        )
        if overlap / block_area >= 0.8:
            return True
    return False


def _parse_table(
    table: object,
    *,
    element_key: str,
    page_number: int,
    bbox: list[float],
    heading_path: list[str],
    row_group_size: int = 20,
) -> ParsedTable | None:
    """转换 PyMuPDF Table 为 Markdown、JSON 行和可召回行组。"""

    try:
        extracted_rows = getattr(table, "extract")()
        raw_headers = list(getattr(getattr(table, "header"), "names", []) or [])
    except Exception:
        return None
    if not extracted_rows:
        return None

    width = max(len(row) for row in extracted_rows if row) if extracted_rows else 0
    if width == 0:
        return None
    rows = [_normalize_table_row(row, width) for row in extracted_rows]
    headers = _table_headers(raw_headers, rows, width)
    if rows and _same_row_as_headers(rows[0], headers):
        rows = rows[1:]

    row_dicts = [
        {headers[index]: row[index] for index in range(width)}
        for row in rows
    ]
    markdown = _table_markdown(headers, rows)
    if not markdown.strip():
        return None
    return ParsedTable(
        element_key=element_key,
        page_number=page_number,
        bbox=bbox,
        heading_path=heading_path,
        markdown=markdown,
        html=_table_html(headers, rows),
        column_definitions=headers,
        rows=row_dicts,
        row_groups=_table_row_groups(headers, rows, row_group_size=row_group_size),
        content_hash=_hash_text(markdown),
    )


def _normalize_table_row(row: list[object] | tuple[object, ...], width: int) -> list[str]:
    cells = ["" if cell is None else _normalize_text(str(cell)) for cell in row]
    return (cells + [""] * width)[:width]


def _table_headers(raw_headers: list[object], rows: list[list[str]], width: int) -> list[str]:
    candidates = _normalize_table_row(raw_headers, width) if raw_headers else []
    if not any(candidates) and rows:
        candidates = rows[0]
    names: list[str] = []
    seen: dict[str, int] = {}
    for index in range(width):
        base = (candidates[index] if index < len(candidates) else "").strip()
        base = base or f"column_{index + 1}"
        seen[base] = seen.get(base, 0) + 1
        names.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    return names


def _same_row_as_headers(row: list[str], headers: list[str]) -> bool:
    return [cell.strip() for cell in row] == [header.strip() for header in headers]


def _table_markdown(headers: list[str], rows: list[list[str]]) -> str:
    def cell(value: str) -> str:
        return value.replace("|", "\\|").replace("\n", "<br>")

    lines = [
        "| " + " | ".join(cell(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(cell(value) for value in row) + " |" for row in rows)
    return "\n".join(lines)


def _table_html(headers: list[str], rows: list[list[str]]) -> str:
    header_html = "".join(f"<th>{escape(header)}</th>" for header in headers)
    row_html = "".join(
        "<tr>" + "".join(f"<td>{escape(value)}</td>" for value in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{header_html}</tr></thead><tbody>{row_html}</tbody></table>"


def _table_row_groups(
    headers: list[str],
    rows: list[list[str]],
    *,
    row_group_size: int,
) -> list[str]:
    groups: list[str] = []
    for start in range(0, len(rows), row_group_size):
        group_rows = rows[start : start + row_group_size]
        lines = ["表格列：" + "、".join(headers)]
        for row in group_rows:
            lines.append("；".join(
                f"{headers[index]}={row[index]}" for index in range(len(headers))
            ))
        groups.append("\n".join(lines))
    return groups


def _run_page_ocr(page: pymupdf.Page) -> str:
    """OCR 由 Linux Worker 的 PaddleOCR 运行时提供，未安装时安全失败。"""

    try:
        from app.rag.parsers.paddle_ocr import recognize_page
    except ImportError:
        return ""
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
    try:
        return recognize_page(pixmap.tobytes("png"))
    except RuntimeError:
        return ""


def _run_image_ocr(image_bytes: bytes, extension: str) -> str | None:
    try:
        from app.rag.parsers.paddle_ocr import recognize_image
    except ImportError:
        return None
    try:
        return recognize_image(image_bytes, extension=extension) or None
    except RuntimeError:
        return None


def _embedded_image_ocr_skip_reason(*, width: int, height: int) -> str | None:
    """原生 PDF 的辅助图片超出资源保护阈值时跳过 OCR。"""

    if width <= 0 or height <= 0:
        return None
    settings = get_settings()
    if max(width, height) > settings.ocr_embedded_image_max_side:
        return "max_side_exceeded"
    if width * height > settings.ocr_embedded_image_max_pixels:
        return "max_pixels_exceeded"
    return None


def _first_image_bbox(page: pymupdf.Page, xref: int) -> list[float] | None:
    rects = page.get_image_rects(xref)
    if not rects:
        return None
    rect = rects[0]
    return [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)]


def _is_scanned_page(page: pymupdf.Page, native_text: str) -> bool:
    native_characters = len("".join(native_text.split()))
    page_area = max(float(page.rect.width * page.rect.height), 1.0)
    if native_characters < 20:
        return True

    # 低文本密度本身不足以判定扫描件：封面、章节页和表格页常常只有少量
    # 可提取文字。仅当同页有覆盖大部分页面的大图时，才判为扫描/图片页。
    low_text_density = native_characters < max(80, page_area * 0.00015)
    has_page_sized_image = any(
        float(rect.width * rect.height) / page_area >= 0.60
        for image in page.get_images(full=True)
        for rect in page.get_image_rects(image[0])
    )
    return low_text_density and has_page_sized_image


def _block_text(block: dict) -> str:
    return "\n".join(
        "".join(span["text"] for span in line["spans"])
        for line in block.get("lines", [])
    )


def _font_sizes(blocks: list[dict]) -> list[float]:
    return [
        float(span["size"])
        for block in blocks
        for line in block.get("lines", [])
        for span in line.get("spans", [])
        if span.get("size")
    ]


def _classify_text_block(block: dict, content: str, median_font_size: float) -> str:
    largest_font = max(
        (
            float(span["size"])
            for line in block.get("lines", [])
            for span in line.get("spans", [])
        ),
        default=0.0,
    )
    if len(content) <= 160 and largest_font >= max(14.0, median_font_size * 1.20):
        return "title"
    return "paragraph"


def _normalize_text(value: str) -> str:
    return "\n".join(" ".join(line.split()) for line in value.splitlines() if line.strip())


def _hash_text(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _page_content_hash(
    *,
    pdf: pymupdf.Document,
    page: pymupdf.Page,
    native_text: str,
) -> str:
    """页面文字、图片内容和尺寸共同构成稳定指纹，避免仅凭页码误复用。"""

    image_hashes: list[str] = []
    for image in page.get_images(full=True):
        try:
            image_hashes.append(sha256(pdf.extract_image(image[0])["image"]).hexdigest())
        except Exception:
            image_hashes.append(f"xref:{image[0]}")
    payload = "\n".join(
        [
            _normalize_text(native_text),
            f"size:{page.rect.width:.3f}x{page.rect.height:.3f}",
            *image_hashes,
        ]
    )
    # 扫描页没有原生文本；渲染结果用于识别替换/修改后的页面。
    if not native_text.strip():
        payload += "\nrender:" + sha256(
            page.get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False).tobytes("png")
        ).hexdigest()
    return _hash_text(payload)
