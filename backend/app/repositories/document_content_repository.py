"""DocumentElement 与衍生资产的持久化。"""

from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.document_asset import DocumentAssetRecord
from app.models.document_element import DocumentElementRecord
from app.models.document_page import DocumentPageRecord
from app.models.document_table import DocumentTableRecord, DocumentTableRowRecord
from app.models.document_version import DocumentVersionRecord
from app.rag.parsers.document_parser import ParsedDocument
from app.storage.object_storage import (
    ObjectStorage,
    build_document_asset_object_key,
)


def replace_document_parse_output(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    version: DocumentVersionRecord,
    parsed_document: ParsedDocument,
    storage: ObjectStorage,
) -> dict[str, str]:
    """以一次成功解析结果替换同一版本的元素与资产。"""

    old_assets = list(
        session.scalars(
            select(DocumentAssetRecord).where(
                DocumentAssetRecord.version_id == version.version_id
            )
        )
    )
    for asset in old_assets:
        # 增量版本可能复用前一版本的同一对象 URI；只有没有其他记录引用时
        # 才能物理删除，避免重试新版本时误删历史图片。
        other_references = session.scalar(
            select(func.count())
            .select_from(DocumentAssetRecord)
            .where(
                DocumentAssetRecord.storage_uri == asset.storage_uri,
                DocumentAssetRecord.asset_id != asset.asset_id,
            )
        ) or 0
        if other_references == 0:
            storage.delete(asset.storage_uri)
    old_table_ids = list(
        session.scalars(
            select(DocumentTableRecord.table_id).where(
                DocumentTableRecord.version_id == version.version_id
            )
        )
    )
    if old_table_ids:
        session.execute(
            delete(DocumentTableRowRecord).where(
                DocumentTableRowRecord.table_id.in_(old_table_ids)
            )
        )
    session.execute(
        delete(DocumentTableRecord).where(
            DocumentTableRecord.version_id == version.version_id
        )
    )
    session.execute(
        delete(DocumentAssetRecord).where(
            DocumentAssetRecord.version_id == version.version_id
        )
    )
    session.execute(
        delete(DocumentElementRecord).where(
            DocumentElementRecord.version_id == version.version_id
        )
    )
    session.execute(
        delete(DocumentPageRecord).where(
            DocumentPageRecord.version_id == version.version_id
        )
    )

    element_ids: dict[str, str] = {}
    records: list[DocumentElementRecord] = []
    for element in parsed_document.elements:
        element_id = str(uuid4())
        element_ids[element.element_key] = element_id
        records.append(
            DocumentElementRecord(
                element_id=element_id,
                version_id=version.version_id,
                element_type=element.element_type,
                element_order=element.element_order,
                page_number=element.page_number,
                bbox=element.bbox,
                heading_path=element.heading_path,
                content=element.content,
                content_hash=element.content_hash,
                parser_name=element.parser_name,
                parser_version=element.parser_version,
                parse_confidence=element.parse_confidence,
                extra_metadata=element.extra_metadata,
            )
        )
    session.add_all(records)
    session.add_all(
        [
            DocumentPageRecord(
                page_id=str(uuid4()),
                version_id=version.version_id,
                page_number=page.page_number,
                content_hash=page.content_hash,
                element_count=page.element_count,
                parser_version=page.parser_version,
            )
            for page in parsed_document.page_fingerprints
        ]
    )
    session.flush()

    for asset in parsed_document.assets:
        asset_id = str(uuid4())
        suffix = _asset_suffix(asset.content_type)
        storage_uri = storage.put_bytes(
            object_key=build_document_asset_object_key(
                tenant_id=tenant_id,
                document_id=document_id,
                version_id=version.version_id,
                asset_id=asset_id,
                suffix=suffix,
            ),
            content=asset.content,
            content_type=asset.content_type,
        )
        session.add(
            DocumentAssetRecord(
                asset_id=asset_id,
                version_id=version.version_id,
                element_id=element_ids[asset.element_key],
                asset_type=asset.asset_type,
                page_number=asset.page_number,
                bbox=asset.bbox,
                storage_uri=storage_uri,
                content_hash=asset.content_hash,
                ocr_text=asset.ocr_text,
                heading_path=next(
                    (
                        element.heading_path
                        for element in parsed_document.elements
                        if element.element_key == asset.element_key
                    ),
                    [],
                ),
                vector_status="indexed" if asset.ocr_text else "pending",
            )
        )

    source_element_id_to_new_id = {
        source_element_id: element_ids[element_key]
        for element_key, source_element_id in (
            parsed_document.reused_element_source_ids.items()
        )
        if element_key in element_ids
    }
    if source_element_id_to_new_id:
        source_assets = list(
            session.scalars(
                select(DocumentAssetRecord).where(
                    DocumentAssetRecord.element_id.in_(
                        source_element_id_to_new_id.keys()
                    )
                )
            )
        )
        session.add_all(
            [
                DocumentAssetRecord(
                    asset_id=str(uuid4()),
                    version_id=version.version_id,
                    element_id=source_element_id_to_new_id.get(asset.element_id),
                    asset_type=asset.asset_type,
                    page_number=asset.page_number,
                    bbox=asset.bbox,
                    storage_uri=asset.storage_uri,
                    content_hash=asset.content_hash,
                    ocr_text=asset.ocr_text,
                    caption=asset.caption,
                    heading_path=asset.heading_path,
                    vector_status=asset.vector_status,
                    extra_metadata=asset.extra_metadata,
                )
                for asset in source_assets
            ]
        )

    for table in parsed_document.tables:
        element_id = element_ids.get(table.element_key)
        if element_id is None:
            continue
        table_id = str(uuid4())
        session.add(
            DocumentTableRecord(
                table_id=table_id,
                version_id=version.version_id,
                element_id=element_id,
                page_number=table.page_number,
                heading_path=table.heading_path,
                html=table.html,
                markdown=table.markdown,
                table_data=table.rows,
                column_definitions=table.column_definitions,
                summary=(
                    f"共 {len(table.rows)} 行、{len(table.column_definitions)} 列，"
                    f"列为：{'、'.join(table.column_definitions)}"
                ),
                content_hash=table.content_hash,
            )
        )
        for row_number, row in enumerate(table.rows, start=1):
            row_text = "；".join(f"{key}={value}" for key, value in row.items())
            session.add(
                DocumentTableRowRecord(
                    row_id=str(uuid4()),
                    table_id=table_id,
                    row_number=row_number,
                    row_group=(row_number - 1) // 20,
                    row_data=row,
                    row_text=row_text,
                    content_hash=_hash_text(row_text),
                )
            )

    if source_element_id_to_new_id:
        source_tables = list(
            session.scalars(
                select(DocumentTableRecord).where(
                    DocumentTableRecord.element_id.in_(
                        source_element_id_to_new_id.keys()
                    )
                )
            )
        )
        for source_table in source_tables:
            cloned_table_id = str(uuid4())
            session.add(
                DocumentTableRecord(
                    table_id=cloned_table_id,
                    version_id=version.version_id,
                    element_id=source_element_id_to_new_id[source_table.element_id],
                    page_number=source_table.page_number,
                    heading_path=source_table.heading_path,
                    html=source_table.html,
                    markdown=source_table.markdown,
                    table_data=source_table.table_data,
                    column_definitions=source_table.column_definitions,
                    summary=source_table.summary,
                    content_hash=source_table.content_hash,
                )
            )
            source_rows = list(
                session.scalars(
                    select(DocumentTableRowRecord).where(
                        DocumentTableRowRecord.table_id == source_table.table_id
                    )
                )
            )
            session.add_all(
                [
                    DocumentTableRowRecord(
                        row_id=str(uuid4()),
                        table_id=cloned_table_id,
                        row_number=row.row_number,
                        row_group=row.row_group,
                        row_data=row.row_data,
                        row_text=row.row_text,
                        content_hash=row.content_hash,
                    )
                    for row in source_rows
                ]
            )

    return element_ids


def _asset_suffix(content_type: str) -> str:
    subtype = content_type.split("/", maxsplit=1)[-1].lower()
    return ".jpg" if subtype == "jpeg" else f".{subtype}"


def _hash_text(value: str) -> str:
    from hashlib import sha256

    return sha256("".join(value.split()).casefold().encode("utf-8")).hexdigest()
