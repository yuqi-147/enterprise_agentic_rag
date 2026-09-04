"""基于统一 DocumentElement 的父子 Chunk 构建器。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.rag.parsers.document_parser import ParsedDocument, ParsedElement


@dataclass(frozen=True)
class ChunkSpec:
    """写入关系型数据库的 Chunk 定义；仅 child 会同时写入向量库。"""

    chunk_id: str
    version_id: str
    element_id: str | None
    parent_chunk_id: str | None
    chunk_type: str
    chunk_order: int
    page_number: int | None
    heading_path: list[str]
    content: str
    normalized_content_hash: str
    extra_metadata: dict


@dataclass(frozen=True)
class ParentChildChunks:
    chunks: list[ChunkSpec]
    vector_documents: list[Document]
    vector_ids: list[str]
    child_vector_ids: list[str]


@dataclass
class _ParentGroup:
    heading_path: list[str]
    elements: list[ParsedElement]

    @property
    def content_length(self) -> int:
        return sum(len(element.content or "") for element in self.elements)


def build_parent_child_chunks(
    *,
    parsed_document: ParsedDocument,
    element_ids: dict[str, str],
    version_id: str,
    child_chunk_size: int,
    child_chunk_overlap: int,
    parent_max_chars: int,
    document_title: str = "",
    document_summary_max_chars: int = 3600,
    section_summary_max_chars: int = 1800,
) -> ParentChildChunks:
    """构造章节/元素 Parent 与用于召回的 Child。

    Parent 由同一标题路径下连续的文本元素组成；Child 绝不跨越一个
    DocumentElement。表格被作为独立 Parent，避免与相邻段落混合。
    """

    groups = _group_elements(
        parsed_document.elements,
        parent_max_chars=parent_max_chars,
    )
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=child_chunk_size,
        chunk_overlap=child_chunk_overlap,
        separators=["\n\n", "\n", "。", "!", "?", ";", ",", " ", ""],
    )

    specs: list[ChunkSpec] = []
    vector_documents: list[Document] = []
    vector_ids: list[str] = []
    child_vector_ids: list[str] = []
    chunk_order = 0

    summary_specs, summary_documents = _build_hierarchical_summaries(
        groups=groups,
        version_id=version_id,
        document_title=document_title,
        document_summary_max_chars=document_summary_max_chars,
        section_summary_max_chars=section_summary_max_chars,
        initial_chunk_order=chunk_order,
    )
    specs.extend(summary_specs)
    vector_documents.extend(summary_documents)
    vector_ids.extend(item.metadata["chunk_id"] for item in summary_documents)
    chunk_order += len(summary_specs)

    for group in groups:
        parent_chunk_id = str(uuid4())
        parent_content = _parent_content(group)
        first_page = group.elements[0].page_number
        parent_order = chunk_order
        chunk_order += 1
        specs.append(
            ChunkSpec(
                chunk_id=parent_chunk_id,
                version_id=version_id,
                element_id=None,
                parent_chunk_id=None,
                chunk_type="parent",
                chunk_order=parent_order,
                page_number=first_page,
                heading_path=group.heading_path,
                content=parent_content,
                normalized_content_hash=_content_hash(parent_content),
                extra_metadata={
                    "element_count": len(group.elements),
                    "element_ids": [
                        element_ids[element.element_key]
                        for element in group.elements
                        if element.element_key in element_ids
                    ],
                    "page_numbers": sorted(
                        {
                            element.page_number
                            for element in group.elements
                            if element.page_number is not None
                        }
                    ),
                },
            )
        )

        for element in group.elements:
            raw_content = (element.content or "").strip()
            if not raw_content:
                continue
            if element.element_type == "table":
                # 表格 Parent 保留整表，Child 按 10～30 行一组（当前默认 20 行）召回。
                child_texts = element.extra_metadata.get("table_row_groups") or [raw_content]
                child_type = "table_row_group"
            elif element.element_type == "image":
                child_texts = [raw_content]
                child_type = "image_ocr"
            else:
                child_texts = splitter.split_text(raw_content)
                child_type = "child"
            for child_index, child_text in enumerate(child_texts):
                child_chunk_id = str(uuid4())
                child_content = _child_content(
                    content=child_text,
                    heading_path=element.heading_path or group.heading_path,
                )
                child_order = chunk_order
                chunk_order += 1
                heading_path = element.heading_path or group.heading_path
                specs.append(
                    ChunkSpec(
                        chunk_id=child_chunk_id,
                        version_id=version_id,
                        element_id=element_ids.get(element.element_key),
                        parent_chunk_id=parent_chunk_id,
                        chunk_type=child_type,
                        chunk_order=child_order,
                        page_number=element.page_number,
                        heading_path=heading_path,
                        content=child_content,
                        normalized_content_hash=_content_hash(child_content),
                        extra_metadata={
                            "source_element_type": element.element_type,
                            "source_element_order": element.element_order,
                            "child_index_in_element": child_index,
                            "parent_chunk_order": parent_order,
                        },
                    )
                )
                vector_ids.append(child_chunk_id)
                child_vector_ids.append(child_chunk_id)
                vector_documents.append(
                    Document(
                        page_content=child_content,
                        metadata={
                            "chunk_id": child_chunk_id,
                            "parent_chunk_id": parent_chunk_id,
                            "version_id": version_id,
                            "chunk_type": child_type,
                            "element_id": element_ids.get(element.element_key),
                            "page_number": element.page_number,
                            "heading_path": heading_path,
                            "section_key": _section_key(heading_path),
                            "chunk_index": child_order,
                        },
                    )
                )

    return ParentChildChunks(
        chunks=specs,
        vector_documents=vector_documents,
        vector_ids=vector_ids,
        child_vector_ids=child_vector_ids,
    )


def _build_hierarchical_summaries(
    *,
    groups: list[_ParentGroup],
    version_id: str,
    document_title: str,
    document_summary_max_chars: int,
    section_summary_max_chars: int,
    initial_chunk_order: int,
) -> tuple[list[ChunkSpec], list[Document]]:
    """生成可向量化的 L1 文档摘要与 L2 章节摘要。

    摘要完全由已解析文本和标题路径确定，不额外调用 LLM；索引成本可预测，且可
    随版本重建。它们只用于缩小候选范围，不会作为最终回答证据。
    """

    if not groups:
        return [], []

    ordered_sections: dict[str, list[_ParentGroup]] = {}
    for group in groups:
        ordered_sections.setdefault(_section_key(group.heading_path), []).append(group)

    document_id = str(uuid4())
    document_content = _document_summary_content(
        title=document_title,
        sections=list(ordered_sections.values()),
        max_chars=document_summary_max_chars,
    )
    specs: list[ChunkSpec] = [
        ChunkSpec(
            chunk_id=document_id,
            version_id=version_id,
            element_id=None,
            parent_chunk_id=None,
            chunk_type="document_summary",
            chunk_order=initial_chunk_order,
            page_number=groups[0].elements[0].page_number,
            heading_path=[],
            content=document_content,
            normalized_content_hash=_content_hash(document_content),
            extra_metadata={"retrieval_tier": "l1"},
        )
    ]
    documents: list[Document] = [
        Document(
            page_content=document_content,
            metadata={
                "chunk_id": document_id,
                "version_id": version_id,
                "chunk_type": "document_summary",
                "retrieval_tier": "l1",
                "section_key": "",
                "page_number": groups[0].elements[0].page_number,
                "heading_path": [],
            },
        )
    ]

    for index, (section_key, section_groups) in enumerate(ordered_sections.items(), start=1):
        heading_path = section_groups[0].heading_path
        content = _section_summary_content(
            heading_path=heading_path,
            groups=section_groups,
            max_chars=section_summary_max_chars,
        )
        chunk_id = str(uuid4())
        page_number = section_groups[0].elements[0].page_number
        specs.append(
            ChunkSpec(
                chunk_id=chunk_id,
                version_id=version_id,
                element_id=None,
                parent_chunk_id=None,
                chunk_type="section_summary",
                chunk_order=initial_chunk_order + index,
                page_number=page_number,
                heading_path=heading_path,
                content=content,
                normalized_content_hash=_content_hash(content),
                extra_metadata={"retrieval_tier": "l2", "section_key": section_key},
            )
        )
        documents.append(
            Document(
                page_content=content,
                metadata={
                    "chunk_id": chunk_id,
                    "version_id": version_id,
                    "chunk_type": "section_summary",
                    "retrieval_tier": "l2",
                    "section_key": section_key,
                    "page_number": page_number,
                    "heading_path": heading_path,
                },
            )
        )
    return specs, documents


def build_hierarchical_summaries_from_parent_chunks(
    *,
    parent_chunks: list[object],
    version_id: str,
    document_title: str,
    document_summary_max_chars: int,
    section_summary_max_chars: int,
    initial_chunk_order: int | None = None,
) -> tuple[list[ChunkSpec], list[Document]]:
    """为已索引版本回填 L1/L2，不重新解析原文件或重建 Child。"""

    groups: list[_ParentGroup] = []
    max_order = -1
    for parent in sorted(parent_chunks, key=lambda item: int(item.chunk_order)):
        content = str(parent.content or "").strip()
        if not content:
            continue
        max_order = max(max_order, int(parent.chunk_order))
        heading_path = list(parent.heading_path or [])
        element = ParsedElement(
            element_key=f"backfill-{parent.chunk_id}",
            element_type="paragraph",
            element_order=int(parent.chunk_order),
            page_number=parent.page_number,
            bbox=None,
            heading_path=heading_path,
            content=content,
            content_hash=_content_hash(content),
            parser_name="hierarchical_summary_backfill",
            parser_version="1",
        )
        groups.append(_ParentGroup(heading_path=heading_path, elements=[element]))

    return _build_hierarchical_summaries(
        groups=groups,
        version_id=version_id,
        document_title=document_title,
        document_summary_max_chars=document_summary_max_chars,
        section_summary_max_chars=section_summary_max_chars,
        initial_chunk_order=(
            max_order + 1 if initial_chunk_order is None else initial_chunk_order
        ),
    )


def _section_key(heading_path: list[str]) -> str:
    raw = "\x1f".join(item.strip() for item in heading_path if item.strip()) or "__root__"
    return sha256(raw.encode("utf-8")).hexdigest()[:24]


def _document_summary_content(
    *,
    title: str,
    sections: list[list[_ParentGroup]],
    max_chars: int,
) -> str:
    heading_lines = [
        " > ".join(groups[0].heading_path) or "未命名章节"
        for groups in sections
    ]
    excerpts = [
        _section_summary_content(
            heading_path=groups[0].heading_path,
            groups=groups,
            max_chars=480,
        )
        for groups in sections
    ]
    content = "\n".join(
        [
            f"文档：{title or '未命名文档'}",
            "章节目录：" + "；".join(heading_lines),
            "内容概览：",
            "\n".join(excerpts),
        ]
    )
    return content[:max_chars]


def _section_summary_content(
    *,
    heading_path: list[str],
    groups: list[_ParentGroup],
    max_chars: int,
) -> str:
    body = "\n".join(
        (element.content or "").strip()
        for group in groups
        for element in group.elements
        if (element.content or "").strip()
    )
    heading = " > ".join(heading_path) or "未命名章节"
    return f"章节：{heading}\n内容摘要：{body[:max_chars]}"


def _group_elements(
    elements: list[ParsedElement],
    *,
    parent_max_chars: int,
) -> list[_ParentGroup]:
    groups: list[_ParentGroup] = []
    current: _ParentGroup | None = None

    for element in sorted(elements, key=lambda item: item.element_order):
        if not (element.content or "").strip():
            continue
        heading_path = list(element.heading_path or [])
        is_atomic = element.element_type in {"table", "image"}
        can_append = (
            current is not None
            and not is_atomic
            and current.heading_path == heading_path
            and current.content_length + len(element.content or "") <= parent_max_chars
        )
        if can_append:
            current.elements.append(element)
            continue

        current = _ParentGroup(heading_path=heading_path, elements=[element])
        groups.append(current)

    return groups


def _parent_content(group: _ParentGroup) -> str:
    body = "\n\n".join(
        (element.content or "").strip() for element in group.elements if element.content
    )
    if not group.heading_path:
        return body
    heading = " > ".join(group.heading_path)
    return f"标题路径：{heading}\n\n{body}"


def _child_content(*, content: str, heading_path: list[str]) -> str:
    body = content.strip()
    if not heading_path:
        return body
    heading = " > ".join(heading_path)
    return f"标题路径：{heading}\n\n{body}"


def _content_hash(content: str) -> str:
    normalized = "".join(content.split()).casefold()
    return sha256(normalized.encode("utf-8")).hexdigest()
