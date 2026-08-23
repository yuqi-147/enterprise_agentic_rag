from typing import Literal

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session
from app.models.document import DocumentRecord
from app.models.document_permission import (
    DocumentDepartmentPermissionRecord,
)


DocumentListScope = Literal["managed", "accessible"]


def _apply_document_scope(
    statement,
    *,
    tenant_id: str,
    department_id: str | None,
    scope: DocumentListScope,
):
    """为文档列表和统计应用完全相同的管理/访问范围。"""

    if department_id is None:
        # 租户管理员和知识库管理员可以管理租户内全部文档。
        return statement

    if scope == "managed":
        return statement.where(
            DocumentRecord.department_id == department_id
        )

    permission_exists = exists(
        select(1).where(
            DocumentDepartmentPermissionRecord.document_id
            == DocumentRecord.document_id,
            DocumentDepartmentPermissionRecord.tenant_id
            == tenant_id,
            DocumentDepartmentPermissionRecord.department_id
            == department_id,
        )
    )

    # 与 Milvus 检索权限保持一致：全公司、本部门、明确授权部门。
    return statement.where(
        or_(
            DocumentRecord.visibility == "internal",
            and_(
                DocumentRecord.visibility == "department",
                DocumentRecord.department_id == department_id,
            ),
            and_(
                DocumentRecord.visibility == "restricted",
                or_(
                    DocumentRecord.department_id == department_id,
                    permission_exists,
                ),
            ),
        )
    )


def find_duplicate_document(
    session: Session,
    *,
    tenant_id: str,
    file_hash: str,
) -> DocumentRecord | None:
    """查找同一租户中内容相同且未失败的文档。
    查找这个租户有没有上传过相同内容的文档"""

    statement = select(DocumentRecord).where(
        DocumentRecord.tenant_id == tenant_id,
        DocumentRecord.file_hash == file_hash,
        DocumentRecord.status != "failed",
    )

    return session.scalar(statement)


def add_document(
    session: Session,
    document: DocumentRecord,
) -> DocumentRecord:
    """新增文档记录.但是否提交事务由Service层决定。"""

    session.add(document)
    session.flush()                 #flush():事务尚未最终提交，可以提前获得数据库生成的 ID

    return document


def get_document(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
) -> DocumentRecord | None:
    """根据文档ID和租户查询文档,防止跨租户访问。"""

    statement = select(DocumentRecord).where(
        DocumentRecord.document_id == document_id,
        DocumentRecord.tenant_id == tenant_id,
    )

    return session.scalar(statement)


def get_document_for_indexing(
    session: Session,
    *,
    document_id: str,
) -> DocumentRecord | None:
    """由可信后台任务按文档 ID 读取记录。

    此函数只供服务端 Worker 使用；面向用户的接口必须继续使用
    ``get_document`` 并附带 tenant_id，避免越权访问。
    """

    statement = select(DocumentRecord).where(
        DocumentRecord.document_id == document_id
    )
    return session.scalar(statement)


def list_documents(
    session: Session,
    *,
    tenant_id: str,
    department_id: str | None = None,
    scope: DocumentListScope = "managed",
    offset: int = 0,
    limit: int = 20,
) -> list[DocumentRecord]:
    """按创建时间倒序查询租户文档，可限制为归属部门。"""

    statement = select(DocumentRecord).where(
        DocumentRecord.tenant_id == tenant_id
    )

    statement = _apply_document_scope(
        statement,
        tenant_id=tenant_id,
        department_id=department_id,
        scope=scope,
    )

    statement = (
        statement
        .order_by(DocumentRecord.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    return list(session.scalars(statement))


def mark_document_indexed(
    document: DocumentRecord,
    *,
    chunk_count: int,
) -> None:
    """文档向量化成功后更新状态。"""

    document.status = "indexed"
    document.chunk_count = chunk_count
    document.error_message = None


def mark_document_failed(
    document: DocumentRecord,
    *,
    error_message: str,
) -> None:
    """文档处理失败后记录错误状态。"""

    document.status = "failed"
    document.error_message = error_message[:2000]


def delete_document(
    session: Session,
    document: DocumentRecord,
) -> None:
    """删除文档业务记录,提交事务由Service层控制。"""

    session.delete(document)
    
def count_documents(
    session: Session,
    *,
    tenant_id: str,
    department_id: str | None = None,
    scope: DocumentListScope = "managed",
) -> int:
    """统计租户文档总数，可限制为归属部门。"""

    statement = (
        select(func.count())
        .select_from(DocumentRecord)
        .where(DocumentRecord.tenant_id == tenant_id)
    )

    statement = _apply_document_scope(
        statement,
        tenant_id=tenant_id,
        department_id=department_id,
        scope=scope,
    )

    return session.scalar(statement) or 0
