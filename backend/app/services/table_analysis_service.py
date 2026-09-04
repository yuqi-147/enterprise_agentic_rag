"""受控的表格数值计算：只读取已被检索定位且同租户的结构化表格。"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Callable, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.document import DocumentRecord
from app.models.document_element import DocumentElementRecord
from app.models.document_table import DocumentTableRecord, DocumentTableRowRecord
from app.models.document_version import DocumentVersionRecord


TableOperation = Literal["max", "min", "sum", "average", "count"]


def compute_retrieved_table_value(
    *,
    query: str,
    tenant_id: str,
    candidate_element_ids: list[str],
    evidence_chunk_ids: list[str],
    session_factory: Callable[[], Session] = SessionLocal,
) -> dict | None:
    """对检索命中的表格执行有限聚合；不接受模型生成的 SQL 或表达式。"""

    operation = _operation_for_query(query)
    if operation is None or not candidate_element_ids:
        return None

    session = session_factory()
    try:
        tables = list(
            session.scalars(
                select(DocumentTableRecord)
                .join(
                    DocumentElementRecord,
                    DocumentTableRecord.element_id == DocumentElementRecord.element_id,
                )
                .join(
                    DocumentVersionRecord,
                    DocumentTableRecord.version_id == DocumentVersionRecord.version_id,
                )
                .join(
                    DocumentRecord,
                    DocumentVersionRecord.document_id == DocumentRecord.document_id,
                )
                .where(
                    DocumentTableRecord.element_id.in_(candidate_element_ids),
                    DocumentRecord.tenant_id == tenant_id,
                )
            )
        )
        if not tables:
            return None
        # 按检索结果中 element 的优先级选择表，不能因为数据库默认排序改变答案。
        order = {element_id: index for index, element_id in enumerate(candidate_element_ids)}
        table = min(tables, key=lambda item: order.get(item.element_id, len(order)))
        rows = list(
            session.scalars(
                select(DocumentTableRowRecord)
                .where(DocumentTableRowRecord.table_id == table.table_id)
                .order_by(DocumentTableRowRecord.row_number)
            )
        )
    finally:
        session.close()

    row_data = [row.row_data for row in rows if isinstance(row.row_data, dict)]
    if operation == "count":
        return _result(
            operation=operation,
            table=table,
            column=None,
            value=Decimal(len(row_data)),
            matched_rows=[],
            evidence_chunk_ids=evidence_chunk_ids,
        )

    column = _select_numeric_column(query, table.column_definitions or [], row_data)
    if column is None:
        return None
    values = [
        (row, number)
        for row in row_data
        if (number := _decimal(row.get(column))) is not None
    ]
    if not values:
        return None

    if operation == "sum":
        value = sum((number for _row, number in values), Decimal("0"))
        matched_rows: list[dict] = []
    elif operation == "average":
        value = sum((number for _row, number in values), Decimal("0")) / Decimal(len(values))
        matched_rows = []
    elif operation == "max":
        value = max(number for _row, number in values)
        matched_rows = [row for row, number in values if number == value]
    else:
        value = min(number for _row, number in values)
        matched_rows = [row for row, number in values if number == value]

    return _result(
        operation=operation,
        table=table,
        column=column,
        value=value,
        matched_rows=matched_rows,
        evidence_chunk_ids=evidence_chunk_ids,
    )


def _operation_for_query(query: str) -> TableOperation | None:
    normalized = query.casefold()
    if any(word in normalized for word in ("最高", "最大", "最多", "top")):
        return "max"
    if any(word in normalized for word in ("最低", "最小", "最少")):
        return "min"
    if any(word in normalized for word in ("合计", "总计", "总和", "合共")):
        return "sum"
    if any(word in normalized for word in ("平均", "均值", "平均值")):
        return "average"
    if any(word in normalized for word in ("多少行", "多少条", "数量", "个数", "几条")):
        return "count"
    return None


def _select_numeric_column(
    query: str,
    columns: list[str],
    rows: list[dict],
) -> str | None:
    numeric_columns = [
        column
        for column in columns
        if any(_decimal(row.get(column)) is not None for row in rows)
    ]
    if not numeric_columns:
        return None
    normalized_query = re.sub(r"\s+", "", query).casefold()
    named = [
        column
        for column in numeric_columns
        if re.sub(r"\s+", "", column).casefold() in normalized_query
    ]
    if len(named) == 1:
        return named[0]
    # 查询未指明列时仅在唯一数值列的表上计算，避免猜测预算/人数等含义。
    return numeric_columns[0] if len(numeric_columns) == 1 else None


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip().replace(",", "")
    text = re.sub(r"^[¥￥$€£]", "", text)
    text = re.sub(r"(?:元|万元|亿元|人|%|％)$", "", text).strip()
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _result(
    *,
    operation: TableOperation,
    table: DocumentTableRecord,
    column: str | None,
    value: Decimal,
    matched_rows: list[dict],
    evidence_chunk_ids: list[str],
) -> dict:
    return {
        "operation": operation,
        "table_id": table.table_id,
        "column": column,
        "value": format(value.normalize(), "f"),
        "matched_rows": matched_rows[:10],
        "row_count": len(table.table_data or []),
        "evidence_chunk_ids": evidence_chunk_ids[:3],
        "calculation_engine": "controlled_decimal",
    }
