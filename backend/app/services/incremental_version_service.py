"""基于页面指纹的保守增量重建判定。"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document_page import DocumentPageRecord
from app.models.document_element import DocumentElementRecord
from app.rag.parsers.document_parser import ParsedDocument, ParsedElement


@dataclass(frozen=True)
class IncrementalPagePlan:
    """可安全复用的连续页面前缀与需要重建的后续页面。"""

    reusable_page_numbers: list[int]
    rebuild_page_numbers: list[int]

    @property
    def is_full_rebuild(self) -> bool:
        return not self.reusable_page_numbers


@dataclass(frozen=True)
class ReusedPagePrefix:
    """从旧版本克隆到新版本前的不可变元素快照。"""

    parsed_document: ParsedDocument
    next_element_order: int
    heading_path: list[str]


def build_incremental_page_plan(
    *,
    previous_page_hashes: dict[int, str],
    parsed_document: ParsedDocument,
) -> IncrementalPagePlan:
    """生成保守的页面复用计划。

    只复用连续未变化前缀。首个变化页之后即使某页哈希碰巧相同，也必须
    重建，因为前面的标题、章节编号或跨页表格可能改变其语义上下文。
    """

    fingerprints = sorted(
        parsed_document.page_fingerprints,
        key=lambda item: item.page_number,
    )
    reusable: list[int] = []
    rebuilding = False
    for fingerprint in fingerprints:
        if (
            not rebuilding
            and previous_page_hashes.get(fingerprint.page_number)
            == fingerprint.content_hash
        ):
            reusable.append(fingerprint.page_number)
            continue
        rebuilding = True

    return IncrementalPagePlan(
        reusable_page_numbers=reusable,
        rebuild_page_numbers=[
            item.page_number
            for item in fingerprints
            if item.page_number not in set(reusable)
        ],
    )


def get_incremental_page_plan(
    session: Session,
    *,
    previous_version_id: str,
    parsed_document: ParsedDocument,
) -> IncrementalPagePlan:
    """从当前版本页面指纹读取并计算新版本重建范围。"""

    previous_page_hashes = dict(
        session.execute(
            select(
                DocumentPageRecord.page_number,
                DocumentPageRecord.content_hash,
            ).where(DocumentPageRecord.version_id == previous_version_id)
        ).all()
    )
    return build_incremental_page_plan(
        previous_page_hashes=previous_page_hashes,
        parsed_document=parsed_document,
    )


def load_reusable_page_prefix(
    session: Session,
    *,
    previous_version_id: str,
    reusable_page_numbers: list[int],
) -> ReusedPagePrefix:
    """将连续未变化前缀还原为 ParsedDocument，供新版本持久化时克隆。"""

    if not reusable_page_numbers:
        return ReusedPagePrefix(
            parsed_document=ParsedDocument(elements=[], assets=[]),
            next_element_order=0,
            heading_path=[],
        )
    records = list(
        session.scalars(
            select(DocumentElementRecord)
            .where(
                DocumentElementRecord.version_id == previous_version_id,
                DocumentElementRecord.page_number.in_(reusable_page_numbers),
            )
            .order_by(DocumentElementRecord.element_order)
        )
    )
    source_ids: dict[str, str] = {}
    elements: list[ParsedElement] = []
    for record in records:
        key = f"reused-{record.element_id}"
        source_ids[key] = record.element_id
        elements.append(
            ParsedElement(
                element_key=key,
                element_type=record.element_type,
                element_order=record.element_order,
                page_number=record.page_number,
                bbox=record.bbox,
                heading_path=list(record.heading_path or []),
                content=record.content,
                content_hash=record.content_hash,
                parser_name=record.parser_name or "reused",
                parser_version=record.parser_version or "reused",
                parse_confidence=record.parse_confidence,
                extra_metadata=dict(record.extra_metadata or {}),
            )
        )
    return ReusedPagePrefix(
        parsed_document=ParsedDocument(
            elements=elements,
            assets=[],
            reused_element_source_ids=source_ids,
        ),
        next_element_order=(max((item.element_order for item in records), default=-1) + 1),
        heading_path=(list(records[-1].heading_path or []) if records else []),
    )


def merge_reused_prefix_and_rebuilt_suffix(
    *,
    reused_prefix: ReusedPagePrefix,
    rebuilt_suffix: ParsedDocument,
    page_fingerprints: list,
) -> ParsedDocument:
    """组合可复用前缀与新解析后缀，保持全篇元素顺序和页面指纹。"""

    return ParsedDocument(
        elements=[
            *reused_prefix.parsed_document.elements,
            *rebuilt_suffix.elements,
        ],
        assets=rebuilt_suffix.assets,
        tables=rebuilt_suffix.tables,
        page_fingerprints=page_fingerprints,
        reused_element_source_ids=
        reused_prefix.parsed_document.reused_element_source_ids,
    )
